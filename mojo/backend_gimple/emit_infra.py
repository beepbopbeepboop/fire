# Moved from gimple_gen_infra.py - gimple C/GIMPLE backend (mojo/backend_gimple).
# Shared analysis lives in mojo/middle/*; this file is emission.
"""GimpleGen infrastructure: emit/temps/coercion/const-eval/strings/comprehensions.

Function-extraction architecture: former GimpleGen methods as
module-level functions taking `gen` first; delegates remain on
the class; cross-module references are qualified.
"""
from __future__ import annotations

from fire_compiler import _ann_absent
import dataclasses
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
    Parser, py_tokenize, _as_str, _as_set, _as_int, _pair_key, _ptr_slot_in_range,
    _as_ident_node, _as_member_node, is_fstring_literal,
)
import regex_compile
import mlir
import mojo.backend_gimple.device_glue as _gmi_glue
# Direct imports of fire_compiler's target helpers (not `gimple_ctypes.X`): the
# re-export is invisible to the self-hosted call lowering while this module is
# inside the compiler's own import cycle, and the call became a weak
# "unavailable in compiled mode" stub returning 0.
from fire_compiler import for_target_is_tuple, for_target_single_name, for_target_names, target_slots, _as_list, _as_dict
import mojo.middle.types as gimple_ctypes
from mojo.middle.types import _var_put
from mojo.middle.types import _elem_name, _elem_put, _var_spelling, _struct_import_alias
import mojo.middle.lambdareduce as gimple_lambdareduce
import mojo.middle.cross_module as _cross_module
import mojo.middle.comptime as comptime_eval
import mojo.middle.solvers as gimple_solvers
import mojo.middle.coro as coro_mod
from mojo.middle.valueinfo import WordFacts
import mojo.middle.exprtypes as gimple_exprtypes
# `is_none_literal_node` is the public name emit_stmts reads; it delegates to the
# shared predicate rather than being a module-level ALIAS of it
# (`is_none_literal_node = is_none_literal_expr`): the self-hosted compiler does
# not lower a `ginf.<alias>(...)` call to the aliased function, it becomes the
# weak "unavailable in compiled mode" stub returning 0, so the compiled binary
# never took the literal-`None` field-store branches (`self.s = None` into a
# mixed field was boxed once instead of via box_word_value, and into a
# refs-only field stored the None box instead of the NULL word `0`).
from mojo.middle.exprtypes import is_none_literal_expr
def is_none_literal_node(e) -> bool:
    return is_none_literal_expr(e)
import mojo.middle.float8_dtype as _float8_dtype
import gimple_codegen
import mojo.ir.build as build
import mojo.ir.types as gir_types
import mojo.middle.funcs_shared as _gfs
from mojo.ir.instr import AsmOperand, render_lines
from build_config import find_gxx, runtime_dir as _bc_runtime_dir
import mojo.backend_gimple.emit_methods as gmp
import mojo.backend_gimple.emit_calls as ggc
import ownership_destruct
# `from X import Y` works under this project's own self-hosted compile
# (used throughout this codebase — e.g. gimple_codegen.py's `from
# module_loader import load_module, get_symbol_type`), but `from X import
# Y as Z` (a RENAMED single-name import) does not: found for real via
# `make check-native-dumpfull` reporting "_owned_block_terminates:
# unavailable in compiled mode (imported from an unresolved external/
# relative module)" — grep confirms this file was the only place in the
# entire tree using that aliased form. No other local module import uses
# `as` this way; don't reintroduce it here or elsewhere.
from ownership_check import _block_terminates

# Re-export shared helpers from mojo.middle.infra_infer via explicit imports.
# (Was globals().update(dir(_shared)); self-hosted globals() is a
# weak stub returning NULL — see runtime/fire_runtime.c _globals.)
from mojo.middle.infra_infer import *  # noqa: F401,F403
from mojo.middle.infra_infer import (
    opaque_container_locals,
    _FC_SEP, _POINTER_CTOR_NAMES, _as_ident_node, _as_int, _as_member_node, _as_set,
    _as_str, _block_terminates, _closure_info_for_ident, _closure_value_ctype_for_ident, _generator_value_ctype_for_next, _list_iter_next_value_ctype, _collect_return_types, _build_analysis_funcs, _build_analysis_structs, _build_closure_returning_methods, _build_global_callable_names, _fn_def_returns_closure, _build_fresh_returning, _build_str_field_table, _build_fresh_closure_returning, _string_uses_ok, _key_views_ok, _list_elements_ok, _lambda_owned, _call_value_owned, _no_closure_escapes, _compute_closure_candidates, _compute_scoped_closure_candidates, _compute_scoped_fresh_closure_candidates, _compute_owned_free_candidates, _compute_scoped_free_candidates, _compute_str_accumulators, _compute_exc_free_names, _compute_exc_free_bare, _compute_int_keyed_dicts, _scope_decl_name, _is_ctor_display, _empty_ctor_ctype,
    _function_has_reachable_fallthrough, _infer_param_types, _infer_return_type, _is_free_eligible_function, _is_known_field, _known_field_type,
    _pair_key, _prepass_list_elem, _ptr_slot_in_range, _resolve_member_expr_type, _resolve_type, _scan_container_elems,
    _seed_addressed_locals, _type_of, annotated_local_names, _each_binding
)
from mojo.middle.boundnames import _lbn_compr_targets
# `user_dunder_repr_call` is the SHARED dunder lookup behind both the
# `repr()` route (`_repr_value`, in emit_resolve.py) and the `str()`/`%s`/
# f-string route (`_stringify_value`, below), so the two spellings of "ask
# this object to describe itself" cannot disagree about which dunder wins.
from mojo.middle.calls_shared import user_dunder_repr_call, user_dunder_repr_owner, ident_receiver_struct, expand_static_star_call_args
import mojo.middle.module_shared as msh
import mojo.middle.itcursor as itc
import mojo.middle.rt_call as rt_call
from mojo.middle.stmts_shared import _annotation_container_elem_type, _iter_ast
# The extended-unpacking (`*rest`) slot arithmetic, shared with the
# for-loop lowering that has the same per-slot walk — see
# `_compr_list_loop`'s own comment and `starred_slot_index`'s docstring.
from mojo.middle.loops_shared import (
    _emit_boxed_slot_bind, _emit_starred_slot_list, _single_loop_target_name,
    starred_slot_index, starred_slot_name, loop_elem_needs_kinded_read,
    _tuple_slot_types_plain_int, _tuple_unpack_slot_elems,
)

# Separator for `function_calls`' `name<sep>index` composite strings — see
# `analyze_param_usage`. U+001F (ASCII Unit Separator): never appears in a
# function identifier or a decimal integer, and unlike NUL it survives
# `mojo_str_cat` on the self-hosted path.

def _exc_type_id(gen, name: str) -> int:
    """The tag for an exception class name: a hash of the name, not a
    first-seen-order counter. Stdlib compilation runs many GimpleGen
    instances (parallel process pool, one per module) and a plain
    incrementing counter would assign a different id to the same name
    depending on which process visits it first — same logical program,
    different generated C, which defeats the CAS content-cache (every
    build looks like new content, forcing a full stdlib rebuild every
    time instead of a cache hit)."""
    if name not in gen._exc_type_ids:
        # `_crc32_str`, NOT `zlib.crc32` — the compiled backend stubs zlib,
        # so every exception class got the id `1`. See `_crc32_str`.
        gen._exc_type_ids[name] = (gimple_ctypes._crc32_str(name) & 0x7fffffff) or 1
    return gen._exc_type_ids[name]


def _is_exc_class_name(gen, name: str) -> bool:
    """Whether `name` is confidently an exception *class*, not a local
    variable — a user-defined struct (naturally exception-shaped or not;
    struct_field_types has no notion of inheritance) or a known builtin."""
    return name in gen._KNOWN_EXCEPTION_NAMES or name in gen.struct_field_types


def _reset_func(gen, body: list = None, params: list = None,
                allow_lambda_reduction: bool = True,
                default_none_params: set = None,
                none_default_params: set = None,
                mixed_field_params: set = None,
                bigint_params: set = None,
                param_defaults: dict = None):
    # The enclosing AST body, kept so a later pass can answer "how is this
    # local USED?" — specifically the lambda beta-reduction, which may only
    # inline a `lambda`'s body at its call sites when the local holding it
    # is used for NOTHING ELSE (an escaping lambda would be captured at
    # creation but read at some other call, where there is no call site to
    # inline into). Cheap: a reference, and the body is already alive for
    # the whole function.
    gen._cur_func_body = body
    # Cache for _local_bindings per-function-body: avoids an O(S) walk
    # on every per-name query during statement emission, turning the total
    # per-function cost from O(K*S) (K names queried) to O(S + K) after the
    # first walk.  Reset per function so that a new body gets a fresh cache.
    gen._local_bindings_cache = {}
    # The enclosing function's PARAMETER names, for the same reason the body
    # is kept. `mojo/middle/lambdareduce` uses this to refuse inlining a
    # lambda that captures a PARAMETER: a parameter's ctype is the least
    # reliable one in the compiled path (self-hosting shows the backend's own
    # `gen` parameter — a GimpleGen struct pointer — degrade to a plain
    # `int64_t`), so a body inlined over it is typed against a type that is
    # not the variable's real one. Only the NAMES are needed, and only
    # during the reduction, so this is a reference-cheap set built once.
    gen._cur_func_params = set()
    # The declaration's OWN annotation per parameter, resolved to the C type
    # it names. Kept beside the names because the annotation is the first
    # binding of the parameter -- the half every body-only mixed-kind scan
    # (`mixed_value_locals`, `mixed_scalar_locals`, `mixed_container_locals`)
    # cannot see. A body that stores a different kind is then a genuine mix,
    # not a same-kind rebind. Empty for an unannotated parameter.
    gen._cur_param_ann = {}
    # The function's declared default expression per parameter: the implicit
    # first binding `untyped_param_mixed_kinds` reads beside the body's own.
    gen._cur_param_defaults = (param_defaults if param_defaults is not None
                               else {})
    # The parameter's DECLARED annotation spelling (as written), beside the
    # resolved ctype above. The resolution erases None-ness (`Optional[Int]`
    # -> `int64_t`), so a reader deciding whether the VALUE can be None must
    # ask this map, not the ctype (see emit_exprs._declared_scalar_int_param).
    gen._cur_param_decl_ann = {}
    # BUG-2026-035 (residual D): the fixed-width provenance tables are
    # per-function — a name's fw status is a fact about THIS body's stores,
    # and a lifted closure's body gets its own fresh pair. `_fw_block_frames`
    # is NOT reset here: block frames never cross a function boundary (a
    # lifted closure opens and closes its own blocks in balance), and the
    # lambda-lift snapshot restores the parent's tables around the nested
    # generation anyway.
    gen._fw_locals = set()
    gen._fw_temps = set()
    # Census-seeded constant locals (the single-store census):
    # a name whose ONLY store is a foldable-constant declaration/first-assign.
    # ARITHMETIC EVIDENCE consults it alongside `_fw_locals` (the name IS its
    # constant, provably plain), but the CONTRACT side does not — the shift
    # arm's gate consults `_fw_locals` alone, so a known constant still shifts
    # unbounded (CPython's answer), not as a dtype wrap would.
    gen._fw_const_locals = set()
    # Caches keyed on the annotation/body pair, cleared here because both are
    # per-function (`boxed_param_names`, the per-parameter conflict answer).
    gen._cur_boxed_params = None
    gen._param_conflict_cache = {}
    # NOT `for _p in (params or ()):` -- `params: list = None` makes the
    # `or`'s left operand a MojoList*-or-None union against a real MojoList
    # (the `()` literal) on the right. Self-hosted, mixed-type `or`/`and`
    # unification has already been found to mistype the combined boolean as
    # a bare MojoList* and feed the WRONG operand's raw value into a later
    # `mojo_list_len` truthiness check (see emit_methods.py's `_n_kwargs`
    # comment for the `mojo_list_len(0x1)` crash from the identical pattern,
    # and CRASH.md for this exact call site: `_reset_func`'s param scan
    # SIGSEGV'd on `mojo_list_len(l=0x1)` for `main()`'s params, which are a
    # real empty list, not None). An explicit `is not None` check never
    # participates in that unification.
    # The UNANNOTATED ones among them: a parameter nothing declared a type
    # for holds a word of unknown kind -- a container, a string, None or an
    # int -- so its truth value has to be asked of the runtime
    # (`_ensure_bool_cond`), not read as `word != 0`. An empty `{}` passed for
    # one is a live pointer, and `not sym_info` answered False for it.
    gen._cur_untyped_params = set()
    # Lazily computed set of those unannotated parameters the body uses as a
    # REFERENCE (attribute/subscript/for): their None word is the bare 0, so
    # the body-side None test needs the NULL/0 compare beside the box kind
    # read (see emit_exprs._lbt_boxed_none_compare).
    gen._cur_ref_used_params = None
    # Locals whose container contents are of an unrecorded kind (see
    # `infra_infer.opaque_container_locals`): a store into one is not
    # evidence about its other values.
    gen._opaque_container_locals = (opaque_container_locals(body)
                                    if body is not None else set())
    if params is not None:
        for _p in params:
            gen._cur_func_params.add(_as_str(_p[0] if isinstance(_p, (tuple, list)) else _p))
            if (isinstance(_p, (tuple, list)) and len(_p) > 1 and _ann_absent(_p[1])
                    and not _as_str(_p[0]).startswith('*')):
                gen._cur_untyped_params.add(_as_str(_p[0]))
            if (isinstance(_p, (tuple, list)) and len(_p) > 1
                    and not _ann_absent(_p[1])
                    and not _as_str(_p[0]).startswith('*')):
                # An annotated parameter's declared kind, for the mixed-kind
                # scans, plus the annotation as WRITTEN. A resolution this
                # compile cannot perform is silence, exactly as an unannotated
                # parameter is — but the spelling is still recorded, so a
                # reader can tell `Optional[Int]` from `Int` even though both
                # resolve to `int64_t`.
                try:
                    gen._cur_param_ann[_as_str(_p[0])] = _as_str(
                        _resolve_type(gen, _p[1]))
                except Exception:
                    pass
                gen._cur_param_decl_ann[_as_str(_p[0])] = _as_str(_p[1])
    # The lambda beta-reduction's cache is keyed by body IDENTITY (see
    # mojo/middle/lambdareduce.reducible_lambdas), so it deliberately
    # SURVIVES `_reset_func` — a lifted closure resets too, and a one-slot
    # cache would then be overwritten mid-function. The scan is still kicked
    # off eagerly here, because it needs only the body (its ctype lookups
    # fall back to a placeholder) and doing it now guarantees every
    # qualifying lambda is STAMPED before any of them is reached, which is
    # how `_lower_LambdaExpr` recognises one.
    #
    # `allow_lambda_reduction` is False for a COROUTINE BODY (see
    # `gen_func`'s call site and coro.py's `_mojo_coro_body` marker). The
    # reduction is only sound where the ENCLOSING scope can represent the
    # captured values' real types, and a coroutine body's lowering
    # deliberately cannot: the C++ coroutine body model is scalar-only
    # (`_infer_simple_expr_ctype` returns None, and the caller defaults to
    # int64_t). Inlining a `lambda: some_string` there turned the captured
    # pointer into an int64_t, which printed as the pointer's bit pattern
    # and, under -Werror=int-conversion, failed the whole self-host build.
    # Skipping the scan leaves such a lambda on the pre-existing lifted
    # path — still wrong, but unchanged and separately documented — instead
    # of making it wrong in a NEW way inside a pass that cannot represent it.
    #
    # NOT `if body and allow_lambda_reduction:` -- `body` is MojoList*-typed
    # and `allow_lambda_reduction` is bool/int64_t-typed, and self-hosted
    # this mixed-type `and` was mistyped as MojoList*: the codegen tested
    # `mojo_list_len(body)`, then (since body was truthy) CSEL-selected
    # `allow_lambda_reduction` -- the `and`'s real second operand -- and fed
    # THAT (a bare 0/1) into a SECOND `mojo_list_len` call to get the
    # overall truth value, SIGSEGV'ing on `mojo_list_len(l=0x1)` (see
    # CRASH.md and emit_methods.py's `_n_kwargs` comment for the identical
    # pattern). Two separate, single-operand truthiness tests never enter
    # that unification, and are equivalent to the original `and` (both
    # operands still falsy-checked, `body`'s empty-list case included).
    if allow_lambda_reduction:
        if body:
            gimple_lambdareduce.reducible_lambdas(gen)
    gen.bb_counter   = 2
    gen.temp_counter = 0
    # `_literal_arg_nodes` is keyed by temp NAME (`_t20`), and the counter above
    # restarts every function, so an entry left by an earlier function's
    # `f(False)` answered for a later function's unrelated `_t20` -- measured:
    # `self._is_kw("for")` packed its string literal as `mojo_box_from_bool`,
    # and the compiled compiler then never recognised a list comprehension
    # (`Expected RBRACKET got KW('for')`). Reset with the counter.
    gen._literal_arg_nodes = {}
    gen._function_ended = False
    # The TEMP tables are reset HERE rather than left to the feature-level
    # resets because `temp_counter` is: temp names repeat across functions, so
    # an entry a previous function left behind is read as THIS function's, and
    # an entry that says "this value is fresh and nobody else can name it" is
    # what makes a consumer FREE it — a stale one is a wrong free, not a
    # missed one. The one table that was already reset per function
    # (`_cstr_key_src`) says so in its own comment; these are the same shape.
    #
    # A LIFTED CLOSURE runs this too, in the middle of its parent, so this
    # also drops the parent's not-yet-consumed temps. That loses frees (the
    # safe direction) and cannot add one. The per-FUNCTION ownership state
    # (`_owned_free_candidates`, `_scope_*`, and the element/closure tables in
    # `_reset_scope_state`) is deliberately NOT touched here, because the
    # parent's has to survive the closure's lowering intact.
    gen._fresh_vals = set()
    gen._fresh_str_tmps = set()
    gen._func_global_reads = set()
    # The float-boxing record is keyed by temp NAME too, so it restarts with
    # the counter for the same reason (`_literal_arg_nodes` above): a name an
    # earlier function's `_box_float_call_args` recorded is the SAME SPELLING
    # as an unrelated temp this function allocates. Within a function the
    # pairing itself keeps it current (the float boxer clears at its head, the
    # param boxer consumes at its own), but the per-function reset is the
    # guarantee that no cross-function entry can ever be read as this one's.
    gen._float_boxed_call_vals = set()
    # The word facts are the same shape of per-function table and were the
    # bug the list above documents: `temp_counter` restarts at 0 for every
    # function, so a temp name an earlier function recorded as "this
    # int64_t may be a box, resolve it with mojo_box_int/mojo_box_double
    # first" is the SAME SPELLING as an unrelated temp this function is
    # about to allocate, and the stale record is read as this function's.
    # It bit hardest when the collided temp was not even an int64_t:
    # `mojo_box_int (int64_t)` received a `MojoList *` / `mojo_box_double` a
    # `char *`, four `-Werror=int-conversion` failures in the self-host
    # closure (`_generator_to_list`, `_apply_fstring_spec`,
    # `_maybe_lower_mlir_op`, `_gen_for_dict`). Every writer and every
    # reader of the facts is inside ONE function's lowering, so per-function
    # is not merely safe, it is the only scope in which the name means
    # anything. ONE fresh WordFacts per function body holds the records.
    gen._words = WordFacts()
    # An UNANNOTATED parameter declared `= None` is a TAGGED word: None is the
    # shared None box, so `is None` / `== None` can tell it from the integer
    # 0, and every read dispatches on the box's kind. The CALL SITE boxes the
    # argument (`_box_param_call_args`); this is the body-side half. Recorded
    # under the bare name and its C spelling because reads arrive as either.
    gen._cur_default_none_params = set(default_none_params or ())
    # The ANNOTATED half of the same default (see
    # `infra_infer.param_none_default_word_names`). Nothing is marked on the
    # value: these slots stay plain words for every reader except the
    # identity test against None, which must ask the box its caller padded.
    gen._cur_none_default_params = set(none_default_params or ())
    for _dnp in gen._cur_default_none_params:
        _dnps = _as_str(_dnp)
        gen._word_mark_boxed(_dnps)
        gen._word_mark_tagged(_dnps)
        gen._dyn_word_locals.add(_dnps)
        try:
            _dnpc = gen._cname(_dnps)
        except Exception:
            _dnpc = None
        if _dnpc:
            gen._word_mark_boxed(_as_str(_dnpc))
            gen._word_mark_tagged(_as_str(_dnpc))
            gen._dyn_word_locals.add(_as_str(_dnpc))
    # An UNANNOTATED parameter stored into a MIXED field of its own struct
    # (`collect_mixed_field_param_names`): the call site boxes every argument
    # by its kind, so the body receives a tagged word and must read it by
    # kind (a `print(x)` inside the method is `mojo_repr_boxed`, and an
    # arithmetic use goes through the box helpers). NOT `tagged`: these are
    # scalar/None boxes, not a kind-mixed generator word, so `dyn` would make
    # every read ask the runtime for a type it already knows.
    # A SINGLE-STAR `*args` parameter is a MojoList whose slots can carry any
    # kind (a `None` argument is packed as the None box, stage 5c). Marking it
    # slot-kinded makes `args[i]` take the boxed slot read; an int/str/pointer
    # slot still reads its raw word.
    for _vp in (params or ()):
        _vpn = _as_str(_vp[0] if isinstance(_vp, (tuple, list)) else _vp)
        if _vpn.startswith('*') and not _vpn.startswith('**'):
            _vpb = _as_str(_vpn.lstrip('*'))
            mark_runtime_kinded_container(gen, _vpb)
    gen._cur_mixed_field_params = set(mixed_field_params or ())
    for _mfp in gen._cur_mixed_field_params:
        _mfps = _as_str(_mfp)
        gen._word_mark_boxed(_mfps)
        try:
            _mfpc = gen._cname(_mfps)
        except Exception:
            _mfpc = None
        if _mfpc:
            gen._word_mark_boxed(_as_str(_mfpc))
    # An UNANNOTATED parameter some call site passes a provably-big integer
    # (`_pv_collect_bigint`): the argument arrives as an 'I' box in the word
    # slot, so every read must dispatch on the box — `mojo_cmp_ord` at the
    # ordering gate, `mojo_mul_word` in arithmetic — instead of comparing
    # the limb-vector POINTER as an integer (`a < b` answered by heap
    # address). Boxed but NOT tagged and NOT dyn, like the mixed-field
    # parameters above: the values are ints, plain word or 'I' box, and
    # every reader that consults this mark asks `mojo_is_boxed` at run time,
    # so a plain-word argument (the small call beside the big one) is still
    # answered correctly with no call-site half.
    gen._cur_bigint_params = set(bigint_params or ())
    for _bp in gen._cur_bigint_params:
        _bps = _as_str(_bp)
        gen._word_mark_boxed(_bps)
        try:
            _bpc = gen._cname(_bps)
        except Exception:
            _bpc = None
        if _bpc:
            gen._word_mark_boxed(_as_str(_bpc))
    # `_tagged_word_vals` is the subset of `_boxed_vals` temps that are a
    # TAGGED generator word (a yield-kind box from `next(g)` on a mixed-kind
    # generator). Same scope and reason as `_boxed_vals`: temp names restart
    # per function, so a stale entry would tag an unrelated temp.
    # Same scope and same reason as `_boxed_vals` above: the writers are
    # `_lower_IdentExpr`'s two function-value branches and the sole reader is
    # `print`, all inside one function's lowering, and the keys are SSA temp
    # names that cannot outlive it.
    gen._func_value_names = {}
    gen.decls:       list[str]         = []
    # Stage 3c: a body is a list of `Instr`, not of C text.  A statement a
    # builder family models (mojo/ir/build.py) is stored as its shape; one no
    # family has claimed yet is stored as 'opaque' text by `build.raw`, which
    # is the adapter that shrinks.  Print it with `body_text`.
    gen.body_lines:  list              = []
    gen.var_types:   dict[str, str]    = {}
    # PART 6 (2026-10-22, family C): the tagged-Optional read table is
    # per-function (temp names are per-function); clear it like the other
    # per-func maps so a stale entry can never leak into the next body.
    gen._tagged_opt_read: dict[str, tuple] = {}
    # This function's higher-order parameters whose declared default names
    # a compiled generator of this compile — `{param: generator api}`.
    # Per-FUNCTION, like every other map here (and reset HERE, not left to
    # `gen_func`, because a lifted closure's body runs `_reset_func` too and
    # would otherwise read the enclosing function's entries for a parameter
    # name that means something else here). `_lower_fnptr_call` reads it to
    # type the result of `walk(root)`; `gen_func` seeds it right after this
    # call, once `param_defaults` is in hand. See
    # `calls_shared._callable_param_generator_apis`.
    gen._callable_param_gen_api: dict[str, dict] = {}
    # The same shape for the ORDINARY function a higher-order parameter's
    # default names: `{param: the callee's return C type}`, so
    # `_lower_fnptr_call_value` stops handing back the homogenized int64_t
    # box for a `char *` / `MojoList *` result. Per-FUNCTION and reset HERE
    # for the reason the line above gives. Seeded in `gen_func` from
    # `calls_shared._callable_param_ret_types`, and for an A3 stack-switch
    # body from `_coro_body_callable_param_rets`.
    gen._callable_param_ret_types: dict[str, str] = {}
    # `{mut}`-capture-spec preloaded pointer temps (see _gen_lifted_
    # closure) -- reset per function so a stale entry from a
    # previously-compiled closure can never leak into an unrelated
    # function's body.
    gen._gimple_mut_ptr: dict[str, str] = {}
    gen._struct_field_owners.clear()
    # ENCLOSING function's own locals that some nested closure captures
    # BY REFERENCE (name -> pointee ctype) -- see _seed_mut_captured_
    # local_types's docstring for why these are "boxed" (heap-
    # allocated, the local itself declared as a POINTER) rather than
    # plain stack locals whose address is taken: `-fgimple` rejects a
    # stack local's address being taken anywhere in the function if
    # that same local is also the target of a cast-assignment or the
    # direct operand of a `return` statement elsewhere (confirmed via
    # a hand-reduced repro -- "non-register as LHS of unary operation"
    # / "invalid operand in return statement"), which real stdlib code
    # doing exactly that (std/memory/span.mojo's `Span.count`, hit
    # during this fix's own stdlib-dylib regression check) triggers
    # immediately. Boxing sidesteps the restriction entirely: the
    # local is a plain, never-address-taken pointer variable from
    # first declaration, so ordinary GIMPLE rules apply to IT, and
    # only its (separately allocated) pointee is ever accessed
    # in-place.
    gen._boxed_mut_locals: dict[str, str] = {}
    # PARAMETERS of this function that some nested closure captures BY
    # REFERENCE (mojo-level name -> the C identifier the incoming
    # parameter is actually declared under) -- see
    # `_plan_mut_captured_params`. Populated BEFORE the parameter list
    # is turned into a C signature (that is the whole point: the
    # parameter must be declared under a different C name so the
    # heap-boxed pointer local can carry the source-level name).
    # Reset per function for the same reason as the two dicts above.
    gen._mut_boxed_param_c: dict[str, str] = {}
    # Scalar locals/parameters whose address gets taken somewhere in this
    # function via `UnsafePointer(to=x)` / `Pointer(to=x)` (see
    # `_lower_call`'s handling of that plain-call keyword shape) --
    # pre-populated by name (no type needed -- `_lower_IdentExpr` already
    # computes ctype itself at read time) via `_seed_addressed_locals`
    # BEFORE any statement in the body compiles, mirroring `_seed_mut_
    # captured_local_types`'s identical whole-body-first-pass shape.
    # Reset per function so a stale entry can never leak into an
    # unrelated function's body. Every READ of a name in this set
    # (`_lower_IdentExpr`) is materialized through a fresh register temp
    # instead of handing back the now-addressable C variable directly --
    # see that branch's own docstring for why (`-fgimple` rejects a
    # stack local's address being taken anywhere in the function if that
    # same local is also directly `return`ed/cast-assigned/read-without-
    # materializing elsewhere -- confirmed to apply regardless of
    # whether that other use is BEFORE or AFTER the address-of in
    # program order, since GCC's addressability analysis is whole-
    # function, not flow-sensitive: std/collections/list.mojo's SIMD
    # `extend` reads `value.size` textually BEFORE its own `UnsafePointer
    # (to=value)` a few lines later, and marking `_addressed_locals`
    # only AT the address-of statement itself left that earlier read
    # unprotected -- a real regression this whole-body pre-pass fixes).
    gen._addressed_locals: set = set()
    # key-temp -> the int64_t local it was converted from, for a dict key /
    # comparison operand `_char_to_cstr(..., transient=True)` heap-formatted:
    # `_emit_call` frees it right after the one call that consumes it. Temp
    # names repeat across functions, so this MUST reset per function (a stale
    # entry would free a temp that never owned anything). See doc/MEMORY.html.
    # Emptied IN PLACE, not rebound to a new container (the four below exist
    # from GimpleGen.__init__): a dropped container is only garbage under
    # CPython; self-hosted, each function leaked its old set/dict and every
    # temp-name string in it (2.7M strings on `--dump-full fire.py`).
    gen._cstr_key_src.clear()
    gen._kw_key_src.clear()
    # Same reason as the two above: temp names repeat across functions, so a
    # stale entry would mark some other function's `_t3` as a known integer.
    # A miss here is harmless (the value falls back to the runtime's own
    # discriminator, i.e. today's behaviour) which is what makes this table
    # safe to seed only where the answer is provable.
    gen._fresh_vals.clear()   # per function: temp names repeat across functions
    # (TEMPs holding a fresh closure, `_fresh_closure_vals`, reset by REBIND in
    # the ownership-assignment section below, never in place: a nested lifted
    # closure's `save_func_state` holds a reference to the current object, and
    # an in-place `.clear()` here would empty the saved state the enclosing
    # function is restored to. Rebinding detaches `gen` from the saved object
    # first, exactly as `_fresh_vals`'s own reset does.)
    # The four the ownership work added are ASSIGNED here rather than cleared,
    # and the difference is not a style choice: they are not in
    # `GimpleGen.__init__`, so this is where they come into existence, and a
    # `.clear()` on an attribute that does not exist yet raises.  The three
    # above are cleared instead because `__init__` creates them and a rebind
    # there is a leak on the self-hosted path (see the note above).
    #
    # The subset of `_fresh_vals` whose value is a list that owns its own
    # string elements (see `_OWNS_STR_ELEMS`). A temporary that gets freed by
    # its consumer uses the same distinction, so it lives here rather than
    # being re-derived. A stale entry would make an unrelated list of
    # BORROWED strings be freed as if it owned them.
    gen._owned_str_elem_vals: set = set()
    # The NAMES (not temps) of owned locals whose value owns its string
    # elements; the free is emitted for the name at the scope exit.
    gen._owned_str_elem_names: set = set()
    # The values (not names) that are a CLOSURE — a bound method whose `self`
    # is the malloc'd environment emit_calls' constructor paired with it, so
    # both are one allocation unit and one free.
    gen._closure_vals: set = set()
    # The VALUES (temps) holding a FRESH CLOSURE a call returned: a callee
    # proven to hand back a brand-new capturing closure (returns_fresh_closure),
    # so the local bound to it may own the value — environment, `{mut}` boxes
    # and bound method — and free it with `mojo_closure_free` at its scope exit.
    # The caller-side counterpart of `_closure_vals` (a local lambda).
    gen._fresh_closure_vals: set = set()
    # The NAMES of owned locals bound to a closure; the free is emitted for the
    # name at the scope exit.
    gen._owned_closure_names: set = set()
    # The ENV VARS of nested `def`s this function owns -- a plain malloc block
    # each, freed with a bare `free` (there is no bound method and no
    # `_reg_bound_method` entry to drop, so `mojo_closure_free` would be
    # wrong here). See `register_nested_env_free`.
    gen._owned_env_names: set = set()
    # Box pointers for {mut}-captured locals: freed at function exit when
    # _no_closure_escapes proves no closure built here can outlive the call.
    gen._owned_box_names: set = set()
    # Temps holding the raw word an UNTYPED `_mojo_dispatch_getattr` returned
    # (`_lower_MemberExpr` on a boxed receiver whose member no struct types
    # unambiguously): the value is a string, an int, or any handle, and only
    # the runtime can say which. `_stringify_value` asks it
    # (`mojo_cstr_or_int_str`) instead of formatting the word as a decimal.
    # A function body starts OUTSIDE every try/with emit frame. A lambda is
    # lifted -- and its body emitted -- while the enclosing function may be
    # inside a `try`, and that frame then intercepted the LAMBDA's `return`
    # as the try's own early return (`_elaborate_generic_call_lambda_1`
    # assigned a temp of the parent function and jumped to its finally).
    gen._emit_frames = []
    # The LOCALS such a word was bound to (`x = obj.attr`, or one slot of an
    # unpack whose source carries no element type): same question, asked of
    # the name, because a later read of the local is the local itself.
    #
    # An UNANNOTATED PARAMETER is bound to such a word by its callers: see
    # `_cur_untyped_params` ("a container, a string, None or an int"), which
    # was already the input to the truthiness question. Seeded here, at the
    # one point the set is created, because every kind-sensitive consumer
    # asks `_dyn_word_locals` and not `_cur_untyped_params`.
    # An explicit add loop, not `set(other_set)`: the self-hosted copy constructor
    # of a set did not carry the names across, so `_is_dyn_word` was false for an
    # untyped parameter and `1 + a` lowered through the plain-add arm.
    gen._dyn_word_locals: set = set()
    gen._capture_word_reads: set = set()
    for _up in gen._cur_untyped_params:
        gen._dyn_word_locals.add(_as_str(_up))
    # Temp names `_ldm_get` boxed for a no-default `d.get(k)`: a store of one
    # into a container/pointer local unwraps it (see emit_stmts). Temp names
    # restart per function, so the set does too.
    gen._dict_get_boxed_temps: set = set()
    # Parameters declared `= None` (tagged words) are recorded at the top of this
    # function (`gen._cur_default_none_params = set(default_none_params ...)`). They
    # were RESET to the empty set here, below that assignment, so every reader
    # (`_cur_boxed_params`, `_keep_tagged_arg`) saw none.
    # Temp/var name -> (dict_temp, key_temp, key_ctype) for a `d[k]` read
    # whose value kind is only known on the slot at runtime. Repr/stringify
    # can ask the runtime (`mojo_dict_repr_slot`) instead of printing the raw
    # int64_t word. Cleared/overwritten on reassignment.
    gen._dict_slot_reads: dict = {}
    # Untyped list element read -> its None-keeping twin (see the subscript arm).
    gen._untyped_keep_none: dict = {}
    # Dict subscript read -> (dict, key, key ctype), for an identity test against None.
    gen._dict_read_src: dict = {}
    # name of a SET -> the element kinds its `.add(...)` call sites added, in
    # source order. Kept so a set that ends up mixing kinds (an int beside a
    # string and a None) can be marked as described PER SLOT rather than by
    # one uniform element type: `sorted(s, key=str)` then reads each element
    # by its own kind instead of trusting the LAST add's ctype (which read
    # the int 0 and the None word as a NULL string — containers/26). The
    # kinds are STATIC per call site, so a loop's one `add` contributes one
    # entry; only "are they all the same?" is ever asked.
    gen._set_elem_kinds: dict = {}
    # Values and locals known to hold a CLASS made at run time (`type(n, bases, ns)`) or an
    # INSTANCE of one (a call of such a class): `('v', temp)` / `('l', local)` -> 'class' |
    # 'inst'. A method call or `isinstance` on them goes to the class table, never to the
    # container/struct method guesses an untyped word otherwise gets.
    gen._rtobj_kinds: dict = {}
    # Facts about a VALUE, keyed by the name that holds it. Names restart in
    # every function (`_t1`, and locals such as `g`), so each of these starts
    # empty: until 2026-11-16 these four were created once per module and
    # never reset, and a later function's `_t7` or `g` inherited what an
    # earlier function's had been (`test_gimple_lint.py` checks that every
    # table `carry_value_info` copies is reset here).
    gen._struct_formats = {}
    gen._generator_var_api = {}
    gen._async_var_api = {}
    gen._taskgroup_var_api = {}
    # A parameter ANNOTATED `object` is such a word by declaration: whatever
    # the call sites pass, the function's own code may not assume a kind.
    # The same holds for a parameter annotated with a BARE NAME this
    # translation unit knows no type for — a TypeVar (`P = TypeVar("P",
    # bound="Parser")` is an ordinary call the backend has no table for, so
    # `self: P` arrives here as the bare name `P` with no recorded type and
    # erases to the int64_t word). Whatever a call site binds, the function's
    # own code may not assume a kind: a method call on it must ask the
    # runtime (emit_methods' dyn-word dispatch), not the scalar identity
    # stub. Measured origin: Tools/cases_generator/parsing.py's
    # contextual_wrapper — the stubbed `self.getpos()` bound begin/end to
    # the PARSER POINTER and dropped `self.setpos(begin)`, so every node
    # it wrapped carried a context whose .begin/.owner were the parser
    # (COMPILE_FAIL_Tools_cases_generator_analyzer-part3-part2, doc deleted with the fix).
    if params is not None:
        for _dwp in params:
            if (isinstance(_dwp, (tuple, list)) and len(_dwp) > 1
                    and isinstance(_dwp[1], str) and _dwp[1].strip() == 'object'):
                gen._dyn_word_locals.add(_as_str(_dwp[0]))
            elif (isinstance(_dwp, (tuple, list)) and len(_dwp) > 1
                    and isinstance(_dwp[1], str)):
                _dwn = _as_str(_dwp[1]).strip()
                if (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', _dwn)
                        and _dwn not in ('object', 'Self', 'self', 'Any', 'None', 'NoneType')
                        and not gimple_ctypes.type_map_has(_dwn)
                        and _dwn not in (gen.struct_field_types or {})
                        and _dwn not in (getattr(gen, '_compiled_modules', None) or set())):
                    gen._dyn_word_locals.add(_as_str(_dwp[0]))
    # Names of values whose per-slot element kinds are recorded ON THE VALUE
    # (`struct.unpack` of a mixed format, and a local bound from one) — the
    # marker that makes a read with no compile-time slot index (iteration, a
    # computed subscript) lower as a BOXED read. Per-function by DESIGN, and
    # that is what `_infer_return_maybe_kinds`'s own docstring says: "inside
    # one function the marker rides along on the local name"; the cross-
    # function half is `_return_maybe_kinds`, keyed by CALLEE name, precisely
    # because a temp name cannot survive a return.
    #
    # So it has to be reset here, and did not used to be: `temp_counter`
    # restarts at 0 in every function's prologue (two lines above), so every
    # function's temps are `_t1.._tN` again, while this set accumulated one
    # entry per NAME for the whole module. A function whose loop-iterable temp
    # then reused a name an earlier function had registered read that list
    # through `mojo_list_get_boxed` instead of the accessor its element type
    # calls for. Measured on this tree, on a change to build_stdlib_dylib.py
    # that shifted nothing but temp numbering: both
    # `for e in reflect.collect_runtime_exports_h(...)` loops (in
    # `runtime_export_entries` and `build_stdlib`) stopped compiling with
    #
    #     error: assignment to 'char *' from 'long long int' makes pointer
    #            from integer without a cast [-Wint-conversion]
    #
    # because the runtime-dispatched DICT arm had already declared the shared
    # target `char * e` and the LIST arm then stored a box into it. The
    # hand-reduced form is in test_gimple.py's
    # `kinds_marker_does_not_leak_into_a_later_function`: same program, one
    # extra `s = 'ab'` in the second function, and the emitted C goes from one
    # `mojo_list_get_boxed` (the one the mixed literal earns) to two. On a
    # plain int list the two accessors return the same word, so that case is a
    # C-shape divergence only — which is the other reason not to leave it: a
    # divergence nobody can see is one nobody looks for.
    # Names whose elements are inner lists of MIXED kinds, as seeded from the
    # cross-call contract (`_param_nested_mixed`) for this function's params.
    # Per function for the same reason `_maybe_kinds_vals` is: a param's
    # kind-mixing is a fact about this function's own binding.
    gen._nested_mixed_names: set = set()
    # Values that are a BOX — a heap cell a float had to be written into,
    # because a float has no int64_t spelling — read out of a heterogeneous
    # container at a slot index that is not a compile-time constant (see
    # emit_calls.py's subscript arm and emit_loops.py's loop-target arm, the
    # two writers). Every int64_t consumer of such a value routes through
    # `mojo_box_int` / `mojo_repr_boxed` rather than reading the box's own
    # address.
    #
    # Reset HERE for exactly the reason `_maybe_kinds_vals` above is, and it
    # is the same leak in the same shape: both sets are keyed by C NAMES, the
    # entries include TEMPS (`_tN`, and `temp_counter` restarts at 0 in every
    # function's prologue two lines up), and neither was being cleared, so a
    # later function's `_t160` matched an EARLIER function's box. Measured on
    # this tree, in emit_loops.py's `_gen_for_dict`:
    #
    #     _t160 = _slit_10052;
    #     _t161 = mojo_box_double (_t160);      /* _t160 is a char * */
    #
    # i.e. an ordinary string literal was unboxed as a float because some
    # earlier function's dict loop had registered a temp of the same name
    # (gcc: "passing argument 1 of 'mojo_box_double' makes integer from
    # pointer without a cast"). The dict-loop temp that made this reachable is
    # `_t160`'s producer in `mojo/backend_gimple/emit_loops.py`'s own
    # `_mkv` arm — the `_boxed_vals.add(cvar)` there — so the two sites are
    # one bug, not two.
    #
    # Per-function is correct rather than merely safe: like
    # `_maybe_kinds_vals`, a box is a property of the VALUE, and a temp name
    # cannot outlive the function that made it — the cross-function half is a
    # different table entirely (`_return_maybe_kinds`, keyed by CALLEE name).
    # Left ASSIGNED for the same reason as the four tables above: it is
    # created in `GimpleGen.__init__`, but a rebind there is a leak under the
    # self-hosted compiler, so it is emptied where every other per-function
    # table is.
    gen._func_value_names.clear()
    # The per-slot kind of a `struct.unpack` result (and of a local bound
    # from one), in the long-form spelling the statically-indexed MojoList
    # subscript reads. Same storage SHAPE as the two sets above — keyed by C
    # NAMES that include temps, where `temp_counter` restarts at 0 for every
    # function — and it was the last one still accumulating for the whole
    # module, so a later function's `_tN` read an EARLIER function's entry.
    # Measured: `fn make(): return struct.unpack('<if', buf[0])` followed by
    # `fn uniform(): return struct.unpack('<HH', buf[0])` gave the CALLER of
    # `make` the kinds `['int','int']` — the SECOND function's format, because
    # that function had overwritten the shared `_t9` key — so `u[1]`, a float
    # slot, was read through `mojo_list_get_int` and printed
    # `4602678819172646912`. Per-function is correct, not merely safe: this
    # table's cross-function half is `_return_value_slot_kinds`, keyed by
    # CALLEE name, whose value the call site copies onto its own temp AFTER
    # this reset (see `_lower_named_call`).
    gen._struct_slot_kinds.clear()
    # Temps holding a heap string THIS function's own concatenation lowering
    # just built (`_emit_str_cat`) and that nothing else can hold yet. The
    # parent concatenation that consumes one as a direct operand frees it.
    # Same per-function reset requirement as `_cstr_key_src`.
    gen._fresh_str_tmps.clear()
    gen.loop_stack:  list[tuple[str,str]] = []
    gen.exc_depth    = 0
    # Entry `len(loop_stack)` of each currently-open `try` body. A
    # `break`/`continue` that targets a loop already open at try-entry
    # must emit a `mojo_exc_pop()` first (see
    # `_emit_try_loop_exit_exc_pops`); the former `gen._emit` nested-
    # closure interception that used to do this was not run by the
    # self-hosted backend.
    gen._try_loop_protect: list = []
    # The `finally` BODY list of each currently-open `try`, in the same
    # order as `_try_loop_protect` (None for a try with no finally). A
    # `break`/`continue` that jumps out of a try-with-finally has to RUN
    # that finally before the jump — see
    # `_emit_try_loop_exit_exc_pops`.
    gen._try_finally_bodies: list = []
    # Set True by _gen_stmt_TryStmt / the with-__exit__ path in
    # _gen_stmt_WithStmt whenever THIS function's own body (not a
    # nested closure's — those get their own _reset_func/flag) emits a
    # real `setjmp(...)`. Consulted by _gen_struct_method /
    # _gen_lifted_closure when emitting their C signature: a
    # `__GIMPLE`-tagged function's body bypasses gcc's normal
    # frontend gimplification pass, which is what marks a
    # setjmp-containing function's CFG with the special "returns-
    # twice" abnormal-edge handling real setjmp/longjmp semantics
    # require -- confirmed via a hand-reduced, Mojo-independent C
    # repro that `longjmp` into a `__GIMPLE`-tagged function's
    # `setjmp` frame reads back all-zero and segfaults. See
    # “setting/getting an arbitrary attribute on a generically-typed object”'s
    # "Segfault root-caused" section. gen_func (free functions) has
    # always deliberately been non-`__GIMPLE` (LENIENT) already, so
    # this flag only matters for the two `__GIMPLE`-tagged code
    # paths.
    gen._func_used_setjmp: bool = getattr(gen, '_stdlib_mode', False)
    gen.func_ret_type: str             = ''
    # The Mojo-level return ANNOTATION ('String', 'Bool', ...), kept
    # beside func_ret_type's C spelling: the return-arm check needs to
    # know whether the annotation is itself a scalar, which `Bool *`
    # cannot say.
    gen.current_func_ret_ann: str      = ''
    gen._last_was_terminal: bool       = False
    # Computed once, reused for both the _elem_types and _dict_val_types
    # seeds just below -- see _locally_bound_names' own docstring.
    _reset_locally_bound = gen._locally_bound_names(body, params)
    # Container / layout state.
    # Seeded from self._global_elem_types (populated once by gen_module's
    # Phase 1.7 pre-scan, never reset) rather than starting empty -- a
    # module-level global container's element type means the same thing
    # in every function, so it must survive this per-function reset the
    # same way _field_elem_types already does for struct fields. Without
    # this seed, EVERY read of a global list/dict inside any function
    # (not just _toplevel) silently defaulted to int64_t, even though
    # Phase 1.7 had already correctly inferred the real type moments
    # earlier — a genuine, silent wrong-value bug, not a compile
    # failure. See bugs/hard/CODEGEN_reset_func_wipes_global_container_
    # type_inference.md.
    #
    # Names LOCALLY bound anywhere in this function's own body (per
    # _locally_bound_names, real Python scoping: any assignment target
    # anywhere in the function makes that name local for the WHOLE
    # function) are excluded from the seed entirely -- confirmed via a
    # real segfault otherwise: a local `path_separators = [42, 43]`
    # shadowing the global `path_separators: list[str]` inherited the
    # seeded char* element type for its OWN static return-type
    # inference (which runs as an early syntactic pre-pass, before any
    # of the function's own assignments are actually processed, so it
    # has no notion of "this name gets reassigned partway through" —
    # only "is there currently an entry for this bare name"). The
    # existing per-assignment write sites (e.g. _gen_stmt_AssignStmt)
    # DO correctly overwrite _elem_types once the body is actually
    # generated statement-by-statement, but a static pre-pass reading
    # the table before that point would otherwise see the wrong,
    # global-seeded entry for a name Python itself treats as local
    # for this entire function.
    # explicit loop + `_as_str`, NOT `{k: v for k, v in
    # gen._global_elem_types.items() if ...}`: a dict comprehension with a
    # 2-tuple `.items()` target boxes both k and v on the self-hosted
    # path, so `_elem_of(name)` later returned a boxed/garbage value that
    # `_declare_var`'s `mojo_str_cat` ran `strlen()` on — a hard segfault
    # on the single-TU `--dump myinterpreter.py` (list comprehension over
    # a container with a seeded element type).
    gen._elem_types = {}   # container var → element C type
    for _gek in gen._global_elem_types:
        _gek_s = _as_str(_gek)
        if _gek_s not in _reset_locally_bound:
            _elem_put(gen, _gek_s, _as_str(gen._global_elem_types[_gek]))
    gen._nested_elem_types: dict[str, str] = {}
    # locals whose PythonObject box holds a double LITERAL's bits (part 4,
    # further, test_python_object): `var py_float = PythonObject(0.123...)`
    # — recorded in _gen_stmt_VarDecl, read by the `Float64(py=<local>)`
    # ctor arm, which must BITCAST the word rather than convert its value.
    gen._pybox_double_vars = set()
    # every local whose value statically produces a PythonObject box (the
    # broader set above; see _py_box_expr in calls_shared) — the box-binform
    # dispatch gate (emit_exprs) and the truediv double-bits fallback both
    # read it.
    gen._pybox_vars = set()
    # Per-function, keyed by C temp/value NAMES (`_t40`, ...) which repeat
    # across functions — so a stale entry (e.g. `_dict_items_val_elems
    # ['_t40'] = 'int'` from a `sorted(d.items())` in an earlier function)
    # otherwise poisons the NEXT function's identically-named temp
    # (`_t40 = node->elifs` -> `for _, eb in _t40` decided slot 1 was
    # `int`, truncating a list pointer to 32 bits -> SEGV in the compiled
    # `_collect_return_elems`).
    gen._dict_items_val_elems: dict[str, str] = {}
    gen._dict_items_int_keys: set = set()
    # ...and the third pair shape: an items list whose KEY domain is a runtime
    # fact (mixed stores, a tuple key). Slot 0 is then an int64_t word read
    # boxed, exactly as the int-keyed set above reads an integer, because the
    # runtime's pair kinds row says what each slot 0 holds.
    gen._dict_items_mixed_keys: set = set()
    gen._dict_item_int_key_vars: set = set()
    gen._int_key_loop_vars: set = set()
    gen._tuple_slot_types: dict[str, list] = {}
    # Per-slot types of the TUPLE ELEMENTS of a list value (the split twin of
    # `_tuple_slot_types`, which describes a tuple VALUE's own slots). Reset
    # per function like every other temp-keyed table: temp names recycle.
    gen._elem_tuple_slots: dict[str, list] = {}
    gen._tuple_bool_slots: dict[str, list] = {}
    # NOTE: `gen._return_slot_types` (the name-keyed, CROSS-function half of
    # per-slot tuple types, written at a return and read at a later call
    # site) is deliberately NOT re-created here. It is initialized once per
    # MODULE in gimple_codegen.py's setup, next to `_return_elem_types` —
    # resetting it per function would discard every callee whose body was
    # emitted before the caller's.
    gen._dict_item_pair_vars: dict[str, str] = {}
    # `it = iter(<list>)` inside ordinary codegen (incl. an A3 stack-switch
    # generator body): C-name of the iterator local -> {'list','cursor','elem'}.
    # `next(it)` advances the shared int64_t cursor temp; a following
    # `for x in it:` resumes from it (single-pass Python iterator semantics).
    # Mirrors gimple_cpp_core.py's `_cpp_list_iter_cursor` for the old cpp
    # coroutine path. Reset per function like the other body-local tables here.
    gen._list_iter_cursor: dict = {}
    # Call-result temps holding a container of statically UNKNOWN kind (see
    # `gen._boxed_container_vals`'s own comment). Value-keyed, so reset per
    # function with the rest of them.
    gen._span_mut_params: dict[str, bool]  = {}  # param/var name → literal Span/StringSlice mut=True/False
    # NOTE: _field_elem_types is intentionally NOT reset here — it stores
    # per-struct metadata that must persist across function boundaries
    # (set during __init__ field assignments, read at any later field
    # access site).  Initialized once in __init__.
    # Actual type of int64_t-boxed pointers, keyed by temp/var name. MUST reset
    # per function: temp names (_tN) recycle, so a stale entry from one function
    # would mis-type a same-named temp in the next (e.g. an open() file handle
    # read as a leftover MojoSet*, emitting MojoSet_read).
    gen._actual_types:    dict[str, str]   = {}
    # ...then re-seeded from the module-scope Phase-1.7 record for globals
    # whose boxed field holds a known struct pointer (same shadow-exclusion and
    # loop shape as the `_global_elem_types` seed above). Without it a function
    # reading such a global before `_toplevel` ran the store saw a plain word.
    for _gatk in gen._global_actual_types:
        _gatk_s = _as_str(_gatk)
        if _gatk_s not in _reset_locally_bound:
            gen._actual_types[_gatk_s] = _as_str(gen._global_actual_types[_gatk])
    # Flow-sensitive `isinstance()` narrowing. Inside the then-branch of
    # `if isinstance(E, SomeStruct):` (and `and`-chains of such tests),
    # every read of E is known to be a `SomeStruct *` — the guard the
    # source already wrote. Key: "i:<name>" for an IdentExpr E, or
    # "m:<obj>.<member>" for a MemberExpr E with an IdentExpr base. Value:
    # (ctype, c_value). _lower_IdentExpr / _lower_MemberExpr consult this
    # before their generic type-erased handling; _gen_stmt_IfStmt sets and
    # restores it around each guarded body. Reset per function like every
    # other per-body table here.
    gen._narrowed_exprs:  dict             = {}
    # Function PARAM name -> the bare struct name its Mojo annotation
    # names, when that annotation's base is a known struct (e.g.
    # `downgrade: ArcPointer[Self.T]` → 'ArcPointer'). The ABI can box
    # such a param to a generic scalar/pointer (`int64_t`/`int64_t *`)
    # that loses the struct identity entirely, so _lower_MemberExpr
    # consults this map to recover the real struct-pointer type to cast
    # to before a `->member` access. Reset per function: param names
    # recycle and struct identity must never leak across functions.
    gen._param_struct_types: dict[str, str] = {}
    # MojoBoundMethod* var/temp name -> the bound method's real return
    # type, so a later call through the value (_lower_bound_method_call)
    # narrows the result correctly instead of always assuming int64_t.
    # Reset per function for the same reason _actual_types is: temp
    # names (_tN) recycle across functions. See _lower_bound_method_value.
    gen._bound_method_ret_types: dict[str, str] = {}
    # Stage 5c: the same value-keyed sets for "this callable's lifted body
    # returns a scalar beside None". Reset per function for the same reason;
    # the cross-function half is `_return_bound_method_tagged` /
    # `_return_callable_tagged` / `_return_slot_tagged` (module scope).
    gen._bound_method_tagged: set = set()
    gen._callable_tagged: set = set()
    gen._tuple_slot_tagged: dict = {}
    # Names bound from an unpack slot whose kind is `none` (the shared None
    # box): the bind keeps the box instead of unwrapping it to 0.
    gen._tuple_none_targets: set = set()
    # Lowered temps read for DESTRUCTURING or a CALL ARGUMENT out of a
    # kind-carrying container (`_tuple_elem_value`'s boxed arm): the binder
    # keeps a None box among them instead of flattening it (see
    # `mojo_unbox_keep_none`), and a call keeps a None/bool box (see
    # `mojo_unbox_keep_none_bool`). Reset per function because temps are.
    gen._keep_none_unbox_vals: set = set()
    # Any callable VALUE (a lambda's `_funcptr_X` static, a bound-method
    # handle, a struct method taken as a value) -> that callee's real return
    # type. The `mojo_fnptr_call_N` / `mojo_maybe_bound_call_N` helpers are
    # the homogenized `int64_t` convention — the RIGHT thing for the box they
    # hand back — but the CALLEE is the one that knows the type, so a `_Bool`,
    # a `double` or a `char *` came back widened: `e = lambda: False;
    # print(e())` printed `0` and `e = lambda: "hi"; print(e())` printed its
    # own pointer decimal. Recorded where the value is materialized (see
    # `_lower_LambdaExpr`) and read by `_lower_fnptr_call_value`.
    # Reset per function for the same reason _bound_method_ret_types is: temp
    # names (_tN) recycle across functions.
    #
    # Seeded from self._global_callable_ret_types (Phase 1.7, never reset)
    # for the same reason `_elem_types` is seeded from `_global_elem_types`
    # below: a MODULE global's callable return type means the same thing in
    # every function, and the store that would record it (`_toplevel`) is
    # emitted after every ordinary function, so without the seed the very
    # call this table exists for — `e = lambda: False` at module scope, then
    # `print(e())` inside a function — kept the widened int64_t answer.
    gen._callable_ret_types = {}
    for _gvk in gen._global_callable_ret_types:
        _gvk_s = _as_str(_gvk)
        if _gvk_s not in _reset_locally_bound:
            gen._callable_ret_types[_gvk_s] = _as_str(gen._global_callable_ret_types[_gvk])
    for _gvk in getattr(gen, '_global_func_value_names', ()):
        _gvk_s = _as_str(_gvk)
        if _gvk_s not in _reset_locally_bound:
            gen._func_value_names[_gvk_s] = _as_str(gen._global_func_value_names[_gvk])
    # A DICT's lowered value -> the SINGLE callable return type stored into
    # it, or '' for "more than one distinct type, so no answer". The rule is
    # the same unanimity-or-nothing rule every other inference in this file
    # follows, and it is applied HERE, at the store, where the store site
    # actually knows what it just stored — so the consumer (the one
    # `d[k](...)` call site) is a plain `or 'int64_t'`. A dict is the one
    # container whose value type is a single slot, so a per-key table does not
    # exist; the single agreed return ctype is enough, because the consumer
    # only uses the answer when it is UNANIMOUS. A dict holding callables of different return
    # types records '' (ambiguous) and the consumer keeps the old int64_t
    # answer, which is the pre-existing behaviour — never a new wrong one.
    # Without any of this, `d['k'] = lambda: False; print(d['k']())` printed
    # `0`: the callable's return type was lost at the store, exactly as it
    # was at the call before `_callable_ret_types` existed.
    #
    # The value type is `str`, not `set`. This used to be a set of every
    # ctype stored, with the consumer doing `next(iter(_seen))` when the set
    # had one element — and that spelled two defects the self-host closure
    # then failed on. (a) A struct field set by attribute assignment has no
    # StructDef `type_ann` for `_annotation_dict_val_type` to read, so
    # `.get()` on this field came back `int64_t`, not `MojoSet *`: `len()`
    # then guessed "a list", the for-loop guessed "a dict", and `next()`
    # matched no lowering at all and emitted a call to a `next` symbol that
    # does not exist — `fire.py --dump-full` compiled clean and then died at
    # `ld: undefined _next`, out of `_lower_call`. (b) A `dict[str, str]`
    # field DOES have a working accessor (`_callable_ret_types` right above
    # is read with `mojo_dict_get_str`), so keeping the agreed type as the
    # value removes the inference gap instead of working around it. The
    # unanimity rule is unchanged and is now enforced where the value is
    # stored, where the store site actually knows.
    # Reset per function for the same reason as the maps above.
    gen._container_callable_ret = {}
    gen._dict_key_callable_ret = {}
    # Stage 5c: containers holding a callable whose lifted body's return slot
    # is a scalar beside None (`_ret_boxed_names`), keyed like the map above.
    gen._container_callable_tagged = {}
    # Seeded from self._global_container_callable_ret (Phase 1.7, never reset)
    # for the same reason `_elem_types` is seeded from `_global_elem_types`
    # just above: a module-level dict of callables means the same thing in
    # every function, and without the seed a `d['k']()` inside any FUNCTION
    # kept the homogenized int64_t answer — the store lives in `_toplevel`,
    # which is emitted AFTER every ordinary function, so the per-function
    # reset wiped whatever the store had recorded. A '' entry (the ambiguity
    # answer) is carried across verbatim, and every consumer reads it
    # `or 'int64_t'`, so seeding it is the pre-existing behaviour and never
    # a new wrong one. Explicit loop + `_as_str`, NOT a dict comprehension
    # over `.items()`: the same self-host boxing gap the `_elem_types` seed
    # above records.
    for _gck in gen._global_container_callable_ret:
        _gck_s = _as_str(_gck)
        if _gck_s not in _reset_locally_bound:
            gen._container_callable_ret[_gck_s] = _as_str(gen._global_container_callable_ret[_gck])
    # Builtin-container method bound as a first-class VALUE (`append =
    # l.append`, the classic accumulator-aliasing idiom) — key: the C
    # name of the temp/var holding the boxed value; value: (receiver
    # ctype, receiver hidden-local C name, method name). A later call
    # through the stored value (_lower_named_call / _gen_stmt_ExprStmt's
    # statement-level twin) lowers as a DIRECT container-method call on
    # the recorded hidden receiver local, reusing _lower_list_method/
    # _lower_dict_method/_lower_set_method verbatim — so per-call-site
    # int/str element dispatch behaves exactly like the direct
    # `l.append(x)` spelling. The receiver is captured into its own
    # void* hidden local at the reference site, so rebinding the source
    # variable afterwards can't redirect an already-taken bound method.
    # Reset per function for the same reason _bound_method_ret_types is:
    # temp names (_tN) recycle across functions. See
    # _lower_builtin_method_value.
    gen._builtin_method_values: dict[str, tuple] = {}
    # Local variable names that have been assigned a `MojoBoundMethod *`
    # value at least once but whose DECLARED C type is not
    # `MojoBoundMethod *` (the var-type-inference join with another
    # branch's plain function-pointer / lambda value collapsed it to
    # `void *`/`int64_t`). A call through such a name must dispatch
    # dynamically (mojo_maybe_bound_call_N) — a bound method needs its
    # `self` re-supplied, a plain fnptr must NOT. Reset per function:
    # local names recycle. See _lower_maybe_bound_call.
    gen._bm_tainted_locals: set = set()
    # Names in THIS function bound to more than one distinct container kind,
    # which therefore have no container pointer type and are declared as the
    # int64_t box instead. Computed lazily by `mixed_container_locals` (it
    # walks the body, which is only available once `_reset_func` has it) and
    # cached here so the per-local declaration site asks once per function
    # rather than once per local. Reset per function for the same reason as
    # every map above: local names recycle.
    gen._mixed_container_locals = None
    # Names in THIS function bound to more than one distinct SCALAR kind
    # (`int` / `double` / `str`), which therefore have no single C type and
    # are declared as the `int64_t` box instead. The scalar twin of
    # `_mixed_container_locals`, computed lazily by `mixed_scalar_locals`
    # and reset per function for the same reason.
    gen._mixed_scalar_locals = None
    # The container/scalar twin: `mixed_value_locals`, reset for the same reason.
    gen._mixed_value_locals = None
    # Lazily filled by `emit_exprs.none_bound_locals`: the locals some binding
    # in this function sets to the literal `None`. Per function, because local
    # names recycle.
    gen._none_bound_names = None
    # Lazily filled by `emit_exprs.none_only_locals`: the locals that hold
    # `None` at every read (a membership needle). Per function, for the same
    # reason.
    gen._none_only_names = None
    # Lazily filled by `pure_none_locals`: the locals every binding of which is
    # the literal None (a sound copy-source fact). Per function, same reason.
    gen._pure_none_names = None
    # Lazily filled by `emit_exprs.refs_only_locals`: the locals whose every
    # binding is provably None or a reference (stage 5c rule 1), so the bare
    # 0 word in the slot IS None and print/str spell it None. Per function,
    # for the same reason.
    gen._refs_only_names = None
    # Flow-sensitive None tracking: for each local, whether it's definitely None
    # at the current program point (join points merge states).
    gen._flow_none_state = {}
    # Pre-seed known global dicts with their value types so .get() uses the right function.
    # Also seeded from self._global_dict_val_types (Phase 1.7, never
    # reset) for the same reason _elem_types is seeded from
    # _global_elem_types just above — same shadowing exclusion too.
    gen._dict_val_types:  dict[str, str]   = {
        '_BIN_OPS': 'char *', '_GD_BIN_OPS': 'char *',
        **{k: v for k, v in gen._global_dict_val_types.items()
           if k not in _reset_locally_bound},
    }  # dict var → value C type
    # dict var/temp → its KEY DOMAIN (`int`/`str`/`mixed`, absent = `str`) —
    # see the field's comment in gimple_codegen.py. Reset with the value table
    # beside it, and for the same reason: local names recycle, so a domain this
    # function never recorded must not be inherited from another one.
    gen._dict_key_types:  dict[str, str]   = {}
    # dict var/temp → the value C type of the dicts held AS this dict's
    # values (one nesting level down); mirrors _nested_elem_types for lists.
    gen._dict_nested_val_types: dict[str, str] = {}
    gen._struct_layout:   dict[str, str]   = {}  # var_name → STACK|HEAP
    gen._layout_hint:  str             = gimple_solvers.LayoutSolver.HEAP  # for struct constructors
    gen.current_func_name: str         = ''
    gen._loop_depth:   int             = 0   # nesting depth for freq annotations
    # Closure state (set when generating a lifted inner function)
    gen._captures:   dict[str, str]    = {}  # captured var → ctype
    gen._env_param:  str               = ''  # name of env pointer ('_env')
    # Active env pointers for this outer function (inner_name → env_var)
    gen._closure_envs: dict[str, str]  = {}
    # Original inner function name for recursive call detection (set in _gen_lifted_closure)
    gen._inner_func_name: str          = ''
    # C keyword renaming: Python name → C name (for vars that clash with C keywords)
    gen._c_names:    dict[str, str]    = {}
    # Names currently bound by an `except <ExcType> as <name>:` clause in
    # this function (see _emit_except_handler, which adds/removes as it
    # enters/leaves each handler body — mirrors the had_c_name/
    # restore_c_name save-restore convention right next to it so nested/
    # shadowed except-as bindings and sequential try/except blocks in the
    # same function behave correctly). A caught exception object is
    # lowered as a bare `char *` message string (see _gen_stmt_RaiseStmt/
    # _emit_except_handler), not a real struct — so ordinary MemberExpr
    # field dispatch (which keys off `ot`, the C type) can never resolve
    # it. This set lets a MemberExpr's write/read lowering recognize
    # "this receiver is genuinely an except-as-bound exception object"
    # SYNTACTICALLY (the identifier's name, not its `char *` C type) and
    # route it through the dynamic-attribute dispatch machinery, without
    # broadening the type-keyed dispatch condition to match `char *` in
    # general (which is used pervasively for ordinary strings — see
    # “setting/getting an arbitrary attribute on a generically-typed object”'s
    # "Residual gap: caught exception objects" section for why that
    # broader fix was rejected as too risky).
    gen._except_as_names: set          = set()
    # name -> int64_t temp holding the caught exception's runtime type tag,
    # captured at handler entry while that tag is the live one (nested
    # handlers can overwrite the global slot). Read by `type(e).__name__`.
    gen._except_as_name_tags: dict     = {}
    # Names bound by `except <UserExcClass as e>` where that class is a
    # compiled STRUCT: those objects are instances, not message strings, so
    # print()/str() of the name is the message their `__init__` recorded (see
    # `_gen_print` and _lower_method_call's `Exception.__init__` arm). A
    # separate set from `_except_as_names` because that one means "this name
    # is the message TEXT" and drives member-read dispatch accordingly.
    gen._exc_obj_names: set            = set()
    # Names declared `global` inside this function — reads/writes route to module struct
    gen._func_declared_globals: set    = set()
    # Own-module global names THIS function has already read as globals during
    # lowering (recorded by emit_exprs._lower_IdentExpr when
    # `bare_global_read_plan` wins). A bare-name assignment in the function
    # routes to the globals struct only for a name the function has already
    # read as a global (the BUG-2026-018 read-then-write parity shape:
    # `_passed = _passed + 1` executes its RHS read first, then the store);
    # a first-binding write-only local (`g = 5` with no prior global read of
    # `g` in this function) stays a local, matching CPython and fire.py.
    gen._func_global_reads: set        = set()
    # Names declared `nonlocal` inside this function. Same scoping discipline as
    # `_func_declared_globals` (save/restore around a nested body, or a
    # declaration inside an inner function would leak into its parent), but the
    # consequence is different: the names must be captured FROM the enclosing
    # function rather than from the module.
    gen._func_declared_nonlocals: set = set()
    # True only while generating a module's own _toplevel()/_{module}_toplevel()
    # body (see _gen_toplevel) — distinguishes genuine module-scope statements
    # (whose assignments must persist to that module's globals struct) from a
    # real Python function's body (current_func_name is ALSO non-empty there,
    # e.g. '_cas_toplevel', so current_func_name alone can't tell them apart).
    gen._in_toplevel_gen: bool          = False
    # Module-level names bound by the top-level statements emitted SO FAR in
    # `_gen_toplevel` (append-ordered, module scope only). A `globals()` call
    # at module scope is lowered against this list — see
    # `lower_module_globals_read` / `note_toplevel_bindings`.
    gen._toplevel_bound_globals: list = []


# ── Per-function state snapshot ─────────────────────────────────────────────
#
# `_reset_func` owns every table that is "per FUNCTION" -- the C body being
# built, the temp/bb counters and every table keyed by a temp or local name.
# A lambda is lifted in the MIDDLE of its enclosing function
# (`_lower_LambdaExpr` -> `_gen_lifted_closure` -> `_reset_func`), so all of
# that state is the parent's and has to come back intact afterwards. That used
# to be an ad-hoc list of ~20 fields in `_lower_LambdaExpr`; the other ~50 were
# silently lost, and whichever the parent read next went wrong. The measured
# case: `sorted(d.items(), key=lambda kv: kv[1])` lost the `.items()` pair
# record (`_dict_items_val_elems`) of the list it was sorting, so the
# `for k, v in ...` that consumed it read both slots as integers.
#
# ONE snapshot of exactly the fields `_reset_func` resets, and `test_gimple.py`
# checks the two cannot drift: a field added to `_reset_func` and not here
# fails that check rather than corrupting the parent of the next lambda.
# Fields `_reset_func` empties IN PLACE (`.clear()` rather than a rebind; see
# its notes on the self-hosted leak) are kept as the object AND a copy of its
# contents (`*_items`), because the in-place clear would otherwise empty the
# snapshot too.
class FuncState:
    """Everything `_reset_func` resets, captured by `save_func_state`."""
    def __init__(self):
        self.fs_cur_func_body: list = []
        self.fs_cur_func_params: set = set()
        self.fs_cur_untyped_params: set = set()
        self.fs_cur_ref_used_params: object = None
        self.fs_cur_default_none_params: set = set()
        self.fs_cur_none_default_params: set = set()
        self.fs_cur_mixed_field_params: set = set()
        self.fs_cur_param_ann: dict = {}
        self.fs_cur_param_decl_ann: dict = {}
        self.fs_cur_bigint_params: set = set()
        # BUG-2026-035 (residual D): the fixed-width provenance tables are
        # per-function state that crosses the lifted-closure boundary (a
        # lambda is lowered mid-parent through `_reset_func`), so the
        # snapshot carries them like every other per-function table.
        self.fs_fw_locals: set = set()
        self.fs_fw_temps: set = set()
        self.fs_fw_const_locals: set = set()
        self.fs_cur_boxed_params: object = None
        self.fs_param_conflict_cache: dict = {}
        self.fs_opaque_container_locals: set = set()
        # `_function_ended` is set by a top-level `return` (and by a folded
        # comptime branch) and READ by the function/closure body loops, which
        # stop emitting once it is true. A LAMBDA is lifted in the middle of
        # its parent, so the lambda body's own `return` set the flag and the
        # parent's body loop then dropped every statement after the
        # `f = lambda ...` binding -- measured: `f = lambda n: n > 0;
        # print(7)` printed NOTHING, exit 0. It is in the snapshot for the
        # same reason as `_last_was_terminal`: a per-function flag that
        # crosses the lifted-closure boundary must be restored, not leaked.
        self.fs_function_ended: bool = False
        self.fsbb_counter: int = 0
        self.fstemp_counter: int = 0
        # Keyed by temp NAME (`_t20`); `_reset_func` clears it beside the
        # temp counter it restarts, so a lifted closure's reset would drop
        # the parent's not-yet-consumed literal-arg records (and the
        # parent's next `_t20` would then pack its real argument by the
        # lambda's record — the `self._is_kw("for")` shape in `_reset_func`).
        self.fs_literal_arg_nodes: dict = {}
        self.fs_fresh_vals: set = set()
        self.fs_fresh_str_tmps: set = set()
        self.fs_func_value_names: dict = {}
        self.fsdecls: list = []
        self.fsbody_lines: list = []
        self.fsvar_types: dict = {}
        self.fs_callable_param_gen_api: dict = {}
        self.fs_callable_param_ret_types: dict = {}
        self.fs_gimple_mut_ptr: dict = {}
        self.fs_boxed_mut_locals: dict = {}
        self.fs_mut_boxed_param_c: dict = {}
        self.fs_addressed_locals: set = set()
        self.fs_owned_str_elem_vals: set = set()
        self.fs_owned_str_elem_names: set = set()
        self.fs_closure_vals: set = set()
        self.fs_fresh_closure_vals: set = set()
        self.fs_owned_closure_names: set = set()
        self.fs_owned_env_names: set = set()
        self.fs_owned_box_names: set = set()
        self.fs_emit_frames: list = []
        self.fs_dyn_word_locals: set = set()
        self.fs_capture_word_reads: set = set()
        self.fs_dict_get_boxed_temps: set = set()
        self.fs_dict_slot_reads: dict = {}
        self.fs_untyped_keep_none: dict = {}
        self.fs_dict_read_src: dict = {}
        self.fs_set_elem_kinds: dict = {}
        self.fs_rtobj_kinds: dict = {}
        self.fs_struct_formats: dict = {}
        self.fs_generator_var_api: dict = {}
        self.fs_async_var_api: dict = {}
        self.fs_taskgroup_var_api: dict = {}
        self.fs_nested_mixed_names: set = set()
        self.fsloop_stack: list = []
        self.fsexc_depth: int = 0
        self.fs_try_loop_protect: list = []
        self.fs_try_finally_bodies: list = []
        self.fs_func_used_setjmp: bool = False
        self.fsfunc_ret_type: str = ''
        self.fsfunc_ret_ann: str = ''
        self.fs_last_was_terminal: bool = False
        self.fs_elem_types: dict = {}
        self.fs_nested_elem_types: dict = {}
        self.fs_dict_items_val_elems: dict = {}
        self.fs_dict_items_int_keys: set = set()
        self.fs_dict_items_mixed_keys: set = set()
        self.fs_dict_item_int_key_vars: set = set()
        self.fs_int_key_loop_vars: set = set()
        self.fs_tuple_slot_types: dict = {}
        self.fs_elem_tuple_slots: dict = {}
        self.fs_tuple_bool_slots: dict = {}
        self.fs_dict_item_pair_vars: dict = {}
        self.fs_list_iter_cursor: dict = {}
        self.fs_span_mut_params: dict = {}
        self.fs_actual_types: dict = {}
        self.fs_narrowed_exprs: dict = {}
        self.fs_param_struct_types: dict = {}
        self.fs_bound_method_ret_types: dict = {}
        self.fs_bound_method_tagged: set = set()
        self.fs_callable_tagged: set = set()
        self.fs_tuple_slot_tagged: dict = {}
        self.fs_container_callable_tagged: dict = {}
        self.fs_tuple_none_targets: set = set()
        self.fs_keep_none_unbox_vals: set = set()
        self.fs_callable_ret_types: dict = {}
        self.fs_container_callable_ret: dict = {}
        # The per-(container, key) half of the same record, reset beside
        # `_container_callable_ret` in `_reset_func`.
        self.fs_dict_key_callable_ret: dict = {}
        self.fs_builtin_method_values: dict = {}
        self.fs_bm_tainted_locals: set = set()
        self.fs_mixed_container_locals: object = None
        self.fs_mixed_scalar_locals: object = None
        self.fs_mixed_value_locals: object = None
        self.fs_pybox_double_vars: object = None
        self.fs_pybox_vars: object = None
        self.fs_tagged_opt_read: object = None
        self.fs_none_bound_names: object = None
        self.fs_none_only_names: object = None
        self.fs_pure_none_names: object = None
        self.fs_refs_only_names: object = None
        self.fs_flow_none_state: object = None
        self.fs_dict_val_types: dict = {}
        self.fs_dict_key_types: dict = {}
        self.fs_dict_nested_val_types: dict = {}
        self.fs_struct_layout: dict = {}
        self.fs_layout_hint: str = ''
        self.fscurrent_func_name: str = ''
        self.fs_loop_depth: int = 0
        self.fs_captures: dict = {}
        self.fs_env_param: str = ''
        self.fs_closure_envs: dict = {}
        self.fs_inner_func_name: str = ''
        self.fs_c_names: dict = {}
        self.fs_except_as_names: set = set()
        self.fs_except_as_name_tags: dict = {}
        self.fs_exc_obj_names: set = set()
        self.fs_func_declared_globals: set = set()
        self.fs_func_declared_nonlocals: set = set()
        self.fs_func_global_reads: set = set()
        self.fs_float_boxed_call_vals: set = set()
        self.fs_in_toplevel_gen: bool = False
        self.fs_toplevel_bound_globals: list = []
        self.fs_cstr_key_src: dict = {}
        self.fs_kw_key_src: dict = {}
        self.fs_struct_field_owners: dict = {}
        self.fs_struct_slot_kinds: dict = {}
        self.fs_cstr_key_src_items: dict = {}
        self.fs_kw_key_src_items: dict = {}
        self.fs_fresh_vals_items: set = set()
        self.fs_func_value_names_items: dict = {}
        self.fs_fresh_str_tmps_items: set = set()
        self.fs_struct_field_owners_items: dict = {}
        self.fs_struct_slot_kinds_items: dict = {}
        self.fs_local_bindings_cache: dict = {}
        self.fs_words: WordFacts = WordFacts()
        self.fs_words_snap: dict = {}


def save_func_state(gen) -> FuncState:
    """Snapshot the per-function state (see `FuncState`)."""
    st = FuncState()
    st.fs_cur_func_body = gen._cur_func_body
    st.fs_cur_func_params = gen._cur_func_params
    st.fs_cur_untyped_params = gen._cur_untyped_params
    st.fs_cur_ref_used_params = gen._cur_ref_used_params
    st.fs_cur_default_none_params = gen._cur_default_none_params
    st.fs_cur_none_default_params = gen._cur_none_default_params
    st.fs_cur_mixed_field_params = gen._cur_mixed_field_params
    st.fs_cur_param_ann = gen._cur_param_ann
    st.fs_cur_param_decl_ann = gen._cur_param_decl_ann
    st.fs_cur_bigint_params = gen._cur_bigint_params
    st.fs_fw_locals = gen._fw_locals
    st.fs_fw_temps = gen._fw_temps
    st.fs_fw_const_locals = gen._fw_const_locals
    st.fs_cur_boxed_params = gen._cur_boxed_params
    st.fs_param_conflict_cache = gen._param_conflict_cache
    st.fs_opaque_container_locals = gen._opaque_container_locals
    st.fsbb_counter = gen.bb_counter
    st.fstemp_counter = gen.temp_counter
    st.fs_literal_arg_nodes = gen._literal_arg_nodes
    st.fs_fresh_vals = gen._fresh_vals
    st.fs_fresh_str_tmps = gen._fresh_str_tmps
    st.fs_func_value_names = gen._func_value_names
    st.fsdecls = gen.decls
    st.fsbody_lines = gen.body_lines
    st.fsvar_types = gen.var_types
    st.fs_callable_param_gen_api = gen._callable_param_gen_api
    st.fs_callable_param_ret_types = gen._callable_param_ret_types
    st.fs_gimple_mut_ptr = gen._gimple_mut_ptr
    st.fs_boxed_mut_locals = gen._boxed_mut_locals
    st.fs_mut_boxed_param_c = gen._mut_boxed_param_c
    st.fs_addressed_locals = gen._addressed_locals
    st.fs_owned_str_elem_vals = gen._owned_str_elem_vals
    st.fs_owned_str_elem_names = gen._owned_str_elem_names
    st.fs_closure_vals = gen._closure_vals
    st.fs_fresh_closure_vals = gen._fresh_closure_vals
    st.fs_owned_closure_names = gen._owned_closure_names
    st.fs_owned_env_names = gen._owned_env_names
    st.fs_owned_box_names = gen._owned_box_names
    st.fs_emit_frames = gen._emit_frames
    st.fs_dyn_word_locals = gen._dyn_word_locals
    st.fs_capture_word_reads = gen._capture_word_reads
    st.fs_dict_get_boxed_temps = gen._dict_get_boxed_temps
    st.fs_dict_slot_reads = gen._dict_slot_reads
    st.fs_untyped_keep_none = gen._untyped_keep_none
    st.fs_dict_read_src = gen._dict_read_src
    st.fs_set_elem_kinds = gen._set_elem_kinds
    st.fs_rtobj_kinds = gen._rtobj_kinds
    st.fs_struct_formats = gen._struct_formats
    st.fs_generator_var_api = gen._generator_var_api
    st.fs_async_var_api = gen._async_var_api
    st.fs_taskgroup_var_api = gen._taskgroup_var_api
    st.fs_nested_mixed_names = gen._nested_mixed_names
    st.fsloop_stack = gen.loop_stack
    st.fsexc_depth = gen.exc_depth
    st.fs_try_loop_protect = gen._try_loop_protect
    st.fs_try_finally_bodies = gen._try_finally_bodies
    st.fs_func_used_setjmp = gen._func_used_setjmp
    st.fsfunc_ret_type = gen.func_ret_type
    st.fsfunc_ret_ann = gen.current_func_ret_ann
    st.fs_last_was_terminal = gen._last_was_terminal
    st.fs_function_ended = gen._function_ended
    st.fs_elem_types = gen._elem_types
    st.fs_nested_elem_types = gen._nested_elem_types
    st.fs_dict_items_val_elems = gen._dict_items_val_elems
    st.fs_dict_items_int_keys = gen._dict_items_int_keys
    st.fs_dict_items_mixed_keys = gen._dict_items_mixed_keys
    st.fs_dict_item_int_key_vars = gen._dict_item_int_key_vars
    st.fs_int_key_loop_vars = gen._int_key_loop_vars
    st.fs_tuple_slot_types = gen._tuple_slot_types
    st.fs_elem_tuple_slots = gen._elem_tuple_slots
    st.fs_tuple_bool_slots = gen._tuple_bool_slots
    st.fs_dict_item_pair_vars = gen._dict_item_pair_vars
    st.fs_list_iter_cursor = gen._list_iter_cursor
    st.fs_span_mut_params = gen._span_mut_params
    st.fs_actual_types = gen._actual_types
    st.fs_narrowed_exprs = gen._narrowed_exprs
    st.fs_param_struct_types = gen._param_struct_types
    st.fs_bound_method_ret_types = gen._bound_method_ret_types
    st.fs_bound_method_tagged = gen._bound_method_tagged
    st.fs_callable_tagged = gen._callable_tagged
    st.fs_tuple_slot_tagged = gen._tuple_slot_tagged
    st.fs_container_callable_tagged = gen._container_callable_tagged
    st.fs_tuple_none_targets = gen._tuple_none_targets
    st.fs_keep_none_unbox_vals = gen._keep_none_unbox_vals
    st.fs_callable_ret_types = gen._callable_ret_types
    st.fs_container_callable_ret = gen._container_callable_ret
    st.fs_dict_key_callable_ret = gen._dict_key_callable_ret
    st.fs_builtin_method_values = gen._builtin_method_values
    st.fs_bm_tainted_locals = gen._bm_tainted_locals
    st.fs_mixed_container_locals = gen._mixed_container_locals
    st.fs_mixed_scalar_locals = gen._mixed_scalar_locals
    st.fs_mixed_value_locals = gen._mixed_value_locals
    st.fs_pybox_double_vars = gen._pybox_double_vars
    st.fs_pybox_vars = gen._pybox_vars
    st.fs_tagged_opt_read = gen._tagged_opt_read
    st.fs_none_bound_names = gen._none_bound_names
    st.fs_none_only_names = gen._none_only_names
    st.fs_pure_none_names = gen._pure_none_names
    st.fs_refs_only_names = gen._refs_only_names
    st.fs_flow_none_state = dict(gen._flow_none_state or {})
    st.fs_dict_val_types = gen._dict_val_types
    st.fs_dict_key_types = gen._dict_key_types
    st.fs_dict_nested_val_types = gen._dict_nested_val_types
    st.fs_struct_layout = gen._struct_layout
    st.fs_layout_hint = gen._layout_hint
    st.fscurrent_func_name = gen.current_func_name
    st.fs_current_func_node = getattr(gen, '_current_func_node', None)
    st.fs_loop_depth = gen._loop_depth
    st.fs_captures = gen._captures
    st.fs_env_param = gen._env_param
    st.fs_closure_envs = gen._closure_envs
    st.fs_inner_func_name = gen._inner_func_name
    st.fs_c_names = gen._c_names
    st.fs_except_as_names = gen._except_as_names
    st.fs_except_as_name_tags = gen._except_as_name_tags
    st.fs_exc_obj_names = gen._exc_obj_names
    st.fs_func_declared_globals = gen._func_declared_globals
    st.fs_func_declared_nonlocals = gen._func_declared_nonlocals
    st.fs_func_global_reads = gen._func_global_reads
    st.fs_float_boxed_call_vals = gen._float_boxed_call_vals
    st.fs_in_toplevel_gen = gen._in_toplevel_gen
    st.fs_toplevel_bound_globals = gen._toplevel_bound_globals
    st.fs_cstr_key_src = gen._cstr_key_src
    for _k in gen._cstr_key_src:
        st.fs_cstr_key_src_items[_k] = gen._cstr_key_src[_k]
    st.fs_kw_key_src = gen._kw_key_src
    for _k in gen._kw_key_src:
        st.fs_kw_key_src_items[_k] = gen._kw_key_src[_k]
    for _k in gen._fresh_vals:
        st.fs_fresh_vals_items.add(_k)
    for _k in gen._func_value_names:
        st.fs_func_value_names_items[_k] = gen._func_value_names[_k]
    for _k in gen._fresh_str_tmps:
        st.fs_fresh_str_tmps_items.add(_k)
    st.fs_struct_field_owners = gen._struct_field_owners
    for _k in gen._struct_field_owners:
        st.fs_struct_field_owners_items[_k] = gen._struct_field_owners[_k]
    st.fs_struct_slot_kinds = gen._struct_slot_kinds
    for _k in gen._struct_slot_kinds:
        st.fs_struct_slot_kinds_items[_k] = gen._struct_slot_kinds[_k]
    st.fs_local_bindings_cache = gen._local_bindings_cache
    st.fs_words = gen._words
    st.fs_words_snap = gen._words.snapshot()
    return st


def restore_func_state(gen, st: FuncState) -> None:
    """Put back what `save_func_state` captured."""
    gen._cur_func_body = st.fs_cur_func_body
    gen._cur_func_params = st.fs_cur_func_params
    gen._cur_untyped_params = st.fs_cur_untyped_params
    gen._cur_ref_used_params = st.fs_cur_ref_used_params
    gen._cur_default_none_params = st.fs_cur_default_none_params
    gen._cur_none_default_params = st.fs_cur_none_default_params
    gen._cur_mixed_field_params = st.fs_cur_mixed_field_params
    gen._cur_param_ann = st.fs_cur_param_ann
    gen._cur_param_decl_ann = st.fs_cur_param_decl_ann
    gen._cur_bigint_params = st.fs_cur_bigint_params
    gen._fw_locals = st.fs_fw_locals
    gen._fw_temps = st.fs_fw_temps
    gen._fw_const_locals = st.fs_fw_const_locals
    gen._cur_boxed_params = st.fs_cur_boxed_params
    gen._param_conflict_cache = st.fs_param_conflict_cache
    gen._opaque_container_locals = st.fs_opaque_container_locals
    gen.bb_counter = st.fsbb_counter
    gen.temp_counter = st.fstemp_counter
    gen._literal_arg_nodes = st.fs_literal_arg_nodes
    gen._fresh_vals = st.fs_fresh_vals
    gen._fresh_str_tmps = st.fs_fresh_str_tmps
    gen._words = st.fs_words
    gen._words.restore_snapshot(st.fs_words_snap)
    gen._func_value_names = st.fs_func_value_names
    gen.decls = st.fsdecls
    gen.body_lines = st.fsbody_lines
    gen.var_types = st.fsvar_types
    gen._callable_param_gen_api = st.fs_callable_param_gen_api
    gen._callable_param_ret_types = st.fs_callable_param_ret_types
    gen._gimple_mut_ptr = st.fs_gimple_mut_ptr
    gen._boxed_mut_locals = st.fs_boxed_mut_locals
    gen._mut_boxed_param_c = st.fs_mut_boxed_param_c
    gen._addressed_locals = st.fs_addressed_locals
    gen._owned_str_elem_vals = st.fs_owned_str_elem_vals
    gen._owned_str_elem_names = st.fs_owned_str_elem_names
    gen._closure_vals = st.fs_closure_vals
    gen._fresh_closure_vals = st.fs_fresh_closure_vals
    gen._owned_closure_names = st.fs_owned_closure_names
    gen._owned_env_names = st.fs_owned_env_names
    gen._owned_box_names = st.fs_owned_box_names
    gen._emit_frames = st.fs_emit_frames
    gen._dyn_word_locals = st.fs_dyn_word_locals
    gen._capture_word_reads = st.fs_capture_word_reads
    gen._dict_get_boxed_temps = st.fs_dict_get_boxed_temps
    gen._dict_slot_reads = st.fs_dict_slot_reads
    gen._untyped_keep_none = st.fs_untyped_keep_none
    gen._dict_read_src = st.fs_dict_read_src
    gen._set_elem_kinds = st.fs_set_elem_kinds
    gen._rtobj_kinds = st.fs_rtobj_kinds
    gen._struct_formats = st.fs_struct_formats
    gen._generator_var_api = st.fs_generator_var_api
    gen._async_var_api = st.fs_async_var_api
    gen._taskgroup_var_api = st.fs_taskgroup_var_api
    gen._nested_mixed_names = st.fs_nested_mixed_names
    gen.loop_stack = st.fsloop_stack
    gen.exc_depth = st.fsexc_depth
    gen._try_loop_protect = st.fs_try_loop_protect
    gen._try_finally_bodies = st.fs_try_finally_bodies
    gen._func_used_setjmp = st.fs_func_used_setjmp
    gen.func_ret_type = st.fsfunc_ret_type
    gen.current_func_ret_ann = st.fsfunc_ret_ann
    gen._last_was_terminal = st.fs_last_was_terminal
    gen._function_ended = st.fs_function_ended
    gen._elem_types = st.fs_elem_types
    gen._nested_elem_types = st.fs_nested_elem_types
    gen._dict_items_val_elems = st.fs_dict_items_val_elems
    gen._dict_items_int_keys = st.fs_dict_items_int_keys
    gen._dict_items_mixed_keys = st.fs_dict_items_mixed_keys
    gen._dict_item_int_key_vars = st.fs_dict_item_int_key_vars
    gen._int_key_loop_vars = st.fs_int_key_loop_vars
    gen._tuple_slot_types = st.fs_tuple_slot_types
    gen._elem_tuple_slots = st.fs_elem_tuple_slots
    gen._tuple_bool_slots = st.fs_tuple_bool_slots
    gen._dict_item_pair_vars = st.fs_dict_item_pair_vars
    gen._list_iter_cursor = st.fs_list_iter_cursor
    gen._span_mut_params = st.fs_span_mut_params
    gen._actual_types = st.fs_actual_types
    gen._narrowed_exprs = st.fs_narrowed_exprs
    gen._param_struct_types = st.fs_param_struct_types
    gen._bound_method_ret_types = st.fs_bound_method_ret_types
    gen._bound_method_tagged = st.fs_bound_method_tagged
    gen._callable_tagged = st.fs_callable_tagged
    gen._tuple_slot_tagged = st.fs_tuple_slot_tagged
    gen._container_callable_tagged = st.fs_container_callable_tagged
    gen._tuple_none_targets = st.fs_tuple_none_targets
    gen._keep_none_unbox_vals = st.fs_keep_none_unbox_vals
    gen._callable_ret_types = st.fs_callable_ret_types
    gen._container_callable_ret = st.fs_container_callable_ret
    gen._dict_key_callable_ret = st.fs_dict_key_callable_ret
    gen._builtin_method_values = st.fs_builtin_method_values
    gen._bm_tainted_locals = st.fs_bm_tainted_locals
    gen._mixed_container_locals = st.fs_mixed_container_locals
    gen._mixed_scalar_locals = st.fs_mixed_scalar_locals
    gen._mixed_value_locals = st.fs_mixed_value_locals
    gen._pybox_double_vars = st.fs_pybox_double_vars
    gen._pybox_vars = st.fs_pybox_vars
    gen._tagged_opt_read = st.fs_tagged_opt_read
    gen._none_bound_names = st.fs_none_bound_names
    gen._none_only_names = st.fs_none_only_names
    gen._pure_none_names = st.fs_pure_none_names
    gen._refs_only_names = st.fs_refs_only_names
    gen._flow_none_state = dict(st.fs_flow_none_state or {})
    gen._dict_val_types = st.fs_dict_val_types
    gen._dict_key_types = st.fs_dict_key_types
    gen._dict_nested_val_types = st.fs_dict_nested_val_types
    gen._struct_layout = st.fs_struct_layout
    gen._layout_hint = st.fs_layout_hint
    gen.current_func_name = st.fscurrent_func_name
    gen._current_func_node = st.fs_current_func_node
    gen._loop_depth = st.fs_loop_depth
    gen._captures = st.fs_captures
    gen._local_bindings_cache = st.fs_local_bindings_cache
    gen._env_param = st.fs_env_param
    gen._closure_envs = st.fs_closure_envs
    gen._inner_func_name = st.fs_inner_func_name
    gen._c_names = st.fs_c_names
    gen._except_as_names = st.fs_except_as_names
    gen._except_as_name_tags = st.fs_except_as_name_tags
    gen._exc_obj_names = st.fs_exc_obj_names
    gen._func_declared_globals = st.fs_func_declared_globals
    gen._func_declared_nonlocals = st.fs_func_declared_nonlocals
    gen._func_global_reads = st.fs_func_global_reads
    gen._float_boxed_call_vals = st.fs_float_boxed_call_vals
    gen._in_toplevel_gen = st.fs_in_toplevel_gen
    gen._toplevel_bound_globals = st.fs_toplevel_bound_globals
    gen._cstr_key_src = st.fs_cstr_key_src
    gen._cstr_key_src.clear()
    for _k in st.fs_cstr_key_src_items:
        gen._cstr_key_src[_k] = st.fs_cstr_key_src_items[_k]
    gen._kw_key_src = st.fs_kw_key_src
    gen._kw_key_src.clear()
    for _k in st.fs_kw_key_src_items:
        gen._kw_key_src[_k] = st.fs_kw_key_src_items[_k]
    gen._fresh_vals.clear()
    for _k in st.fs_fresh_vals_items:
        gen._fresh_vals.add(_k)
    gen._func_value_names.clear()
    for _k in st.fs_func_value_names_items:
        gen._func_value_names[_k] = st.fs_func_value_names_items[_k]
    gen._fresh_str_tmps.clear()
    for _k in st.fs_fresh_str_tmps_items:
        gen._fresh_str_tmps.add(_k)
    gen._struct_field_owners = st.fs_struct_field_owners
    gen._struct_field_owners.clear()
    for _k in st.fs_struct_field_owners_items:
        gen._struct_field_owners[_k] = st.fs_struct_field_owners_items[_k]
    gen._struct_slot_kinds = st.fs_struct_slot_kinds
    gen._struct_slot_kinds.clear()
    for _k in st.fs_struct_slot_kinds_items:
        gen._struct_slot_kinds[_k] = st.fs_struct_slot_kinds_items[_k]


def _record_sys_path_inserts(gen, source: str, base_dir: str = None) -> None:
    """Statically scan `source` for literal sys.path.insert(N, "...") calls
    and remember each target directory in self._extra_search_paths (highest
    priority in _compile_imported_module). A relative literal is resolved
    against `base_dir` (the file the source came from) — matching how the
    interpreter's actual sys.path.insert call at run time would resolve a
    relative path against the process CWD at that point, approximated here
    at compile time by the importing file's own directory.

    Deliberately `.findall()`, not `for m in PATTERN.finditer(source):
    m.group(1)` — that shape (a `.finditer()` loop over a *named*
    compile-time pattern, called from inside a class method with `self`
    in scope) hits an unrelated, still-unfixed self-hosting codegen gap
    in _gen_for_regex_iter/_gen_for_iter: gcc rejected the self-hosted
    gimple_codegen.py's own compiled output with a parse error even for
    a trivial empty loop body and even substituting an already-proven
    pattern (_TOKEN_RE) — so the break isn't specific to this pattern or
    this body, only to that (method-scope regex-finditer-loop) combination.
    `.findall()` returns a plain list of the captured strings directly
    and goes through ordinary list iteration instead, sidestepping the
    gap entirely; `.group(n)` with an argument isn't self-host-supported
    either way (see _gen_for_regex_iter's docstring), so `.findall()`
    loses nothing here — this pattern only has the one capture group."""
    # `sys.path.insert(...)` is a module-init statement — always in the first
    # few KB of a file, never buried deep. Bound the regex scan to a head
    # slice: a cheap `path.insert` substring gate skips it entirely for the
    # (vast) majority of modules, and the slice keeps the recursive (CPS)
    # regex matcher — `re_match_cont`/`re_match_node`, which recurses per
    # input position / per quantifier repetition — from being run over
    # 100-250KB of a big compiler module (gimple_codegen.py etc.) on the
    # self-hosted compiled path, where that recursion depth blows the 8MB
    # main-thread stack (EXC_BAD_ACCESS on the guard page). Any real
    # `sys.path.insert` past 8KB is already outside every observed shape.
    _head = source if len(source) <= 8192 else source[:8192]
    if 'path.insert' not in _head:
        return
    source = _head
    for p in gimple_codegen._SYS_PATH_INSERT_RE.findall(source):
        if base_dir and not os.path.isabs(p):
            p = os.path.join(base_dir, p)
        if p not in gen._extra_search_paths:
            gen._extra_search_paths.append(p)
    # The os.path.dirname(__file__) shape: `__file__` at compile time IS
    # `base_dir`'s file, so os.path.dirname(__file__) == base_dir itself;
    # a trailing relative literal (e.g. "..") joins onto that. No literal
    # at all (bare `os.path.dirname(__file__)`) means base_dir unchanged.
    if base_dir:
        for rel in gimple_codegen._SYS_PATH_INSERT_DIRNAME_RE.findall(source):
            p = os.path.normpath(os.path.join(base_dir, rel)) if rel else base_dir
            if p not in gen._extra_search_paths:
                gen._extra_search_paths.append(p)


def _compile_link_inline_cpp_unit(gen, cpp_code: str):
    """Compile a transitively-imported module's own self-contained
    `generated_cpp` (a plain, non-generic top-level generator/async
    function's C++20 coroutine translation unit -- see
    `_compile_imported_module`'s call site, link mode's `_link_inline_
    modules` fallback) to a CAS-cached object with g++, and return its
    path (or None on any failure -- link-mode's own convention: never
    let a companion-object build failure abort the whole compile, the
    caller already checks for None).

    Mirrors driver.py's `_build_client_cpp_object` (the root module's
    OWN companion .cpp) and monomorphize.instantiate's identical per-
    instantiation cpp build (an elaborated generic's own coroutine
    unit) -- same "compile this self-contained generated_cpp text to
    an object" operation, a third call site for it rather than a
    fourth independent reimplementation (CLAUDE.md: consolidate, don't
    duplicate) -- kept as its own small method (not literally imported
    from driver.py) only because driver.py imports FROM gimple_codegen.
    py already (compile_linked), so the reverse import would be
    circular; the CAS key scheme, flags, and g++ invocation are
    deliberately identical to driver.py's version so the two draw from
    (and populate) the exact same CAS entries for byte-identical cpp
    text."""
    if 'fire_async_runtime.h' in cpp_code:
        gen._needs_async_runtime_box[0] = True
    try:
        import cas
        import subprocess
    except Exception as e:
        gimple_ctypes._debug_note('cannot compile link-mode inline-module cpp unit '
                    '(import failure)', e)
        return None
    try:
        gxx = find_gxx()
        # The tree's one answer to "where is runtime/" (build_config), not a path
        # derived from this file's own location: this code moved under
        # mojo/backend_gimple/, which made the old `dirname(__file__)/runtime`
        # a directory that does not exist, and every sibling module's C++
        # generator unit then failed to compile SILENTLY (-> an undefined
        # `_mojogen_*` symbol at link).
        runtime_dir = _bc_runtime_dir()
        cpp_flags = ('-std=c++20', '-fPIC', f'-I{runtime_dir}')
        key = cas.module_key(cpp_code, [], gxx, cpp_flags)

        def _build_fn():
            with cas.StagingDir('mojo_linkmod_cpp_') as wd:
                cf = os.path.join(wd, 'link_inline_module.cpp')
                of = os.path.join(wd, 'link_inline_module.o')
                with open(cf, 'w') as f:
                    f.write(cpp_code)
                # Not `check=True`: that raises a CalledProcessError whose str() is
                # only the argv and "returned non-zero exit status 1", and the
                # compiler's own message (the ONLY thing that says what is wrong
                # with the generated C++) lives in its captured stderr. That is how
                # a real mistyped imported-module parameter surfaced eight lines
                # later at link as "Undefined symbols ... _mojogen_*" instead of
                # naming itself. Carry the stderr into the note. The `.cpp` is
                # scratch like every staging dir: removed on the way out, failure
                # included; MOJO_KEEP_SCRATCH=1 keeps it at `cf` for a by-hand
                # retry.
                r = subprocess.run([gxx, *cpp_flags, '-c', '-o', of, cf],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    _msg = (r.stderr or r.stdout or '').strip()
                    raise RuntimeError(
                        f'{gxx} failed on {cf} (exit {r.returncode}):\n{_msg}')
                with open(of, 'rb') as f:
                    return f.read()

        obj, _hit = cas.get_or_build(key, '.o', _build_fn)
        return obj
    except Exception as e:
        msg = f'[gimple_codegen] failed to compile link-mode inline-module cpp unit: {e}'
        print(msg, flush=True)
        gimple_ctypes._debug_note('failed to compile link-mode inline-module cpp unit', e)
        return None


def _emit_stdlib_import_externs(gen, stmts: list) -> None:
    """Scan from-import stmts and emit extern declarations for concrete
    functions found via load_module (text-only extraction — no dylib builds,
    no recursion). Populates _link_import_decl_list and registers types so
    call sites lower correctly. Safe to call for any module; no-ops if a
    symbol is already registered."""
    seen = set(gen.func_return_types.keys()) | set(gen.imported_symbols.keys())

    # Determine the package prefix for resolving relative imports (e.g.
    # `._swisstable` → `std.collections._swisstable` when compiling
    # `std/collections/dict.mojo`).
    _pkg_prefix = ''
    if gen._current_filename:
        from module_loader import STDLIB_PATH
        # Avoid runtime 'import os' — the compiled binary can't resolve
        # Python's os module.  Use string ops instead of os.path.relpath.
        _fn = gen._current_filename
        _sp = STDLIB_PATH
        # Normalize trailing separators
        if _fn.endswith('/') or _fn.endswith('\\'):
            _fn = _fn[:-1]
        if _sp.endswith('/') or _sp.endswith('\\'):
            _sp = _sp[:-1]
        if _fn.startswith(_sp + '/') or _fn.startswith(_sp + '\\'):
            rel = _fn[len(_sp)+1:]
            parts = rel.replace('\\', '/').split('/')
            if len(parts) > 1:
                _pkg_prefix = '.'.join(parts[:-1]) + '.'

    # Names that conflict with GCC built-ins or C stdlib declarations — skip
    # emitting externs for these even if load_module finds them.
    _C_BUILTINS = frozenset({
        'abort', 'atof', 'atoi', 'atol', 'atoll', 'exit', '_exit',
        'fclose', 'fopen', 'fread', 'fwrite', 'fseek', 'ftell', 'fflush',
        'fma', 'fmaf', 'pow', 'powf', 'sqrt', 'sqrtf',
        'sin', 'sinf', 'cos', 'cosf', 'tan', 'tanf',
        'exp', 'expf', 'log', 'logf', 'log2', 'log2f', 'log10', 'log10f',
        'ceil', 'ceilf', 'floor', 'floorf', 'round', 'roundf',
        'abs', 'fabs', 'fabsf', 'fmod', 'fmodf',
        'trunc', 'nan',
        'malloc', 'free', 'realloc', 'calloc',
        'pclose', 'popen', 'dlclose', 'dlopen', 'dlsym', 'dlerror',
        'printf', 'fprintf', 'sprintf', 'snprintf', 'scanf', 'sscanf',
        'strlen', 'strcpy', 'strncpy', 'strcmp', 'strncmp',
        'strcat', 'strncat', 'strstr', 'strchr', 'strrchr',
        'memcpy', 'memmove', 'memset', 'memcmp',
        'stat', 'lstat', 'fstat', 'open', 'close', 'read', 'write',
        'max', 'min', 'chr', 'ord',
        'fdopen', 'fileno', 'tmpfile', 'tmpnam',
        'getenv', 'setenv', 'unsetenv', 'putenv',
        'isatty', 'getuid', 'getpid', 'getppid',
        # Linux-specific libc wrappers that collide with GCC declarations
        'get_errno', 'set_errno', '_getpw_linux', '_lstat_linux_x86_64',
        '_stat_linux_x86_64', '_fstat_linux_x86_64',
        # POSIX typedefs that come from system headers
        'in_addr_t', 'in_port_t', 'suseconds_t', 'socklen_t',
        'sa_family_t', 'size_t', 'ssize_t', 'off_t', 'pid_t', 'uid_t', 'gid_t',
        'time_t', 'clock_t', 'useconds_t', 'nfds_t',
        'intptr_t', 'uintptr_t', 'intmax_t', 'uintmax_t', 'ptrdiff_t',
        'wchar_t', 'wint_t', 'sig_atomic_t',
    })

    def _resolve_relative(mod, pkg_prefix):
        """Resolve relative import: count leading dots, go up that many levels."""
        if not mod.startswith('.'):
            return mod
        dots = len(mod) - len(mod.lstrip('.'))
        rest = mod.lstrip('.')
        parts = pkg_prefix.rstrip('.').split('.')
        # dots=1 → current package (no level up), dots=2 → parent, etc.
        up = dots - 1
        if up > 0:
            parts = parts[:-up] if up < len(parts) else []
        base = '.'.join(parts)
        return (base + '.' + rest) if (base and rest) else (base or rest)

    for stmt in stmts:
        if not isinstance(stmt, gimple_ctypes.FromImportStmt):
            continue
        mod = stmt.module
        # Resolve relative imports: '._foo' → 'std.pkg._foo', '.._foo' → 'std.parent._foo'
        if mod.startswith('.'):
            mod = _resolve_relative(mod, _pkg_prefix)
        # A bare `from <name> import ...` naming one of the compiler's own
        # `.py` sibling modules (build_config, gimple_codegen, ...) — not a
        # stdlib/test module. `load_module` raises "Only stdlib and test
        # imports supported" for those, and the compiled backend's
        # try/except around this call does NOT reliably catch a raised
        # ValueError, so `./mojoc --dump fire.py` died on
        # `from build_config import ...`. Pre-filter: those siblings carry
        # no stdlib externs anyway.
        # Guard BEFORE calling, not just try/except around the call: this
        # codegen's compiled `try`/`except` does not reliably catch a
        # raised exception, so a real (non-mojo-stdlib) Python import —
        # `from dataclasses import dataclass`, real stdlib source
        # myinterpreter.py itself uses — reached module_loader's `raise`
        # UNCAUGHT and crashed the whole `MOJO_NO_SHIM=1 --dump` compile.
        # See ModuleLoader.can_resolve_module_path's docstring.
        import module_loader as _mlmod0
        if not _mlmod0.can_resolve_module_path(mod):
            continue
        
        try:
            exports = gimple_ctypes.load_module(mod)
        except Exception as e:
            gimple_ctypes._debug_note(f'load_module({mod!r}) failed; skipping import', e)
            continue
        if not exports:
            continue
        for _fip9 in (getattr(stmt, 'name_alias_strs', None) or []):
            name = gimple_ctypes._fi_name(_fip9)
            alias = gimple_ctypes._fi_alias(_fip9)
            sym = alias if alias else name
            # Record this function's home module (SB-1 fix, _func_qualifier)
            # UNCONDITIONALLY — deliberately BEFORE the `sym in seen`
            # early-exit below. `seen` (and func_return_types, which
            # seeds it) is SHARED across every nested temp_gen a
            # do_imports=True build spins up (_compile_imported_module:
            # `temp_gen.func_return_types = self.func_return_types`), so
            # by the time a SECOND module's own FromImportStmt scan for
            # the SAME bare name runs, `sym in seen` is already true
            # (some earlier module already registered it) and an early
            # `continue` here would skip this registration entirely —
            # exactly the bug that made _own_imported_func_home stay
            # empty for beta_wrapper.mojo's own compile in the repro
            # below, silently leaving its call site to fall through to
            # the shared, first-registered-wins _imported_func_home
            # fallback (alpha_module's qualifier) instead of its own
            # correct one. This registration is independent of `exports`/
            # `info`/`sig` (needs only `mod` + `sym`) and setdefault-safe,
            # so computing it before the early-exit is always correct.
            # Resolved via module_loader's OWN resolve_module_path (the
            # exact resolution `load_module(mod)` below just used to find
            # this module's exports) rather than self._parsed_import/
            # imports' process-global Resolver singleton: that
            # singleton's search path is mutated by whichever test/build
            # last called imports.reset_resolver(path=...) and is NOT
            # necessarily scoped to this compile, so resolving through it
            # here was observed to silently return no path (test order-
            # dependent — a prior test's reset_resolver(path=[some other
            # tempdir]) left the global resolver unable to find a
            # runtime/-relative sibling module like 'corolike'),
            # producing an unqualified qualifier that disagreed with the
            # defining module's own (correctly qualified) compile and
            # broke the link. module_loader's resolve_module_path has no
            # such global mutable state — it's a pure function of
            # STDLIB_PATH/TEST_PATH.
            import module_loader as _mlmod
            # The DEFINER's qualifier first, not the importing statement's
            # own module: `from std.memory import unsafe_memset_zero`
            # names the package `__init__.mojo`, which only re-exports the
            # function (`from .memory import unsafe_memset_zero`), so the
            # file the module string resolves to is not the file the
            # definition was compiled under — deriving the qualifier from
            # it emitted `std_memory___init___unsafe_memset_zero` (extern,
            # `#ifndef` guard and call) against a definition emitted as
            # `std_memory_memory_unsafe_memset_zero`. The shared walker
            # (`_find_symbol_home_module`, also used by the function-body
            # and struct paths) follows the re-export hops without any
            # package special-case; `''` means the named module is the
            # definer (a direct import, unchanged) or nothing reachable
            # defines the name (today's behaviour, no invented home).
            _qual = gen._reexported_defining_qualifier(mod, name, 'fn')
            if not _qual:
                _imp_path = _mlmod.resolve_module_path(mod)
                if _imp_path and os.path.exists(_imp_path):
                    _qual = _mlmod.module_name_for_path(_imp_path)
            if _qual:
                # _own_imported_func_home (per-instance, see its own
                # comment): THIS module's own FromImportStmt is
                # authoritative for this bare name within this
                # module's own body — must win over any OTHER
                # module's claim on the same bare name in the shared
                # _imported_func_home fallback.
                gen._note_own_func_home(sym, _qual)
            if sym in seen or sym in _C_BUILTINS or (
                    sym in gen._LIBC_DECLARED
                    and sym not in gen._NEEDS_SELF_EXTERN):
                continue
            
            info = exports.get(name)
            if not info:
                continue
            sig = info.get('signature')
            if not sig:
                continue
            ret = info.get('c_return_type', 'int64_t')
            c_params = info.get('c_parameters') or []
            # A callable-valued parameter is `std::function<...>` in the
            # exported signature (the cpp coroutine unit's own typing), but a
            # C translation unit / extern prototype can only spell that slot as
            # the runtime's boxed word (`int64_t`). Map at the C-emission
            # boundary so the client decl, stored param types and signature all
            # agree.
            ret = gimple_ctypes.c_client_callable_ctype(ret)
            _c_params_sanitized = []
            ptypes = []
            for cp in c_params:
                _parts = cp.rsplit(None, 1) if isinstance(cp, str) else [str(cp)]
                if len(_parts) > 1:
                    _pt, _pn = _parts[0], _parts[1]
                    _pt = gimple_ctypes.c_client_callable_ctype(_pt)
                    ptypes.append(_pt)
                    _c_params_sanitized.append(f"{_pt} {_pn}")
                else:
                    _pt = gimple_ctypes.c_client_callable_ctype(_parts[0])
                    ptypes.append(_pt)
                    _c_params_sanitized.append(_pt)
            c_params = _c_params_sanitized
            # A name in _NEEDS_SELF_EXTERN has ONE true C prototype, pinned in
            # _LIBC_SIGS. The export-derived signature (module_loader maps the
            # exporting Mojo wrapper's Int64-level types to int64_t text) can
            # disagree with that pin — e.g. std.sys._libc's `def dup(oldfd:
            # c_int)` exports `int64_t dup (int64_t oldfd)`, while every bare-
            # call site records the pinned `extern int dup (int);` into
            # _external_protos via _ensure_libc_self_extern — leaving TWO
            # conflicting declarations of the same libc symbol in one TU (hard
            # gcc "conflicting types for 'dup'/'pipe'" in the stdlib dylib's
            # std_io_io/std_os_process units). Pin the recorded + emitted
            # signature to the same libc truth so every declaration path for
            # these names agrees — but ONLY when this import binds the plain
            # libc symbol. When the name will be overload-mangled (a real
            # Mojo wrapper definition in the named home module, e.g. this
            # very `dup`), the definition's own prototype is the mangled
            # symbol at the EXPORT types (`int64_t
            # std_sys__libc_mojo_dup_9f63a2 (int64_t)`): pinning the libc
            # types here recorded `func_param_types[sym] = ['int']`, which
            # the suffix hash then read as `_0197ef` against the
            # definition's `_9f63a2`, and declared the mangled name `int
            # ...(int)` against its `int64_t ...(int64_t)` definition.
            # `_func_mangleable` is asked now (any pre-existing entry/tier
            # answers) and again on the export evidence alone (a signature
            # from a real named module) because this block's own
            # `imported_symbols` registration below is what the signature
            # tier reads at the mangle gate (line ~2007) — both must agree
            # before the pin may overwrite the recorded types.
            _pin_applies = False
            if sym in gen._NEEDS_SELF_EXTERN:
                _pin = gen._LIBC_SIGS.get(sym)
                if _pin:
                    _will_mangle = gen._func_mangleable(sym) or (
                        bool(sig) and bool(mod) and mod != 'unknown'
                        and sym not in gen._NO_OVERLOAD_MANGLE
                        and sym not in gen._extra_no_mangle
                        and sym not in gen.struct_field_types)
                    _pin_applies = not _will_mangle
                    if _pin_applies:
                        ret = _pin[0]
                        ptypes = list(_pin[1])
                        sig = f"{ret} {name} ({', '.join(ptypes)})"
            if isinstance(ret, str) and ret.startswith('MojoTuple_'):
                # Part 4 (measured 2026-10-21 integration, `split`'s
                # `-> Tuple[String, String]`): the export text scan resolves a
                # `Tuple[...]` RETURN annotation to the synthesized by-value
                # struct, but the defining unit made the body-sensitive
                # decision (a body that builds the tuple as a RUNTIME
                # list-backed literal returns `MojoList *`) and published
                # that answer for its own definition — it must win, or this
                # `_MOJO_STUB_` extern disagrees with the definition's own
                # prototype. A defining unit that never compiled in this
                # closure publishes nothing; `MojoList *` is the only shape a
                # runtime tuple literal has, so it is the honest fallback.
                _home_ret = gen._func_return_type_for_call(name, None)
                if not (_home_ret and _home_ret.startswith('MojoTuple_')):
                    ret = _home_ret if _home_ret else 'MojoList *'
                    _tail = sig.split(None, 1)
                    if len(_tail) == 2:
                        sig = ret + ' ' + _tail[1]
            if not _pin_applies:
                # Only the C++-only callable spelling is rewritten. Rebuilding the whole signature from `c_params`
                # (as an earlier version did) dropped every parameter of an export that carries only a `signature`
                # text and no `c_parameters`: `std_bit_mask_splat(int64_t)` became `(void)`, and 208 stdlib files
                # failed with "too many arguments ... expected 0, have 1".
                sig = gimple_ctypes.c_client_sanitize_signature_text(sig)
            gen.func_return_types[sym] = ret
            gen.func_param_types[sym] = ptypes
            gen.imported_symbols[sym] = {
                'module': mod, 'original_name': name,
                'c_return_type': ret, 'signature': sig,
            }
            # When imported with an alias, replace the original name in the sig
            # so the extern matches the alias name used at call sites.
            if alias and name != alias:
                sig = gimple_ctypes._replace_first_ident(sig, name, alias)
            # Overload-mangle the imported function's name in the extern so it
            # matches the (mangled) call sites and the defining module's symbol.
            # Only for genuinely mangled functions — reserved renames (pipe →
            # mojo_pipe) are handled by other decl paths and must not change here.
            if gen._func_mangleable(sym):
                # The definer's list when its home signature names a struct private
                # to the defining module. Recorded here, once, so every later name
                # for this import (call sites, which are generated before the
                # import block is written) hashes the same list as the definition.
                import mojo.backend_gimple.emit_funcs as _efn_pv
                _home_pv = _efn_pv._imported_private_struct_pts(gen, sym)
                if _home_pv:
                    _hp_by = getattr(gen, '_home_private_pts_by_name', None)
                    if _hp_by is None:
                        _hp_by = {}
                        gen._home_private_pts_by_name = _hp_by
                    _hp_by[sym] = list(_home_pv)
                _csym = gen._func_csym(sym)
                if _csym != sym:
                    sig = gimple_ctypes._replace_first_ident(sig, sym, _csym)
                # THE DECLARED SPELLING IS THE ABI THE CALL MUST MATCH.
                # `gen._func_csym` above mirrors the DEFINER's effective list
                # into `func_param_types[_csym]`, and `_emit_call` coerces every
                # argument against that list; the extern this block writes is
                # spelled from the export table's `signature` text, which can
                # carry the C-CLIENT erased spelling instead
                # (`int64_t state` where the definer says
                # `struct _GraphemeBreakState * state`). Declaration and call
                # then describe different ABIs and gcc refuses the call:
                # measured, `std/collections/string/iterators.mojo:599/607`
                # "passing argument 1 of '..._reset_grapheme_state_to_other_
                # de8baa' makes integer from pointer without a cast". Record the
                # DECLARED list under its own name so `_emit_call` can coerce
                # against what the translation unit really declares, and leave
                # `func_param_types` (the definer's view, which the overload
                # suffix mirrors) untouched.
                _decl_pts = _sig_param_type_texts(sig)
                if _decl_pts:
                    _dpt = getattr(gen, '_decl_param_types', None)
                    if _dpt is None:
                        _dpt = {}
                        gen._decl_param_types = _dpt
                    _dpt[_as_str(sym)] = list(_decl_pts)
                    _dpt[_as_str(_csym)] = list(_decl_pts)
            # Guard the extern with #ifndef so the pre-defined stubs (which use
            # the same guard macro _MOJO_STUB_<NAME>) don't produce a second
            # conflicting declaration. If the extern is emitted here, the stub
            # will see the macro already defined and skip itself.
            #
            # ONLY for genuine `std`/`std.*` modules, NOT a bare test-path
            # sibling (`from test_helper import ...`). The block is REDUNDANT
            # for such a sibling: `_register_sym`'s own `/* from <mod> */`
            # extern (emitted for every resolved FromImportStmt) already
            # declares the same symbol. The
            # `_own_imported_func_home`/`func_return_types` bookkeeping above
            # still runs for every module.
            if mod == 'std' or mod.startswith('std.'):
                guard = gimple_ctypes._stub_guard_name(sym)
                decl = f'#ifndef {guard}\n#define {guard}\nextern {sig};\n#endif'
                gen._link_import_decl_list.append(decl)
            seen.add(sym)


def global_generator_key(module_safe: str, name: str) -> tuple:
    """Key of a module-scope global in the generator-api tables
    (`_global_generator_api`, `_global_generator_api_poisoned`).

    The tables are SHARED by reference across every module of one whole-
    program compile (emit_resolve.py), so a bare name would let module B's
    unrelated `foo` inherit module A's generator api, or let B's write poison
    A's `foo`. The key is therefore the DEFINING module's C-mangled name plus
    the bare name — the same mangling the globals struct (`_<mod>_globals`)
    and the accessor symbol (`<mod>__mojo_global_get__<name>`) already use, so
    a store, a same-module read and an imported read all compute one key.
    `module_safe` is `_c_field_name(_current_module_ctx or "root")` for the
    defining module, or the importer's `gen._imported_global_home[name]`.
    """
    return f"{module_safe}.{name}"


def seed_global_generator_apis(gen, stmts: list, mod_index) -> None:
    """Record, before ANY function body is emitted, which module globals are
    bound to one compiled generator for the whole module.

    `_note_global_generator_store` learns a global's generator api from the
    TOPLEVEL store, and the toplevel body is emitted last (after every
    function, because `_toplevel` is the one that runs them). So a function
    that reads the global (`def main(): print(next(it))`) was lowered against
    an empty `_global_generator_api`, found no api, and refused. The read
    arm of `_lower_IdentExpr` can only carry what is already recorded.

    The fix is to record the store's api up front, from the one place it is
    statically certain: a DIRECT top-level `name = <generator>(...)` statement
    whose name has exactly one binder in the whole module. `mod_index` is
    `literal_bindings.binding_index(stmts)`, the binder census that already
    counts every binding (nested functions included, `global` declarations
    and wildcard imports too) of every name, so "exactly one binder, and it
    is this statement" is the same test the literal-argument lookup uses. A
    name with any other binder is not seeded, and keeps the honest refusal.

    The generator itself must be a compiled generator defined in THIS module
    (`gen._generator_api`) and not rebound (exactly one binder), so the api
    recorded is the one the call lowering would attach to the value.
    Nothing is recorded for a store nested in a block or a conditional: that
    shape keeps the existing (toplevel-ordered) path and its refusal.
    """
    key_mod = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
    for st in stmts or []:
        if not (isinstance(st, AssignStmt) and isinstance(st.target, IdentExpr)
                and isinstance(st.value, CallExpr)
                and isinstance(st.value.func, IdentExpr)):
            continue
        api = gen._generator_api.get(st.value.func.name)
        if api is None:
            continue
        # The generator's own `def` may be rewritten away by the stack-switch
        # lowering (its body becomes `__mgco_<name>_body`), so zero FunctionDef
        # binders is normal. What must NOT be there is any other binder kind:
        # a rebinding of the function name to something else.
        if not all(isinstance(_fs, FunctionDef)
                   for _fs in mod_index.get(st.value.func.name, [])):
            continue
        name = st.target.name
        sites = list(mod_index.get(name, [])) + list(mod_index.get('*', []))
        if len(sites) != 1 or sites[0] is not st:
            continue
        gen._global_generator_api[global_generator_key(key_mod, name)] = api


def _emit_imported_global_accessors(gen, stmts: list) -> None:
    """Bare `from X import <module_scope_var>` and the alias-qualified
    `X.<module_scope_var>` read — BUG-2026-009. See
    `_imported_global_accessors`'s own docstring and module_loader.py's
    'kind': 'global_var' export entries (module_loader._VAR_GLOBAL_RE)
    for the full picture; this is the consuming half.

    Resolution mirrors gen_module's own "Process imports" sibling
    handling (module_loader.load_module for stdlib/test modules,
    falling back to `_local_sibling_module_exports` for a local project
    sibling file — the exact shape `fire dylib`'s per-module-
    independent compile needs, since a local sibling like box.3d/
    game's `engine_world.mojo` is never in module_loader's tracked
    stdlib/test set). Safe to call unconditionally (like
    `_emit_stdlib_import_externs`, right next to which this runs): a
    module with no `global_var`-kind import is an untouched no-op.

    Every `from X import` in the module is consumed, a function-scoped one
    included (`_walk_func_stmts(into_defs=True)`): a function that binds a
    sibling's global itself, with no module-scope twin, reads it through the
    same accessor, and an unregistered name falls to the no-signature
    `extern int64_t NAME (...)` weak stub instead (cas.py's
    `from module_loader import STDLIB_PATH` in `_stdlib_fingerprint`).

    Every `import X [as alias]` is consumed the same way, but the
    registrations it makes live in `gen._imported_alias_accessors`, keyed
    by the alias LOCAL name — the `from` path's map is keyed by the bare
    name the import binds, which an `import` statement never binds, so
    registering the member name there would route a bare read of it to
    an accessor that is not this module's to read. The qualified read
    `alias.<member>` is the one reader of the new map.
    """
    _from_imports: list = []
    _import_stmts: list = []
    # The names this module binds at module scope itself: a `from X import N`
    # of one of them is shadowed, not an accessor read (see the skip below).
    # The alias path deliberately does NOT skip them: a qualified read
    # (`alias.N`) is never shadowed by this module's own binding, and the
    # bare read is untouched either way (the alias map is not consulted by
    # it).
    _own_bound = msh._gmi_module_bound_names(stmts)

    def _collect(s):
        if isinstance(s, gimple_ctypes.FromImportStmt):
            _from_imports.append(s)
        elif isinstance(s, gimple_ctypes.ImportStmt):
            _import_stmts.append(s)

    _walk_func_stmts(stmts, _collect, into_defs=True)

    # abspath of a dotted project module -> the qualifier its definer emits
    # (`_resolve_module` fills it; `_register_global` reads it for a home path).
    _spelled_quals: dict[str, str] = {}

    def _resolve_module(mod):
        # `_as_str`: a bare `.module` FIELD read used unguarded below in
        # string concatenation (`mod + '.py'`) and as a resolver
        # argument — the established self-hosted trap (working `==` but
        # corrupted downstream string ops) for AST struct-field reads.
        mod = _as_str(mod)
        # A bare `from <name> import ...` naming a compiler `.py` sibling
        # (build_config, ...): `load_module` raises "Only stdlib and test
        # imports supported" and the compiled backend's `except Exception`
        # around it does not reliably catch a raised ValueError. Route
        # straight to the local-sibling path (which the fallback below
        # would reach anyway).
        _is_py_sibling = ('.' not in mod and not mod.startswith('std')
                          and os.path.isfile(os.path.join(
                              gimple_codegen._SELFHOST_DIR, mod + '.py')))
        import module_loader as _mlmod
        # A genuine non-mojo-stdlib Python import (e.g. `dataclasses`,
        # real stdlib source myinterpreter.py itself uses) is neither a
        # `.py` sibling nor mojo-stdlib-resolvable — GUARD before calling
        # `load_module`/`resolve_module_path` rather than relying on the
        # try/except below, which (see the comment above) does not
        # reliably catch a raised exception on the compiled backend.
        _from_sibling = False
        if _is_py_sibling or not _mlmod.can_resolve_module_path(mod):
            exports, qual = gen._local_sibling_module_exports(mod)
            _from_sibling = True
        else:
            try:
                exports = gimple_ctypes.load_module(mod)
                qual = None
                _imp_path = _mlmod.resolve_module_path(mod)
                if _imp_path and os.path.exists(_imp_path):
                    qual = _mlmod.module_name_for_path(_imp_path)
            except Exception:
                exports, qual = gen._local_sibling_module_exports(mod)
                _from_sibling = True
        # A dotted PROJECT module (`from mojo.middle.types import N`) is
        # compiled under its own spelling, so its definer emits the accessor
        # as `<spelling>__mojo_global_get_N` (`module_gen`: `safe_name`), not
        # under the file's basename that `module_name_for_path` answers
        # (`types`; two project files may share one). The same remap a free
        # function's qualifier takes (`funcs_shared.sanitize_module_qualifier`) makes the
        # extern name the definer's, so the read links.
        if exports and qual and _from_sibling and '.' in mod and not mod.startswith('.'):
            _qkey = msh.module_qualifier(mod)
            qual = msh.module_qualifier(gen._inline_module_qualifiers.get(_qkey, _qkey))
            _qpath = gen._parsed_import(mod)[0]
            if _qpath:
                _spelled_quals[os.path.abspath(_qpath)] = qual
        if (not exports or not qual):
            # Self-host bootstrap: `from gimple_codegen import _C_RESERVED_
            # FUNCS` names a sibling `.py` compiler module that neither
            # module_loader (stdlib/test only) nor imports.resolve_source
            # (.mojo only) can resolve. Scan it directly for its
            # frozenset/set module globals so a re-exported set doesn't fall
            # to the codegen "undeclared -> (int64_t)0" NULL-set crash.
            # Scoped to global_var consumption below — no fn/struct/overload
            # signature is taken from this path.
            import module_loader as _mlmod2
            # `gimple_codegen._SELFHOST_DIR`, not `_mlmod2.__file__`: a
            # compiled-in module object has no `__file__` attribute, so
            # `os.path.abspath(_mlmod2.__file__)` raised `AttributeError:
            # __file__` and killed the whole `./mojoc --dump fire.py`
            # self-compile. `_SELFHOST_DIR` is the same sibling directory
            # (it's `dirname(abspath(gimple_codegen.__file__))`, and every
            # compiler `.py` lives in one directory) and is already the
            # value the rest of the self-host machinery keys off.
            _sd = gimple_codegen._SELFHOST_DIR
            # Plain `+` concatenation, NOT `os.path.join(_sd, ...)`: the
            # os.path.join RETURN VALUE itself came back with a working
            # `os.path.isfile()`/`open()` (content intact) but a
            # corrupted `len()` self-hosted — a real, independently
            # confirmed bug (fixed here), though NOT the cause of the
            # `exports.get(name)` misses documented just below: that
            # symptom is UNCHANGED with this fix applied, so its root
            # cause is deeper still (see the tracking doc).
            _cand = _sd + '/' + mod.split('.')[-1] + '.py'
            if os.path.isfile(_cand):
                exports = _mlmod2.load_module_from_path(_cand)
                qual = _mlmod2.module_name_for_path(_cand)
        return exports, qual

    def _register_global(exports, qual, name, alias, own_bound_skip):
        # The export entry, then the same facts both spellings need: the
        # accessor symbol, the home module, and the extern decl. `alias`
        # is the local binding of a `from` import (an `import` statement
        # never binds a member); `own_bound_skip` is the `from` path's
        # Python-shadowing rule.
        #
        # That rule: a name this module binds at module scope ITSELF is
        # not the import's — `from fgl_b import N` followed by a module-level
        # `N = 'a-side'` rebinds it in this module's namespace (Python
        # semantics), so a bare read is this module's own field, and the
        # accessor of `fgl_b`'s `N` must not be registered for it.
        # `_lie_imported_global_accessor` would otherwise take the read
        # ahead of the owned-global routing in `bare_global_read_plan`
        # and print 'b-side' where CPython prints 'a-side'. The
        # registration cannot tell a shadowed name apart by itself: the
        # export scan of `fgl_b` now answers for any scalar global in any
        # `.py` module (module_loader `_py_sibling_exports`), so the
        # importer's own binding has to be excluded here. The alias path
        # passes `own_bound_skip=False` on purpose: a qualified read
        # (`alias.N`) is never shadowed by this module's own binding.
        info = exports.get(name)
        if not info or info.get('kind') != 'global_var':
            return None
        sym = alias if alias else name
        if own_bound_skip and sym in _own_bound:
            return None
        ctype = info.get('c_return_type', 'int64_t')
        # A re-exported global (`from gimple_codegen import _C_RESERVED_
        # FUNCS`, itself `from gimple_ctypes import ...`) is accessed
        # through the accessor its TRUE defining module emits — use the
        # home path the scanner recorded, not the module named in this
        # import statement.
        _home_qual = qual
        _hp = info.get('home_module_path')
        if _hp:
            import module_loader as _mlmod_g
            _home_qual = (_spelled_quals.get(os.path.abspath(_hp))
                          or _mlmod_g.module_name_for_path(_hp) or qual)
        # The DEFINER emitted its accessor under the module name it was
        # COMPILED under, which for a relative import is a relative spelling
        # (`._regexes` or `.sub._regexes`) while this reader derives the file's
        # basename (`_regexes`). `_inline_module_qualifiers` is the map from
        # every spelling the inline-compile loop registered to that compiled
        # name (path -> name, and name-key -> name), so remap through it and
        # the accessor symbol matches the definition instead of failing to
        # link (`_regexes__mojo_global_get_X` vs the emitted
        # `_sub__regexes__mojo_global_get_X`).
        if _home_qual:
            _iq_map = getattr(gen, '_inline_module_qualifiers', None)
            if _iq_map:
                _qk = msh.module_qualifier(_home_qual)
                if _qk in _iq_map:
                    _home_qual = _iq_map[_qk]
        accessor_csym = (f'{gimple_ctypes._c_field_name(_home_qual)}__mojo_global_get_'
                         f'{gimple_ctypes._c_field_name(name)}')
        guard = gimple_ctypes._stub_guard_name(accessor_csym)
        decl = (f'#ifndef {guard}\n#define {guard}\n'
                f'extern {ctype} {accessor_csym} (void);\n#endif')
        return sym, (ctype, accessor_csym, _home_qual, name), decl

    for stmt in _from_imports:
        mod = _as_str(stmt.module)
        exports, qual = _resolve_module(mod)
        if not exports or not qual:
            continue
        # `exports.get(name)` misses for a stable, reproducible SUBSET
        # of gimple_ctypes.py's real `global_var` exports self-hosted
        # (confirmed via aside/bside on gimple_exprtypes.py --dump: 2 of
        # 6 imported names always miss, the same 2 every run) even
        # though: `name` is byte-correct (`_fi_name` verified via
        # `len()`), rewriting `_fi_name` to build the string via
        # character-by-character concatenation instead of slicing made
        # no difference, and fixing the `os.path.join` corruption above
        # made no difference either. Root cause NOT YET FOUND — likely
        # inside `module_loader.py`'s own regex-based export scan or its
        # `_path_cache` dict, not in this function. See bugs/CODEGEN_
        # selfhost_actual_types_identifier_field_key.md for the full
        # investigation trail and how to continue it (the aside/bside +
        # MOJO_DEBUG-gated `_debug_note` technique used to find this).
        for _fip10 in (getattr(stmt, 'name_alias_strs', None) or []):
            name = gimple_ctypes._fi_name(_fip10)
            alias = gimple_ctypes._fi_alias(_fip10)
            _reg = _register_global(exports, qual, name, alias, True)
            if _reg is None:
                continue
            sym, entry, decl = _reg
            if sym in gen._imported_global_accessors:
                continue
            ctype, accessor_csym, _home_qual, name = entry
            gen._imported_global_accessors[sym] = (ctype, accessor_csym)
            if (exports.get(name) or {}).get('py_bool'):
                gen._imported_global_bool.add(sym)
            # The defining module's mangled name, the same one its own
            # `global_generator_key` uses: `accessor_csym` is built from it.
            gen._imported_global_home[sym] = gimple_ctypes._c_field_name(_home_qual or 'root')
            gen._imported_global_module[sym] = (_home_qual or '', name)
            gen._link_import_decl_list.append(decl)

    for stmt in _import_stmts:
        for _mod, _al in gimple_ctypes._import_targets(stmt):
            # The LOCAL name the statement binds (Python semantics): the
            # alias, or the top-level package of a dotted path, or the
            # module name itself.
            _mod = _as_str(_mod)
            _al = _as_str(_al)
            if _al:
                _local = _al
            elif '.' in _mod:
                _local = _mod[:_mod.index('.')]
            else:
                _local = _mod
            exports, qual = _resolve_module(_mod)
            if not exports or not qual:
                continue
            _members = gen._imported_alias_accessors.setdefault(_local, {})
            for _name, _info in exports.items():
                name = _as_str(_name)
                if not isinstance(_info, dict) or _info.get('kind') != 'global_var':
                    continue
                if name in _members:
                    continue
                _reg = _register_global(exports, qual, name, None, False)
                if _reg is None:
                    continue
                sym, entry, decl = _reg
                ctype, accessor_csym, _home_qual, name = entry
                _members[name] = (ctype, accessor_csym, _home_qual, name)
                # Beside the accessor, as the `from` spelling does: the
                # accessor is a C `int`, so a `FLAG = True` definer's
                # bool-ness rides in `_imported_alias_global_bool` for
                # `print(h.FLAG)` to render True/False.
                if _info.get('py_bool'):
                    gen._imported_alias_global_bool.add((_local, name))
                gen._link_import_decl_list.append(decl)


def _reconcile_imported_global_accessors(gen) -> None:
    """Take each imported global's accessor type from the DEFINING module's
    own final decision, once that module is compiled into this translation
    unit.

    `_emit_imported_global_accessors` types the accessor from module_loader's
    text-scan export, and that scan cannot reproduce the definer's rule for a
    call-valued RHS: `var N = g() + 1` exports `void *` where the definer
    types the global `int64_t`, and `var N = k()` with an unannotated
    `def k(): return "a"` exports `int64_t` where the definer types it
    `char *`. The importer's extern then disagrees with the accessor the
    definer emits in the same unit, and gcc stops with "conflicting types for
    '<mod>__mojo_global_get_N'".

    The definer's `_module_globals[mod]` entry is the exact (name, c_type)
    its accessor is generated from (`_module_global_field_type`), so reading it
    makes the extern and every read site agree with the definition by
    construction rather than by a second inference. A `do_imports` compile has
    already run that module's generator by the time phase 1.7 is complete,
    which is when this runs. When the defining module is NOT compiled in this
    unit (link mode, separate translation units), there is no entry and the
    export's answer stands.
    """
    for sym in list(gen._imported_global_accessors.keys()):
        home_name = gen._imported_global_module.get(sym)
        if not home_name or not home_name[0]:
            continue
        entry = gen._module_global_field_type(home_name[0], home_name[1])
        if not entry:
            continue
        old_ctype, accessor_csym = gen._imported_global_accessors[sym]
        new_ctype = entry[0]
        if new_ctype == old_ctype:
            continue
        gen._imported_global_accessors[sym] = (new_ctype, accessor_csym)
        old_decl = f'extern {old_ctype} {accessor_csym} (void);'
        new_decl = f'extern {new_ctype} {accessor_csym} (void);'
        rewritten = []
        for decl in gen._link_import_decl_list:
            rewritten.append(decl.replace(old_decl, new_decl))
        gen._link_import_decl_list = rewritten
    # The alias path registers the same accessor through the same export
    # table; re-type it from the same source, keyed by (alias, member).
    for _alias_name, _members in list(gen._imported_alias_accessors.items()):
        for _member, _entry in list(_members.items()):
            old_ctype, accessor_csym, _home_qual, _home_name = _entry
            if not _home_qual:
                continue
            entry = gen._module_global_field_type(_home_qual, _home_name)
            if not entry:
                continue
            new_ctype = entry[0]
            if new_ctype == old_ctype:
                continue
            _members[_member] = (new_ctype, accessor_csym, _home_qual, _home_name)
            old_decl = f'extern {old_ctype} {accessor_csym} (void);'
            new_decl = f'extern {new_ctype} {accessor_csym} (void);'
            rewritten = []
            for decl in gen._link_import_decl_list:
                rewritten.append(decl.replace(old_decl, new_decl))
            gen._link_import_decl_list = rewritten


# Runtime functions that ALWAYS return a container they just allocated and
# keep no other reference to. Each was checked against its source in
# runtime/fire_runtime.c (every `return` yields a value created by
# mojo_{list,dict,set}_new/_copy in the same function). NOT here:
# mojo_set_sorted (one return is a call whose result ownership is unclear), any
# in-place sort that returns its argument, and anything that may hand back a
# stored container.
_FRESH_CONTAINER_RETURNS = frozenset([
    'mojo_list_slice', 'mojo_list_copy', 'mojo_list_concat', 'mojo_list_repeat',
    'mojo_reversed', 'mojo_str_split', 'mojo_str_splitlines', 'mojo_str_splitlines_keep', 'mojo_range',
    'mojo_range3', 'mojo_dict_copy', 'mojo_set_copy', 'mojo_dict_keys',
    'mojo_dict_values', 'mojo_dict_items', 'mojo_dict_items_int', 'mojo_zip', 'mojo_set_union',
    'mojo_set_intersection', 'mojo_set_difference',
])


# The subset of `_FRESH_CONTAINER_RETURNS` whose result is a list that SOLELY
# owns its string ELEMENTS — every one freshly allocated by that function, and
# nothing else holding a pointer to any of them. Those elements are invisible
# to `mojo_list_free`, which releases the container and leaves them behind
# (`mojo_list_append_str` stores the pointer it is given and never copies it),
# so an owned list built by one of these is torn down with
# `mojo_list_free_owned_strs` instead. Membership is read off each function's
# source, not inferred from its result type; a function not named here keeps
# the plain free, which is the safe direction (a missed free leaks, a wrong
# one frees a string literal).
#
# `mojo_str_rsplit` is deliberately absent: it hands its result the very same
# pointers its own scratch list holds (see its comment in fire_runtime.c), so
# it is not a sole owner. Neither is any list built by `extend` or by reading
# a key back out of a dict, which is the common case and is borrowed.
_OWNS_STR_ELEMS = frozenset([
    'mojo_str_split', 'mojo_str_splitlines', 'mojo_str_splitlines_keep',
])


# Runtime functions that ALWAYS return a string they just allocated. Unlike the
# container list this one is EARNED, not assumed: a mechanical pass over every
# `char *`-returning function in runtime/fire_runtime.c kept only those whose every
# `return` is a value allocated by malloc/calloc/strdup in that same function.
# Notably absent, because they return their own argument or a static string in
# an edge case (a free() of either would crash): string_upper, string_lower,
# string_strip, mojo_str_rstrip, mojo_str_lstrip_chars, mojo_str_expandtabs,
# _str_pad, mojo_str_join (returns "" for an empty list), mojo_repr_float
# ("nan"/"inf"). mojo_repr_int is absent too (its comment says it reuses a buffer).
# mojo_char_to_str is absent on purpose: it returns one of 256 shared IMMORTAL
# one-character strings (a malloc per character of every string scan was the
# bulk of the self-hosted tokenizer's memory), so a free() of it would crash.
# mojo_char_at_str is absent for the same reason and is the entry point a string
# SUBSCRIPT and `for c in s` are lowered to (a `char`-typed argument is not a
# legal gimple argument, so `mojo_char_to_str` itself is not callable from
# generated code -- see its own comment in fire_runtime.c). Both return
# mojo_char_to_str's table entry, so both must stay off this list.
_FRESH_STRING_RETURNS = frozenset([
    'mojo_str_cat', 'mojo_str_from_int', 'mojo_cstr_slice',
    # The codepoint/stepped/length-aware slice twins of `mojo_cstr_slice`:
    # every return in each body is a fresh malloc (an empty-string malloc on
    # the degenerate paths, a malloc+memcpy copy otherwise), and none can
    # return its argument (runtime/fire_runtime.c `mojo_cstr_slice_cp` /
    # `mojo_cstr_slice_step` / `mojo_cstr_slice_n`). They were absent, so a
    # printed or otherwise consumed `s[a:b]` / `s[::k]` temp was never
    # marked fresh and no consumer could free it.
    'mojo_cstr_slice_cp', 'mojo_cstr_slice_step', 'mojo_cstr_slice_n',
    'mojo_cstr_repeat', 'mojo_cstr_reverse', 'mojo_repr_str', 'mojo_repr_str_or_none',
    # `!a`'s ascii-escape pass: copies its input into a fresh allocation on
    # every path, so a cat may free its result like any other conversion temp.
    'mojo_ascii_escape',
    'mojo_hex', 'mojo_oct', 'mojo_bin',
    # The str methods: each returns a copy the caller owns, never its receiver
    # (runtime/fire_runtime.c, `_str_fresh_copy`).
    'string_upper', 'string_lower', 'string_strip', 'mojo_str_lstrip',
    'mojo_str_rstrip', 'mojo_str_lstrip_chars', 'mojo_str_rstrip_chars',
    'mojo_str_rjust', 'mojo_str_ljust', 'mojo_str_center',
    'mojo_str_expandtabs', 'mojo_str_join',
    # The dict-keyed %-formatting primitive (`'%(prog)s v%(ver)d' % d`). It
    # builds its result through the runtime's own `_FmtBuf` and returns that
    # heap block on every path, and it is what `_lower_percent` reaches for a
    # `%(key)s` spec — which is also the only way a CONTAINER reaches a `%`
    # conversion, since a container has no int/str form. It was missing, and
    # it leaked the whole formatted buffer per call: measured 122 B/iteration
    # for `"%r" % {'k': 'v'}`, flat over a 4x range. The `fmt` argument is
    # read and copied, never returned, so there is no aliasing case.
    'mojo_str_format_dict',
])


def carry_callable_ret_types(gen, src: str, dst: str) -> None:
    """Copy the three "what does this callable really return" side tables
    from the key `src` to the key `dst`.

    Every one of these tables is keyed by the NAME a value is read under, and
    the name changes twice on the way from a lambda to a call site: the value
    is materialized into a temp (`_lower_LambdaExpr`), bound to a target by an
    assignment or declaration, and — for a MODULE-level target — read back
    through a fresh temp at every use. A table entry that does not survive
    those hops is lost, and the consumer has no other source: the
    `mojo_fnptr_call_N` / `mojo_bound_method_call_N` helpers are the
    homogenized `int64_t` convention (correct for the box they hand back,
    wrong for the value inside it), so with the type missing a `lambda: False`
    prints `0`, a `lambda: "hi"` prints its own pointer decimal and
    `m.truthy` bound to a global prints `1`.

    ONE definition, used by every hop, because the four store sites (local
    assignment, local `var`, and the two module-global store branches) and the
    global-read site were five separate hand-written copies of the same three
    lines — and the two global-store copies omitted all three, which is
    exactly the case that was broken. A copy that is forgotten is silent: the
    program keeps running and prints a plausible wrong value with exit 0."""
    for _tbl in (gen._callable_ret_types, gen._container_callable_ret,
                 gen._bound_method_ret_types, gen._func_value_names):
        if src in _tbl:
            _tbl[dst] = _tbl[src]


def factory_bound_method_ret(gen, value_node) -> str:
    """The bound-method return type a factory CALL's result carries, read
    off the callee's own `return` record (`_return_bound_method_ret_types`),
    or '' when the value is not a call to such a factory.

    This is the evidence `carry_callable_ret_from_call` copies onto the
    bound NAME after the store; the declaration sites need it BEFORE
    `_declare_var`, while the name's slot type is still being chosen,
    because a factory result's lowered temp (`_tN`) is a plain int64_t
    word that carries no `_bound_method_ret_types` entry of its own --
    measured on the merged tree (`g = mk_str("<")` with a module-global
    `g = lambda x: x > 1`): at the declare site the temp was absent from
    that table (keys empty) while `_return_bound_method_ret_types` held
    `{'mk_str': 'char *'}`, so the existing pin keyed on the temp never
    fired, the local stayed `int64_t`, and `g(">")` took the fnptr arm
    whose return lookup answered the stale same-name global record
    (`_Bool`) and printed `True` for the str result."""
    if not isinstance(value_node, gimple_ctypes.CallExpr):
        return ''
    _f = getattr(value_node, 'func', None)
    if not isinstance(_f, gimple_ctypes.IdentExpr):
        return ''
    return _as_str(gen._return_ret_for(
        _as_str(_f.name), (gen._return_bound_method_ret_types,)) or '')


def carry_callable_ret_from_call(gen, value_node, dst: str) -> None:
    """The `_return_callable_ret_types` hop: a name bound to the RESULT of a
    call to a function that returns a CALLABLE inherits that callable's return
    type.

        def a():
            e = lambda: False
            return e
        def c():
            e = a()
            print(e())        # CPython False; without this hop, 0

    `carry_callable_ret_types` cannot do this hop, and the reason is its own
    key: it copies from the lowered VALUE (`v`), and a call result is a fresh
    temp that carries no entry — the fact lives on the NODE
    (`node._callable_ret`, set by `GimpleGen.lower_expr`) and, before that, in
    the compile-scoped `_return_callable_ret_types[callee]` the callee's own
    `return` wrote. This reads the callee name straight off the CallExpr, which
    is the one spelling that has it.

    Two tables, one per representation a returned callable can have: a
    non-capturing closure or a lifted free function lands in
    `_callable_ret_types`, a capturing closure (a `MojoBoundMethod *`) in
    `_bound_method_ret_types`. The callee's `return` records each under its
    own table, and this hop copies each to the destination.

    A bound method bound through a call is NOT covered, and deliberately so:
    `f = m.truthy` is an AssignStmt whose RHS is a MemberExpr, not a call,
    and `m.truthy()` is not this shape either. What this hop buys is the one
    that was measured wrong.

    Called from the same four store sites that call `carry_callable_ret_types`,
    because a copy that is silently forgotten is a wrong value with exit 0.
    """
    if not isinstance(value_node, gimple_ctypes.CallExpr):
        return
    _f = getattr(value_node, 'func', None)
    if not isinstance(_f, gimple_ctypes.IdentExpr):
        return
    _fname = _as_str(_f.name)
    # A lifted function returns through `_callable_ret_types`; a capturing
    # closure's `MojoBoundMethod *` through `_bound_method_ret_types`, which
    # `g(...)` dispatches via `mojo_bound_method_call_N`. The lookup also
    # covers a nested factory (`def main(): def mk(): ...`), whose compiled
    # symbol is the lifted `main_mk`: a bare-name miss there leaves
    # `_lower_fnptr_call_value` no `char *` to narrow back.
    _frt = gen._return_ret_for(_fname, (gen._return_callable_ret_types,))
    if _frt:
        gen._callable_ret_types[dst] = _frt
    _brt = factory_bound_method_ret(gen, value_node)
    if _brt:
        gen._bound_method_ret_types[dst] = _brt
    # Stage 5c: the same hop for the tagged-word flag. A factory that returns a
    # closure whose body's return slot is a scalar beside None (a direct
    # closure, or a tuple of them) hands the fact to the name it is bound to.
    if gen._return_ret_for(_fname, (gen._return_bound_method_tagged,)):
        gen._bound_method_tagged.add(dst)
    if gen._return_ret_for(_fname, (gen._return_callable_tagged,)):
        gen._callable_tagged.add(dst)
    _rst = gen._return_ret_for(_fname, (gen._return_slot_tagged,))
    if _rst:
        gen._tuple_slot_tagged[dst] = _rst

    _rn = getattr(gen, '_return_func_value_names', {}).get(_fname)
    if _rn is None and _fname in getattr(gen, '_closure_envs', ()):
        _rn = getattr(gen, '_return_func_value_names', {}).get(
            f'{getattr(gen, "current_func_name", None) or ""}_{_fname}')
    if _rn:
        gen._func_value_names[dst] = _rn


def note_fresh_result(gen, t: str) -> None:
    """A container-display lowering (`[...]`, `{...}`, a comprehension) calls
    this with the temp it is about to return: the display always builds a new
    container, so the value is fresh for whoever consumes it next. The
    `%`-format width specs call it with the `_sprintf_n` buffer they hand to
    the cat: the buffer is a fresh malloc the cat copies out of and keeps
    nothing of, so the cat may release it (Status 2026-12-10f of
    `bugs/hard/gate-native-dumpfull.md`)."""
    gen._fresh_vals.add(t)


def is_fresh_container_operand(gen, node, val: str) -> bool:
    """True iff `val`, the lowered value of operand expression `node`, is a
    value NOTHING else can reference — a container or a string — so the code
    that consumes it may free it. Two conditions, both required:
      - `node` is a kind of expression that produces a value (a display, a
        call, a slice, a `+`) — never an identifier or a field read, which
        merely name a value somebody else owns; and
      - `val` is a value a fresh-producing action created and that no consumer
        has claimed yet (`_fresh_vals`). A temp is never bound to a name or
        stored by the code that produces it, and a consumer removes it from the
        set the moment it frees or claims it.
    Freeing a value that fails either test would be a use-after-free, so the
    default answer is False."""
    if val == '' or val not in gen._fresh_vals:
        return False
    if isinstance(node, (ListExpr, DictExpr, SetExpr, Comprehension,
                         CallExpr, SubscriptExpr, SliceExpr, BinaryOp,
                         TstringLiteral)):
        return True
    # An f-string, which is a plain `StringLiteral` to the parser — see
    # `fire_compiler.is_fstring_literal`. It is here for the same reason the
    # type list is: the syntactic test is "this expression can only have
    # produced this value", and `f"{xs}"` passes only vacuously otherwise,
    # because a PLAIN string literal is a `_slit_N` pool global and must not
    # be freed. The discriminator is the prefix the parser leaves on.
    return is_fstring_literal(node)


def owned_free_fn_for(gen, val: str, ctype: str) -> str:
    """The free for ONE value, not for one type: a list built by a function in
    `_OWNS_STR_ELEMS` also owns the strings in it, and they are invisible to
    `mojo_list_free`; and a fresh STRING is a plain malloc block, so the
    container table's blank answer for `char *` is not "nothing to free".
    Every place that emits a free for a specific lowered value goes through
    here so the choice is made in exactly one spot."""
    if gimple_ctypes.TypeLattice.is_list(ctype) and val in gen._owned_str_elem_vals:
        return 'mojo_list_free_owned_strs'
    if gimple_ctypes.TypeLattice.is_bytes(ctype):
        # A fresh MojoBytes is only ever a copy the lowering built for one
        # consumer (`mojo_bytes_from_cstr` under `s.as_bytes()[i]`). It is
        # deliberately NOT in `_owned_free_runtime_fn`: that table also feeds
        # scope cleanup of owned locals, where a bytes value can be shared.
        return 'mojo_bytes_free'
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        # Every producer that puts a `char *` in `_fresh_vals` allocates it:
        # `_FRESH_STRING_RETURNS` (each read off the runtime's own source), a
        # module function `analyze_returns_fresh` proved returns a fresh
        # string, and `_char_replace_impl` (always a copy). None of them can
        # return its own argument, which is the case a `free` would crash on,
        # and none of them is a string LITERAL (those are in `_slit_N` and
        # never reach here — a literal is not the lowered value of a call).
        return 'free'
    return _owned_free_runtime_fn(ctype)


def owned_push_fn_for(gen, val: str, ctype: str) -> str:
    """The cleanup thunk that matches `owned_free_fn_for` — the two must name
    the same teardown or an exception would unwind a value differently from the
    normal path."""
    if gimple_ctypes.TypeLattice.is_list(ctype) and val in gen._owned_str_elem_vals:
        return 'mojo_cleanup_push_list_strs'
    return _owned_push_runtime_fn(ctype)


def free_fresh_container(gen, val: str, ctype: str) -> None:
    """Free a fresh container operand after its consumer has read it, and
    forget it so it can never be freed twice."""
    fn = owned_free_fn_for(gen, val, ctype)
    if fn != '':
        gen._rt_void(f"{fn}", [val])
        gen._fresh_vals.discard(val)
        gen._owned_str_elem_vals.discard(val)


def free_fresh_read_operand(gen, node, ctype: str, val: str) -> None:
    """Free a fresh operand whose ONLY consumer was a read that keeps nothing.

    The call sites are the positions whose consumer reads the value once and
    never names the operand temp again: the pure-truthiness positions (an
    `if`/`elif`/`while` condition, a `not` operand delegated to
    `_ensure_bool_cond`, a ternary condition, a comprehension filter and the
    `bool(x)` builtin, which ask the runtime for the truth value through
    `mojo_truthy_cstr`, a container `len`, `mojo_truthy_word`), the two
    operands of a plain `in`/`not in` (`_lower_in_impl_values`, which asks
    the container's membership test and keeps neither operand), and the
    `char *` arguments of the builtin str methods whose runtime helper only
    reads them (`emit_methods._free_fresh_str_arg`). A provably-fresh
    container or string temp there (`s[1:4]`, `s.strip()`, `[1, 2]`, a
    fresh-returning call) leaked on every evaluation -- the containers-and-strings
    live set of the 2026-12-08c census (85M lists, 135M small strings). Callers
    invoke this AFTER the read has been emitted, so the free lands behind it in
    the same basic block; a loop-carried condition block re-executes the free
    every iteration, against that iteration's temp.

    The guard is the same predicate every other consumer uses
    (`is_fresh_container_operand`): `node` must be an expression that
    PRODUCES the value and `val` must still be in `_fresh_vals` when the
    truthiness read is done (a read that claimed the value removes it, and
    this then declines). That is what keeps the retained shapes safe: a
    name (`t = s[1:4]; if t:` -- the node is an identifier), a walrus
    (`if (t := s[1:4]): print(t)` -- the node binds a name the body reads),
    and an `and`/`or` operand selected AS the result (those call sites do
    not call this at all: their merge temp is never credited fresh, and the
    operand temp itself may be the value the expression returns).
    `free_fresh_container` forgets the value, so no later consumer can free
    it a second time, and it answers '' for word/struct types, so a value
    with no free function is simply left alone."""
    if val == '' or val not in gen._fresh_vals:
        return
    if not is_fresh_container_operand(gen, node, val):
        return
    free_fresh_container(gen, val, ctype)


def free_fresh_render_temp(gen, val: str) -> None:
    """Free a fresh `char *` render temp this unit's own lowering built and a
    consumer has now copied out of, leaving nothing behind.

    The `%`-format width specs are the caller: `_stringify_value` /
    `_repr_value` render the operand into a string that `_sprintf_n` copies
    into its buffer, and the render is dead once the sprintf returns (the
    f-string `!a` arm makes the same free for its repr temp, inline, in
    `_lower_StringLiteral`). The registry membership is the whole guard --
    there is no operand NODE to judge here, the render is this lowering's own
    product -- so a value not in `_fresh_vals` (a name, a pooled literal from
    the `None` arm, a cast temp, a render whose producer is deliberately not
    in `_OWNED_REPR_FNS` because some arm answers a literal) is left alone.
    `free_fresh_container` discards the value, so no second consumer can
    release it twice."""
    if val == '' or val not in gen._fresh_vals:
        return
    free_fresh_container(gen, val, 'char *')


def imported_struct_method_table(gen, sn: str):
    """The method table, `{method: FunctionDef}`, of a struct this unit IMPORTED
    (so it is not in `gen._analysis_structs`, which is built from this unit's own
    statements), or None when the table cannot be trusted.

    `_struct_def_nodes` holds every StructDef the unit can read, the imported
    ones included, but it is keyed by bare name and a later import overwrites an
    earlier one. So the node is used only when it is the one `_struct_name_owner`
    (first claim on the bare name) records: a second same-named class is emitted
    under a qualified symbol this lookup cannot tell from the call, and it is
    refused rather than guessed at. The table itself is the same
    `struct_method_table` the unit's own structs get."""
    sd = (getattr(gen, '_struct_def_nodes', None) or {}).get(sn)
    if not isinstance(sd, StructDef):
        return None
    if (getattr(gen, '_struct_name_owner', None) or {}).get(sn) is not sd:
        return None
    return struct_method_table(sd)


def free_fresh_nonescaping_call_args(gen, callee, node, arg_pairs, methods: dict,
                                     is_method: bool, callee_in_unit: bool) -> None:
    """Free the fresh container/string arguments of a call to ONE local
    definition whose matching parameter provably does not escape the callee.

    `callee` is the unit's single top-level `FunctionDef` the call resolves to
    (the caller checks that; anything else passes None and frees nothing).
    `is_method` is False for a plain function call (`methods` is then an empty dict, ignored). For a METHOD call
    (`obj.m(s[1:4])`) the caller passes `callee` = the method's `FunctionDef`
    and `methods` = the module's `_analysis_structs` row for the receiver's
    struct; the receiver is `callee.params[0]`, so argument `i` maps to
    `callee.params[i + 1]`. The caller also owns the dispatch check: it must
    pass a method only when the emitted call is the STATIC binding (no
    virtual-dispatch helper), because an override would run a different body.
    The escape facts are `ownership_destruct._summarize_params`: a parameter
    the callee never returns, stores, aliases, captures or hands to something
    that might keep it. Called AFTER the call has been emitted, so the callee
    has finished reading its argument; `mojo_*` consumers copy what they read
    and never retain the pointer, which is the premise the summary is built on.

    Declined (no free) for: keyword arguments, a `**`/`*` spread or any star
    parameter (positional mapping is not 1:1), keyword-only or comptime
    parameters, a call with fewer or more arguments than the parameter list
    (defaults and varargs are not modelled here), and a summary that names
    nothing. The summary resolves forwarding calls through the module's
    `_analysis_funcs` table (the same names the ownership analysis may resolve,
    defined once, undecorated), so a parameter handed to another such function
    is judged by that function's own summary; a call it cannot resolve, or a
    method call, still counts as an escape (conservative: the caller keeps its
    owner rather than guess what the inner callee keeps).

    The per-argument guard is the standing one: `node.args[i]` must produce
    the value and `arg_pairs[i]`'s temp must still be in `_fresh_vals`, so an
    argument the call lowering coerced or boxed (a new temp) or a named value
    is never freed. `free_fresh_container` forgets the value, so a second
    consumer cannot free it again."""
    if not isinstance(callee, FunctionDef) or node is None:
        return
    if len(node.kwargs) != 0 or len(callee.kwonly) != 0 or len(callee.comptime_params) != 0:
        return
    # `self` is parameter 0 of a method; argument i is parameter i + offset.
    offset = 1 if is_method else 0
    if len(arg_pairs) != len(node.args) or len(arg_pairs) + offset > len(callee.params):
        return
    if offset == 1 and len(callee.params) == 0:
        return
    for i in range(len(arg_pairs)):
        if _as_str(callee.params[i + offset][0]).startswith('*'):
            return
    # The callee's body is resolved against THIS unit's function and struct
    # tables only when the body is this unit's. An imported method's body
    # belongs to its own module, whose module-level names this unit cannot see:
    # a call that is not a builtin there is then an unresolved call, i.e. an
    # escape, which is the conservative answer.
    if callee_in_unit:
        funcs, structs = gen._analysis_funcs, gen._analysis_structs
    else:
        funcs, structs = {}, None
    if not is_method:
        names = ownership_destruct._summarize_params(
            callee, funcs, {}, gen._nonescape_summary_memo, [], None).split('|')
    else:
        # The summary memo is keyed by the callee's BARE name, so a method
        # `count` must not read or write the module function `count`'s entry:
        # a fresh memo per method summary.
        names = ownership_destruct._summarize_params(
            callee, funcs, methods, {}, [], structs).split('|')
    for i in range(len(arg_pairs)):
        if _as_str(callee.params[i + offset][0]) not in names:
            continue
        av = _as_str(arg_pairs[i][1])
        if not is_fresh_container_operand(gen, node.args[i], av):
            continue
        free_fresh_container(gen, av, _as_str(arg_pairs[i][0]))


def claim_loop_iterable_temp(gen, node, val: str, ctype: str) -> None:
    """`for x in <fresh container>:` — the iterable is consumed only by the
    loop, so it is a scoped entry that lives until the loop STATEMENT ends
    (`emit_statement_temp_frees`), which covers a normal exit, `break`, the
    `else:` clause and (via the live list) `return`. Registered at the OUTER
    loop depth, so a `break`/`continue` inside the loop body never frees it.
    Its cleanup thunk keeps an exception unwinding through the loop from
    leaking it."""
    if not is_fresh_container_operand(gen, node, val):
        return
    claim_fresh_temp(gen, val, ctype)


def claim_fresh_temp(gen, val: str, ctype: str) -> None:
    """Register `val` — a value the caller KNOWS is fresh and that only the
    statement in hand consumes — for free at that statement's end, with the
    matching cleanup thunk so an exception unwinding through it cannot leak
    it. The half of `claim_loop_iterable_temp` that does not ask whether the
    operand is fresh, for a lowering that CONSTRUCTED the value itself (a
    `for k in d` over a runtime-keyed dict builds the keys() view, which no
    source expression names)."""
    push_fn = owned_push_fn_for(gen, val, ctype)
    free_fn = owned_free_fn_for(gen, val, ctype)
    if push_fn == '' or free_fn == '':
        return
    gen._rt_void(f"{push_fn}", [val])
    _scope_register(gen, val, free_fn)
    gen._fresh_vals.discard(val)
    gen._owned_str_elem_vals.discard(val)


def emit_statement_temp_frees(gen, mark: int) -> None:
    """After a statement that may have registered temporaries (a `for`), free
    those still live beyond `mark` and forget them."""
    if len(gen._scope_live) > mark:
        _emit_scope_end(gen, mark)


def _new_bb(gen) -> str:
    gen.bb_counter += 1
    return f"bb_{gen.bb_counter}"


class EmitFrame:
    """One protected region whose exits rewrite the lines emitted inside it.

    `frame_kind` is 'try' (an early `return` in the try body pops the exception
    stack and, with a `finally`, jumps to it instead of returning -- the
    value is kept for the deferred return) or 'with' (a `break`/`continue`
    out of the body pops the stack and runs the items' teardown first).

    These used to be nested closures installed over `gen._emit`
    (`gen._emit = intercepted_emit`). The self-hosted compiler calls
    `gen._emit` as the GimpleGen METHOD it is, so the override never ran
    there: every `return` inside a `try` lost its `mojo_exc_pop()` in the
    stage2 binary (`ModuleLoader.load_module_from_path`,
    `method_receiver_kind`), and every `finally` was skipped on an early
    return. A frame stack that `_emit` itself consults is the same
    behaviour in both compilers."""
    def __init__(self, kind: str):
        self.frame_kind: str = kind
        self.bb_finally: str = ''
        self.return_value: str = ''
        self.has_return_value: bool = False
        self.saw_return: bool = False
        self.ctx_ts: list = []
        self.ctx_vs: list = []
        self.ctx_sns: list = []
        self.gctx_bases: list = []
        self.gctx_vs: list = []
        self.teardown_done: bool = False
        # True while this frame's protected region is still on the exception
        # stack when its body runs, so an exit must `mojo_exc_pop` it. False
        # for an except-handler body: the landing at `bb_exc` already popped
        # the try's region before the handler runs, and a second pop per
        # return walks `_mojo_exc_top` one level too low on every call.
        self.region_open: bool = True


def new_emit_frame(kind: str) -> EmitFrame:
    return EmitFrame(kind)


def push_emit_frame(gen, frame: EmitFrame) -> None:
    gen._emit_frames.append(frame)


def pop_emit_frame(gen) -> None:
    gen._emit_frames.pop()


def _emit_cf(gen, kind: str, line: str, val: str, level: int) -> None:
    """Emit one jump or return as seen by frame `level` and every frame
    outside it (the innermost frame is the last one; level -1 is the plain
    emitter).

    `kind` is 'goto' (`val` is the label), 'ret' (`val` is the returned
    value) or 'retv' (a `return;`); `line` is the statement's text.

    This is the ONLY code that makes an exit from a protected region run that
    region's teardown, and its only callers are `gen._goto`, `gen._ret` and
    `gen._ret_void` (emit_resolve.py).  It is told what the statement IS.  It
    used to be `_emit_through`, which every emitted line passed through and
    which recognised a return by `stripped.startswith('return ')` and sliced
    the value out with `stripped[7:]`."""
    if level < 0:
        _emit_raw(gen, line)
        gen._last_was_terminal = True
        return
    fr = gen._emit_frames[level]
    if fr.frame_kind == 'try' and (kind == 'ret' or kind == 'retv'):
        if kind == 'ret':
            # ONE variable carries the value of every early return in
            # this region to the deferred `return` after `finally`. The
            # value text itself used to be kept, so with two returns in
            # the body only the LAST one's temp was returned and the
            # other path returned an unassigned temp: `return True, out`
            # before a later `return False, out` came back as garbage
            # (the self-hosted compiler's `_infer_return_maybe_kinds`).
            if not fr.has_return_value:
                _rt = gen.func_ret_type if gen.func_ret_type else 'int64_t'
                fr.return_value = gen._new_temp(_rt)
                fr.has_return_value = True
            _emit_raw(gen, f"  {fr.return_value} = {val};")
        else:
            fr.return_value = ''
            fr.has_return_value = False
        fr.saw_return = True
        # An early return leaves the try block's protected region just as
        # much as falling off the end of it does: it must pop the
        # exception stack (_mojo_exc_top) like the normal-exit path, or a
        # whole compiler run creeps `_mojo_exc_top` past the end of
        # `_mojo_exc_stack[MOJO_EXC_STACK_MAX]`. A frame whose region was
        # already left (`region_open` False) must not pop it again.
        if fr.region_open:
            _emit_raw(gen, "  mojo_exc_pop ();")
        if fr.bb_finally != '':
            _emit_cf(gen, 'goto', f"  goto {fr.bb_finally};", fr.bb_finally, level - 1)
        else:
            _emit_cf(gen, kind, line, val, level - 1)
        gen._last_was_terminal = True
        return
    if fr.frame_kind == 'with' and (kind == 'ret' or kind == 'retv'):
        # A `return` out of the with body: the value is already lowered
        # into `val` by _gen_stmt_ReturnStmt (CPython evaluates the return
        # expression BEFORE __exit__), so stash it, pop the region, run
        # the items' teardown, then deliver the stashed value through
        # the outer frames — the try frame's pattern with _with_emit_exits
        # in place of a finally jump (contextlib inner part15: Dec's
        # inner printed dec exit before foo ran when the statement-level
        # interceptor emitted exits before the return lowering).
        if kind == 'ret':
            if not fr.has_return_value:
                _rt = gen.func_ret_type if gen.func_ret_type else 'int64_t'
                fr.return_value = gen._new_temp(_rt)
                fr.has_return_value = True
            _emit_raw(gen, f"  {fr.return_value} = {val};")
        if fr.region_open:
            _emit_raw(gen, "  mojo_exc_pop ();")
        gen._with_emit_exits(fr.ctx_ts, fr.ctx_vs, fr.ctx_sns,
                             fr.gctx_bases, fr.gctx_vs)
        fr.teardown_done = True
        if kind == 'ret':
            _emit_cf(gen, kind, '  return ' + fr.return_value + ';',
                     fr.return_value, level - 1)
        else:
            _emit_cf(gen, kind, line, val, level - 1)
        gen._last_was_terminal = True
        return
    if (fr.frame_kind == 'with' and kind == 'goto' and len(gen.loop_stack) > 0
            and (val == gen._loop_continue_bb() or val == gen._loop_break_bb())):
        # a `break` / `continue` out of the `with` body: pop the stack and
        # run the items' teardown first
        _emit_raw(gen, "  mojo_exc_pop ();")
        gen._with_emit_exits(fr.ctx_ts, fr.ctx_vs, fr.ctx_sns,
                             fr.gctx_bases, fr.gctx_vs)
        fr.teardown_done = True
    _emit_cf(gen, kind, line, val, level - 1)


def carry_dict_items_pair_shape(gen, dst: str, src: str) -> None:
    """`dst` is a list of the same `.items()` PAIRS as `src`: copy the pair
    shape across as ONE record -- the value type and both key sets together.

    The KEY half travels with the value half: `_tuple_unpack_slot_elems` types
    slot 0 `char *` exactly when the value record is present and NEITHER key
    set is, so carrying `_dict_items_val_elems` alone turned a saved
    `items = d.items()` over a tuple/bool/int-keyed dict into a str-keyed one
    (slot 0 read through `mojo_list_get_str`; a `True` key came back as `1`).
    The creation sites, the sorted() paths and every list-building copy
    (`list(...)`, `tuple(...)`, a plain assignment) go through here, so a
    new copy site cannot carry one half and not the other.
    """
    if src == dst:
        return
    if src in gen._dict_items_val_elems and dst not in gen._dict_items_val_elems:
        gen._dict_items_val_elems[dst] = gen._dict_items_val_elems[src]
    if src in gen._dict_items_int_keys:
        gen._dict_items_int_keys.add(dst)
    if src in gen._dict_items_mixed_keys:
        gen._dict_items_mixed_keys.add(dst)


def dict_items_sort_kind(gen, name: str):
    """The slot-kind constant that makes the runtime order a list of `.items()`
    pairs by CONTAINER compare (MOJO_KIND_LIST), or None when `name` is not a
    dict-items list.

    A pair's elements are not a word the element type can describe -- the
    items record holds the dict's VALUE type, not the list's element type --
    so `_elem_of` cannot select the kind. Every sort consumer asks here: the
    `.sort()` method arm and sorted()'s generic branch. CPython orders pairs
    lexicographically, which is exactly the compare MOJO_KIND_LIST selects.
    """
    if name in gen._dict_items_val_elems:
        return gimple_ctypes.TypeLattice.slot_kind_const('l')
    return None


def note_elem_tuple_slots(gen, container: str, elem: str) -> None:
    """Record `elem`'s own tuple slots as the per-slot record of the TUPLE
    ELEMENTS of `container` (`gen._elem_tuple_slots`), agree-or-drop.

    `_tuple_slot_types` is the OWN-slot record of a tuple VALUE (one list per
    tuple, read by a subscript or destructure of that value); `_elem_tuple_slots`
    is the ELEMENT-slot record of a list/tuple whose elements are tuples (one
    list describing every element tuple, read by the loop unpack, a sort-key
    lambda parameter, and an element subscript). A list literal and a list
    `append`/comprehension use this ONE rule: when every element carries the
    same `_tuple_slot_types` row, record it on the container; on disagreement,
    drop the record (and leave the poisoned empty list so a later agreeing
    element cannot re-add it after the list was observed mixed). A pure scalar
    element list never gets an entry (the element has no tuple-slot row)."""
    _ets = gen._tuple_slot_types.get(elem)
    if not _ets:
        if container in gen._elem_tuple_slots and gen._elem_tuple_slots[container] == []:
            return
        gen._elem_tuple_slots.pop(container, None)
        return
    if container in gen._elem_tuple_slots:
        _prev = gen._elem_tuple_slots[container]
        if not _prev:
            return
        if _prev == _ets:
            return
        gen._elem_tuple_slots[container] = []
        return
    gen._elem_tuple_slots[container] = list(_ets)


def carry_value_info(gen, dst: str, src: str) -> None:
    """`dst` now holds the same VALUE as `src` (a plain copy, same declared
    type): everything this backend knows about the value is true of `dst`.

    What it knows lives in tables keyed by the variable's NAME -- what a
    list's elements are, what a dict's values are, the pointer type an
    `int64_t` really carries, whether a word is a float box or a dynamic word,
    which generator API a handle belongs to.  A copy used to carry none of
    it unless the call site remembered to (two sites carried two of the
    tables), and a value whose facts are lost is read back with the int
    accessor: 15% of sampled backend fixes are that bug.

    `gen._copy` calls this, so the facts travel with every copy.

    Rules:
    - It only FILLS: a fact already recorded for `dst` is left alone, so a
      caller that knows better (a declared annotation, a narrowing) wins.
    - OWNERSHIP does not travel (`_fresh_vals`, `_owned_*`).  Those say which
      NAME is responsible for freeing, and two names for one fresh value is a
      double free.
    - A table added to the backend that describes a value belongs in this
      list; that is the whole cost of adding one."""
    if src == dst:
        return
    if src in gen._elem_types and dst not in gen._elem_types:
        _elem_put(gen, dst, gen._elem_types[src])
    if src in gen._nested_elem_types and dst not in gen._nested_elem_types:
        gen._nested_elem_types[dst] = gen._nested_elem_types[src]
    if src in gen._dict_val_types and dst not in gen._dict_val_types:
        gen._dict_val_types[dst] = gen._dict_val_types[src]
    if src in gen._dict_nested_val_types and dst not in gen._dict_nested_val_types:
        gen._dict_nested_val_types[dst] = gen._dict_nested_val_types[src]
    if src in gen._actual_types and dst not in gen._actual_types:
        gen._actual_types[dst] = gen._actual_types[src]
    if src in gen._tuple_slot_types and dst not in gen._tuple_slot_types:
        gen._tuple_slot_types[dst] = gen._tuple_slot_types[src]
    if src in gen._elem_tuple_slots and dst not in gen._elem_tuple_slots:
        gen._elem_tuple_slots[dst] = gen._elem_tuple_slots[src]
    if src in gen._tuple_bool_slots:
        gen._tuple_bool_slots[dst] = gen._tuple_bool_slots[src]
    if src in gen._struct_slot_kinds and dst not in gen._struct_slot_kinds:
        gen._struct_slot_kinds[dst] = gen._struct_slot_kinds[src]
    if src in gen._struct_formats and dst not in gen._struct_formats:
        gen._struct_formats[dst] = gen._struct_formats[src]
    if src in gen._callable_ret_types and dst not in gen._callable_ret_types:
        gen._callable_ret_types[dst] = gen._callable_ret_types[src]
    if src in gen._bound_method_ret_types and dst not in gen._bound_method_ret_types:
        gen._bound_method_ret_types[dst] = gen._bound_method_ret_types[src]
    if src in gen._bound_method_tagged and dst not in gen._bound_method_tagged:
        gen._bound_method_tagged.add(dst)
    if src in gen._callable_tagged and dst not in gen._callable_tagged:
        gen._callable_tagged.add(dst)
    if src in gen._tuple_slot_tagged and dst not in gen._tuple_slot_tagged:
        gen._tuple_slot_tagged[dst] = gen._tuple_slot_tagged[src]
    if src in gen._container_callable_ret and dst not in gen._container_callable_ret:
        gen._container_callable_ret[dst] = gen._container_callable_ret[src]
    # The per-key half (`_dict_key_callable_ret`) is keyed by (container, key),
    # so it travels entry by entry: `table = {...}` binds the literal's temp to
    # a name and the call site names the local, not the temp (funcs/08).
    _dkcr = getattr(gen, '_dict_key_callable_ret', None)
    if _dkcr:
        # Keys are `container + '\x00' + key` TEXT, not `(container, key)` tuples: a tuple dict key is an
        # encoded object in the compiled compiler, and a key rebuilt from its slots (or re-read from
        # `keys()`) was not the stored one, so the lookup raised KeyError
        # (bootstrap-stage2-dumps:myinterpreter.py, `('_t2', 'assert_equal')`).
        _dk_keys: list = list(_dkcr.keys())
        _dk_pre: str = src + '\x00'
        for _dk0 in _dk_keys:
            _dk: str = _as_str(_dk0)
            if _dk.startswith(_dk_pre):
                _dk_new: str = dst + '\x00' + _dk[len(_dk_pre):]
                if _dk_new not in _dkcr:
                    _dkcr[_dk_new] = _dkcr[_dk]
    if src in gen._func_value_names and dst not in gen._func_value_names:
        gen._func_value_names[dst] = gen._func_value_names[src]
    if src in gen._builtin_method_values and dst not in gen._builtin_method_values:
        gen._builtin_method_values[dst] = gen._builtin_method_values[src]
    if src in gen._generator_var_api and dst not in gen._generator_var_api:
        gen._generator_var_api[dst] = gen._generator_var_api[src]
    if src in gen._async_var_api and dst not in gen._async_var_api:
        gen._async_var_api[dst] = gen._async_var_api[src]
    if src in gen._taskgroup_var_api and dst not in gen._taskgroup_var_api:
        gen._taskgroup_var_api[dst] = gen._taskgroup_var_api[src]
    if src in gen._rtobj_kinds and dst not in gen._rtobj_kinds:
        gen._rtobj_kinds[dst] = gen._rtobj_kinds[src]
    # A set's recorded element kinds travel with the set: `s = {None}` binds
    # the literal's temp to `s`, and the iteration lowerings ask the BOUND
    # name whether a `None` member is possible (`set_may_contain_none`). The
    # list copy shares the row object, so a later `.add()` on either name
    # keeps one record -- the same aliasing `_elem_types` does not need
    # because a scalar elem type is replaced whole, never appended to.
    if src in gen._set_elem_kinds and dst not in gen._set_elem_kinds:
        gen._set_elem_kinds[dst] = gen._set_elem_kinds[src]
    carry_dict_items_pair_shape(gen, dst, src)
    # The per-temp value record (mojo/middle/valueinfo.py): what KIND the word
    # is (plain int / erased pointer / dynamic word / box) and the facts that
    # are not a kind (tagged, per-slot kinds, an unknown-kind container). They
    # describe the VALUE, like every table above, so they travel with a copy.
    gen._word_carry(dst, src)


def retype_boxed_container(gen, et: str, ev: str) -> tuple[str, str]:
    """A BOXED CONTAINER word — a module-global list/dict/set read back as an
    `int64_t`, or a call result whose static type is the box but whose real
    value, per `_get_actual_type`, is a container — as the container it is.

    The one re-typing the `repr()` route (`_repr_value`) and the `str()` /
    `%s` / f-string route (`_stringify_value`) both need, so it lives here
    once. The cast is the same value under a container type, so the per-slot
    kinds the word carries travel to the cast temp (`carry_slot_kinds`);
    without that a returned tuple's `(None,)` reached `_list_repr_fn` unmarked.
    Returns `(et, ev)` unchanged when the word is not a boxed container."""
    if gimple_ctypes.TypeLattice.is_int_word_or_voidp(et):
        _real = gen._get_actual_type(et, ev)
        if (gimple_ctypes.TypeLattice.is_set(_real) or gimple_ctypes.TypeLattice.is_dict(_real) or gimple_ctypes.TypeLattice.is_list(_real)):
            _src = ev
            ev = gen._cast(_real, ev)
            carry_slot_kinds(gen, ev, _src)
            return _real, ev
    return et, ev


def carry_slot_kinds(gen, dst: str, src: str) -> None:
    """`dst` is a re-typed view of the SAME value as `src` (a cast to a
    container type, not a copy into a new value): the per-slot kinds `src`
    carries travel with it.

    The narrow half of `carry_value_info`, for a conversion that is not a
    plain copy. `carry_value_info` also moves the word's KIND (int, dyn, box),
    which a cast to `MojoList *` does not preserve, so only the slot-kinds
    facts are copied here: the statically known row (`_struct_slot_kinds`),
    the boolean "has per-slot kinds", and the "runtime-kinded" mark that
    tells `_list_repr_fn` to ask the runtime. A fact is only ADDED, the same
    rule `carry_value_info` uses."""
    if src == dst:
        return
    if src in gen._struct_slot_kinds and dst not in gen._struct_slot_kinds:
        gen._struct_slot_kinds[dst] = gen._struct_slot_kinds[src]
    if gen._word_has_slot_kinds(src):
        gen._word_mark_slot_kinds(dst)
    if gen._word_is_runtime_kinded(src):
        gen._word_mark_runtime_kinded(dst)


def note_call_result(gen, dst: str, fname: str) -> None:
    """`dst` is about to receive the result of a call to `fname`: record what
    that says about who owns it.

    A runtime function in `_FRESH_CONTAINER_RETURNS` / `_FRESH_STRING_RETURNS`
    always returns a brand-new object, so a consumer that receives exactly
    this value may free it once it has read it; one in `_OWNS_STR_ELEMS`
    also owns the strings inside it.  Called by the three things that emit a
    call with a result (`_rt_call`, `_rt_into`, `_emit_call`), which KNOW the
    callee -- the emitter used to recover it from the line's text."""
    if fname in _FRESH_CONTAINER_RETURNS or fname in _FRESH_STRING_RETURNS:
        gen._fresh_vals.add(dst)
        if fname in _OWNS_STR_ELEMS:
            gen._owned_str_elem_vals.add(dst)


def _goto_raw(gen, label: str) -> None:
    """A jump that leaves NO protected region, whatever frames are open (a
    loop's own back edge inside its own exception frame).  Everything else
    uses `gen._goto`."""
    _emit_raw(gen, f"  goto {label};")
    gen._last_was_terminal = True


def _emit(gen, line: str):
    """Emit one statement that is not a jump or a return.  Those go through
    `gen._goto` / `gen._cond_goto` / `gen._ret` / `gen._ret_void`, which is how
    an exit from a `try` or `with` region gets its teardown; a jump spelled as
    text here would silently skip it, so it is refused."""
    _s = line.lstrip()
    if _s.startswith('return ') or _s.startswith('return;') or _s.startswith('goto '):
        raise RuntimeError(
            "internal: a jump or return was emitted as text (" + _s.strip()
            + "); use gen._goto / gen._ret / gen._ret_void")
    _emit_raw(gen, line)


def _emit_raw(gen, line: str):
    # GCC numbers a `-fgimple` diagnostic from the last `#line` directive,
    # counting physical lines. So every statement line gets its own directive
    # directly above it (gen_stmt sets `_stmt_line_directive` to the innermost
    # statement's); a statement that lowers to many lines is no longer
    # attributed to its first line plus a count. Directives, preprocessor
    # lines and blanks are not statement lines and are not stamped.
    # `build.append` applies that rule to every statement the builder emits.
    build.raw(gen, line)
    # Not a terminal statement, as far as this function knows: the three
    # that are (`goto`, `return v`, `return`) are emitted by `_emit_cf` /
    # `_goto_raw`, which set the flag after this returns.
    gen._last_was_terminal = False


def body_text(gen) -> list:
    """`gen.body_lines` as printable C lines (GIR stage 3c).

    A body entry is an `Instr`; `Instr.line()` is the one rule that turns a
    shape into what the body prints. The function-assembly sites spread this
    list into their line list, so none of them needs to know a statement's
    kind."""
    return render_lines(gen.body_lines)


def _elem_of(gen, name: str) -> str:
    """Element type for a container variable — the C SPELLING.

    Stage 4 step 2 measured the reader flip (`-> Type`) as unsafe at this
    seam: all 59 call sites feed C-TYPE contexts (`_declare_var`'s ctype,
    `_cast`, `_actual_types`, `var_types`, `_struct_name_of`/
    `_dict_subclass_of`, a subscript's result type), not just the
    `TypeLattice` predicates that already accept either form. The `Type` form
    lives in `gimple_ctypes._elem_type_of` (L3 steps 1-3); this answers the
    spelling that the C-type consumers need, and a `Type` value stored in the
    table is answered by its `.name`.
    """
    # `_elem_name` takes a `Type` or a spelling and always answers a spelling.
    # The old `isinstance(v, gir_types.Type)` test is a module-attribute
    # isinstance, which is False in the self-hosted binary, so a stored `Type`
    # fell through and came back AS the Type object: consumers that compare the
    # result to a spelling (`_declared_as_other`) then saw a retype of every
    # loop over a container whose element type was recorded
    # (classes/14: a second `for it in items` minted `_shadow1_it`).
    # An unrecorded name is decided by the dict membership test, NOT by the
    # `None` that `_elem_stored` answers for it: self-hosted, that `None` is
    # the erased word 0 and `v is None` is unreliable, so it fell through to
    # `_elem_name(0)` == '' and `for x in <untyped list param>` declared
    # ` x;` (no C type at all). Truthiness covers the other "nothing usable"
    # answers (erased slot, out-of-range pointer); no recorded spelling is
    # the empty string, so the default loses nothing.
    if name not in gen._elem_types:
        return 'int64_t'
    v = gimple_ctypes._elem_stored(gen, name)
    if not v:
        return 'int64_t'
    return _elem_name(v)


_DICT_VAL_INT_MARKER = 'int'
_DICT_VAL_MIXED_MARKER = 'mixed'
# A dict whose values disagree AND whose `None` was stored as the shared BOX
# (the store that recorded it boxed it). 'mixed' alone is not that evidence:
# a pointer-valued slot spells None as NULL, and a merely-seeded 'int64_t'
# domain is silence (stage 5c rule 1 / rule 3), so only this marker makes a
# read of the slot ask the box's kind.
_DICT_VAL_MIXEDBOX_MARKER = 'mixedbox'


def _dict_val_of(gen, name: str) -> str:
    """Value C type for a dict variable, normalized to a type this runtime has.

    `'int'` is an INTERNAL marker — `TypeLattice.join` returns it when a `_Bool`
    and an `int` meet, and `_SCALAR_INT_TYPES` lists it beside `int64_t` — but
    it is not a C type this compiler emits: C's `int` is 32-bit, so declaring a
    temp `int` and assigning it a 64-bit word TRUNCATES rather than widens, and
    under `-fgimple`'s verifier it is a hard error before that:
    `non-trivial conversion in 'var_decl'`.

    It reached a declaration through `dict.get`'s result type. Measured on
    `selfhost` after the merge of ten branches, one such temp per `.get` on
    `_NODE_TYPE_CODES`, whose value type is `join('_Bool', 'int') == 'int'`:

        int64_t _t5 = mojo_dict_get_int(...);
        int      _t9 = _t5;          // ← ast_rewriter.py:137

    The fix belongs HERE rather than at the `.get` that first saw it, because
    this is the chokepoint every reader of a recorded dict value type goes
    through, and `int` is this runtime's word type in every spelling — which is
    also what `_cast` has always done (see `types.py`, where `int` and
    `int64_t` are interchangeable for a cast). A reader that genuinely wants
    the marker asks `_dict_val_types` directly; a reader that wants to DECLARE
    a C variable comes through here.
    """
    vt = gen._dict_val_types.get(name, 'int64_t')
    # 'mixed'/'mixedbox' are the store-side join for a dict whose values
    # disagree: neither is a C type, so a declaration gets the word.
    return 'int64_t' if (vt == _DICT_VAL_INT_MARKER
                         or vt == _DICT_VAL_MIXED_MARKER
                         or vt == _DICT_VAL_MIXEDBOX_MARKER) else vt


def _dict_val_mixed(gen, name: str) -> bool:
    """True when the dict's stores disagree on value type (see the store in emit_stmts). Its reads must not use a
    typed accessor: each slot carries its own kind, and only the boxed read keeps it. Both markers answer: 'mixed'
    (no `None` observed) and 'mixedbox' (`None` observed and stored as the shared box)."""
    return gen._dict_val_types.get(name) in (_DICT_VAL_MIXED_MARKER,
                                             _DICT_VAL_MIXEDBOX_MARKER)


def _dict_slot_none_is_box(gen, name: str) -> bool:
    """Whether a READ of `name`'s value slot can hold the None BOX.

    The DECISION (GIR stage 5c) splits by what the slot holds: a slot
    whose observed values are scalars (or a scalar beside a reference) spells
    None as the shared box, so its read is a box-holding word and
    `d[k] is None` must ask the box's kind. A REFERENCES-only slot spells None
    as NULL, and an UNKNOWN domain is silence (rule 3) -- for both, the word
    compare is the right test, and a box read would say False for a live None.

    The evidence is the `'mixedbox'` domain marker, written by exactly the two
    places that know a `None` was stored AS THE BOX: a literal with a None
    value (`exprtypes.dict_literal_val_ctype`) and a store whose kind is
    'none' (`_join_dict_store`). A plain 'mixed' (a pointer beside another
    kind) and a merely-recorded scalar domain are not evidence: the first
    attempt marked every boxed read, and `pick(d, "b")` over a dict of erased
    struct pointers saw `d[k] is None` False and dereferenced the NULL on
    `d[k].v`.
    """
    return gen._dict_val_types.get(name) == _DICT_VAL_MIXEDBOX_MARKER


def _dict_val_is_known(gen, name: str) -> bool:
    """Whether `_dict_val_of`'s answer for `name` is EVIDENCE or its no-evidence
    default.

    `_dict_val_types` only gets an entry when codegen saw a store into that
    dict, so the absent case is directly available — and it has to be, because
    `_dict_val_of` answers `'int64_t'` both for a dict KNOWN to hold ints and
    for a dict whose value type nobody has observed. Two readers need those
    apart, and mixing them is not cosmetic: `dict.get`'s lowering used the
    DEFAULT argument's type as the value type whenever `_dict_val_of` said
    `int64_t`, so `d = {"a": 1}; d.get("a", "y")` emitted `mojo_dict_get_str`
    on an int-valued dict and `print` called `strlen(1)`. Same shape for
    `d.pop(k, default)`'s value accessor — see
    “A dict's value accessor is guessed from the DEFAULT argument”. Callers that
    only compare against a concrete type (`double`, `char *`, a container) are
    unaffected by the ambiguity and should keep reading `_dict_val_of`.
    """
    return name in gen._dict_val_types


def _copy_dict_metadata(gen, dst: str, src: str) -> None:
    """Carry a copied dict's VALUE type, KEY domain and recorded struct repr to `dst`.

    The same argument `mojo_list_copy` makes for `mojo_list_inherit_kinds`, and
    it is the same two properties: a copy holds the same values, so it has to
    describe them the same way, and one function here for both callers
    (`dict(<a dict>)` in `_lower_builtin_dict` and `d.copy()` in
    `_lower_dict_method`) rather than one block each — a per-caller copy is how
    a third derivation would end up not asking at all.

    Both halves are needed and neither is recoverable at the read. The runtime
    already does its half (`mojo_dict_update` copies `src->val_repr`, which is
    what `mojo_dict_copy` and `d | other` come through), so the value list it
    builds IS rendered by the struct's own `__repr__` at run time — and the
    CODEGEN still chose `mojo_repr_list_ints` for it, because the walker is
    picked from this table and the copy had no entry in it. Measured:
    `p = P("a"); d = {}; d['k'] = p; f = dict(d); print(f.values())` printed a
    raw pointer decimal where CPython prints `[R<a>]` and where `d.values()`
    one line earlier printed `[R<a>]`.

    Copies only, deliberately: nothing here invents a value type, so a source
    this codegen knows nothing about still yields a copy that says nothing,
    which is the honest answer and what every reader already handles.
    """
    _vt = gen._dict_val_types.get(src)
    if _vt:
        gen._dict_val_types[dst] = _vt
    _vr = gen._dict_val_repr.get(src)
    if _vr:
        gen._dict_val_repr[dst] = _vr
    _kt = gen._dict_key_types.get(src)
    if _kt:
        gen._dict_key_types[dst] = _kt


# ── The dict KEY DOMAIN ────────────────────────────────────────────────────
# Which KIND of key a dict holds, as far as this compile can tell. Three
# markers, plus absence meaning `mixed` (see `_dict_key_of`):
#
#   _DICT_KEY_INT_MARKER    every key store was a proven integer word (or an
#                           integral float literal), so `keys()` hands out
#                           integers and can be typed `int64_t` outright;
#   _DICT_KEY_STR_MARKER    every key store was a STRING: `keys()` stays
#                           `char *`, exactly as it always was;
#   _DICT_KEY_MIXED_MARKER  the stores disagree, the key is something whose
#                           domain only the runtime knows (an untyped word, a
#                           non-integral float, a tuple, a BYTES value, or a
#                           BOOL — the last two because their OBJECT is not
#                           their text / not the integer they share a word
#                           with), or NOBODY recorded a store at all — a dict
#                           that crossed a function boundary. `keys()` is then
#                           a RUNTIME-KINDED list — `int64_t` plus
#                           `_word_mark_slot_kinds` — because the runtime
#                           records a per-slot kinds row on every key view
#                           (`mojo_dict_keys`).
#
# `char *` is only ever claimed from EVIDENCE, never by default. A key list
# typed `char *` whose slots are integers is a SIGSEGV (an integer read as a
# string pointer: `gimple_dict_key_computed_reaches_every_dict_consumer`), while
# the runtime-kinded answer is correct for every domain — the row says what each
# slot holds, so a str key still reads as its string and an int key as its
# integer. That asymmetry is why the unknown case is `mixed` and not `str`.
_DICT_KEY_INT_MARKER = 'int'
_DICT_KEY_STR_MARKER = 'str'
_DICT_KEY_MIXED_MARKER = 'mixed'


def _dict_key_of(gen, name: str) -> str:
    """The KEY DOMAIN of dict `name`: `int`, `str` or `mixed`.

    Three sources, in order:
    1. the stores this compile watched (`_dict_key_types`, written by
       `_join_dict_key` / `_merge_dict_key_domain`);
    2. an annotated `Dict[Int, V]` NAME (`gen._int_keyed_dicts`) — the existing
       whole-function analysis, and the only evidence there is for a dict this
       function never stores into (a parameter). It is what `for k in d` and
       `for k, v in d.items()` already consult; a `d.keys()` on the same name
       must not disagree with them about what a key IS. The table wins where
       both speak: a store this compile saw is the stronger fact (an annotated
       `Dict[Int, V]` that really holds a non-canonical str key is `mixed`).
    3. otherwise `mixed` — "only the runtime knows". That is the answer for a
       dict whose stores this function never saw (a parameter with no
       annotation, a call result), and it is a RUNTIME-KINDED list rather than
       a `char *` one on purpose: the runtime's per-slot kinds row describes
       every domain correctly, while a `char *` claim about integer slots is a
       SIGSEGV.

    See the marker block above."""
    _k = gen._dict_key_types.get(name)
    if _k:
        return _k
    if name in getattr(gen, '_int_keyed_dicts', ()):
        return _DICT_KEY_INT_MARKER
    return _DICT_KEY_MIXED_MARKER


def _dict_key_int(gen, name: str) -> bool:
    """True when the dict's keys are provably integers, so `keys()`/`items()`
    can be typed `int64_t` with no per-slot kinds row to consult."""
    return _dict_key_of(gen, name) == _DICT_KEY_INT_MARKER


def dict_loop_key_domain(gen, it) -> str:
    """The KEY DOMAIN of the dict that a LOOP iterable `it` names — `int`,
    `str`, `mixed` — read from the same table `d.keys()`/`d.items()`/
    `sorted(d)` type their views with (`_dict_key_of`), or '' when `it` does
    not name a dict this compile can track (a call, a subscript, a field
    read).

    A bare `for k in d` used to be answered from `gen._int_keyed_dicts`
    alone, i.e. only an ANNOTATED `Dict[Int, V]` name bound the integer. A
    dict whose keys the compiler watched being STORED as integers
    (`squares[i] = i * i`) is not in that set, and every other domain was
    "the key's text". That made the loop the ONE view that disagreed with
    `d.keys()` about what a key is: `sorted(squares.keys())` printed
    `[-2, -1, 0]` while `for k in squares: print(k + 1)` concatenated the
    decimal text (`-21`). Asking the SAME table for both is what keeps them
    from disagreeing again.

    Read by BOTH loop lowerings — the `for` statement
    (`emit_loops._gen_for_iter`) and the comprehension
    (`_lower_comprehension`'s dict arm) — so the two spellings of iteration
    cannot drift apart either. The `int` answer takes the integer iterator /
    a key list typed `int64_t`; `str` keeps the text iterator; `mixed` (only
    the runtime knows a slot's kind) iterates the keys() view
    (`lower_dict_keys_view`)."""
    if not isinstance(it, gimple_ctypes.IdentExpr):
        return ''
    return _dict_key_of(gen, it.name)


def lower_dict_keys_view(gen, dv: str) -> str:
    """The `mojo_dict_keys` view of dict `dv`, typed and marked for a
    RUNTIME-KINDED key domain — the exact list `for k in d.keys()` iterates,
    so `for k in d` over a `mixed` dict and every `.keys()` loop cannot
    disagree about whether a key is the object or its text spelling, by
    construction rather than by two accessors kept in step.

    The result is a `MojoList *` whose element type is `int64_t` and whose
    per-slot kinds row is the runtime's: every slot comes back as its own
    object (the integer, the None box, the tuple, the key text) and the
    kinds-aware list reader a caller already has (`_gen_for_list` /
    `_compr_list_loop`) yields the word every consumer dispatches on.

    The result is FRESH (`mojo_dict_keys` is in `_FRESH_CONTAINER_RETURNS`,
    and its key strings/objects are borrowed from the dict, not owned by the
    list), so the caller owns it and must free it after its one consumer:
    `claim_fresh_temp` for a loop STATEMENT, `free_fresh_container` after a
    comprehension's loop."""
    dptr = dv
    if dv in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, dv)):
        dptr = gen._coerce_to_type('int64_t', 'MojoDict *', dv)
    keys = gen._rt_call('MojoList *', 'mojo_dict_keys', [dptr])
    _elem_put(gen, keys, 'int64_t')
    gen._word_mark_slot_kinds(keys)
    return keys


def lower_set_rows_view(gen, sv: str) -> str:
    """The elements of set `sv` as a list, for a target that takes them apart
    (`for a, b in s`). The iterator of a set hands out one word; the readers of a
    list know how to unpack a row. Marked as `lower_dict_keys_view` marks its
    list, and fresh in the same way: the caller frees it."""
    sptr = sv
    if sv in gen.var_types and gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, sv)):
        sptr = gen._coerce_to_type('int64_t', 'MojoSet *', sv)
    rows = gen._rt_call('MojoList *', 'mojo_set_to_list', [sptr])
    _elem_put(gen, rows, 'int64_t')
    gen._word_mark_slot_kinds(rows)
    return rows


def _dict_key_runtime_kinded(gen, name: str) -> bool:
    """True when the dict's key domain is only a RUNTIME fact (mixed stores, an
    untyped key word, a float, a tuple key). The list `keys()`/`items()` builds
    then carries a per-slot kinds row, and every element read must go through
    the boxed accessor — the same rule `_dict_val_mixed` applies to values."""
    return _dict_key_of(gen, name) == _DICT_KEY_MIXED_MARKER


def _merge_dict_key_domain(gen, dst: str, src: str) -> None:
    """Join `src`'s recorded KEY DOMAIN into `dst`'s.

    For the dict-to-dict operations where no key OPERAND exists at the store
    site — `d.update(other)`, `d | other`, and the multi-clause dict
    comprehension's `mojo_dict_update` merge — so there is nothing for
    `_join_dict_key` to classify. Without it, `d = {}; d.update(int_keyed)`
    would leave `d` on the `mixed` default and `.keys()` on `d` would hand out
    a runtime-kinded view — correct, but the entries' own integer/str domain is
    a fact this compile HAS seen, so it is recorded rather than given up on.

    A join, not an assignment: the destination may already have recorded a
    different domain of its own, and two disagreeing domains are `mixed`.
    """
    _k = gen._dict_key_types.get(src)
    if not _k:
        return
    _prev = gen._dict_key_types.get(dst)
    if _prev is None or _prev == _k:
        gen._dict_key_types[dst] = _k
    else:
        gen._dict_key_types[dst] = _DICT_KEY_MIXED_MARKER


def _dict_key_list_elem(gen, name: str) -> tuple[str, bool]:
    """The C element type a KEY VIEW of dict `name` must be recorded with, and
    whether it needs the runtime-kinded marker: `(elem_ctype, slot_kinded)`.

    `('char *', False)` — the answer only for a dict whose every observed key
    store was a string. Anything less certain is `int64_t` + the runtime-kinded
    marker, because that reading is correct for every domain and a `char *`
    claim about integer slots is a SIGSEGV.

    `('int64_t', False)` for a dict whose every key store was a proven integer:
    the list really does hold integers, and no kinds row is needed.
    `('int64_t', True)` when the domain is a runtime fact (mixed stores, an
    untyped key word, a float, a tuple key, or no observed store at all): the
    runtime records a per-slot kinds row on every key view, so the element must
    be read boxed and the temp marked `_word_mark_slot_kinds` — the same
    convention `_ldm_values`' mixed case uses for values.

    This is the codegen half of the change that makes `d.keys()` hand back key
    OBJECTS; the runtime half alone SIGSEGV'd a loop that read an integer key as
    a `char *` (`gimple_dict_key_computed_reaches_every_dict_consumer`). One
    helper rather than one per call site (`keys`, `items`, `sorted(d)`), so the
    three cannot type the same dict's key list three ways."""
    _d = _dict_key_of(gen, name)
    if _d == _DICT_KEY_INT_MARKER:
        return 'int64_t', False
    if _d == _DICT_KEY_MIXED_MARKER:
        return 'int64_t', True
    return 'char *', False


_CAST_ONLY_RE = re.compile(r'^\(\s*[A-Za-z_][A-Za-z0-9_ ]*\*?\s*\)\s*\(?\s*'
                           r'([A-Za-z_][A-Za-z0-9_]*)\s*\)?$')


def _dict_val_of_expr(gen, expr) -> str:
    """The recorded dict VALUE type of an already-emitted operand EXPRESSION,
    or None when nothing is recorded for it.

    `_dict_val_of` keys on a source-level name, which is all a subscript's
    receiver ever is. A binary operator's operands are expressions — the
    `mojo_environ_dict ()` call, a cast of a variable to the dict pointer type
    — so unwrap the pointer casts the operator lowering wraps around them
    before giving up. Returns None rather than the `int64_t` default on
    purpose: "not recorded" and "recorded as int64_t" are different facts,
    and the caller (the dict-union value-type join) must not confuse them.
    """

    if not isinstance(expr, str):
        return None
    seen = expr
    for _ in range(4):
        hit = gen._dict_val_types.get(seen)
        if hit is not None:
            return hit
        m = _CAST_ONLY_RE.match(seen)
        if m is None:
            return None
        seen = m.group(1)
    return None


def _dict_union_val_type(gen, lv, rv) -> str:
    """Value C type of `lv | rv` when both operands are dicts, else ''.

    `a | b` allocates a NEW dict, so its value type is not recorded anywhere
    by the assignment that follows — and with no record, every later read
    dispatches to `mojo_dict_get_int` and hands back the stored pointer's bit
    pattern. That is why `merged.get(k)` on `env_defaults | os.environ |
    updates` printed an address while `merged[k]` (which reads the same slot
    through the SUBSCRIPT path, fed by the same `_dict_val_types` but keyed
    off the operand) printed the string.

    The join is deliberately NOT TypeLattice.join, which resolves
    int64_t-vs-char* to `char *` and would then truncate every integer the
    union inherited from the other side. Only an AGREEMENT propagates; a
    disagreement means the merged dict is genuinely heterogeneous (Python:
    `{'x': 1} | {'y': 's'}` has mixed value types), and this dict
    representation has one int64_t slot plus a `kind` tag and no static type
    for "either", so those stay unrecorded — the pre-existing behaviour —
    rather than becoming a new silent miscompile. See
    the remaining heterogeneous dict-union gap.
    """
    lvt = _dict_val_of_expr(gen, lv)
    rvt = _dict_val_of_expr(gen, rv)
    # `int64_t` is this table's DEFAULT answer, not a fact about the value, so
    # an operand carrying it contributes nothing: recording it as evidence
    # could only ever collide with a real answer from the other side. That is
    # the same rule the cross-call parameter contract applies to its
    # observations (`module_gen._informative_elem_ctype`), and it is what makes
    # `e = {}; m = e | {'PATH': '/a'}` work: `{}` has no value type at all, so
    # it is not a disagreement with the string operand, it is silence.
    _infos = [t for t in (lvt, rvt) if t is not None and not gimple_ctypes.TypeLattice.is_word(t)]
    if not _infos:
        return ''
    for _t in _infos:
        if _t != _infos[0]:
            return ''
    return _as_str(_infos[0])


def _scalar_arg_is_addressable_local(gen, aval) -> bool:
    """BUG-2026-016's discriminator for _emit_call's scalar->pointer
    coercion: True iff `aval` is a bare identifier that is positively
    known to be a declared LOCAL (or parameter/temp -- anything with a C
    declaration in this function body, which `var_types` tracks for
    exactly those) and is NOT tracked as an opaque pointer handle.

    The conservative exclusions are load-bearing:
      * `_actual_types` -- set precisely when codegen knows an
        int64_t-typed name really holds a struct/container pointer;
        such handles must keep the legacy by-value pass-through.
      * `_global_var_types` -- globals are excluded entirely: an
        int64_t global is the one place "holds a real FFI pointer"
        is common (the legacy branch's own cited case), and aliasing
        writes into a caller's global on behalf of an out-param was
        never the old behavior.
    Everything else reaching the coercion branch with a pointer-typed
    parameter is a genuine value argument -- today silently reinterpreted
    as an address (a near-NULL store -> segfault), per BUG-2026-016."""
    if not isinstance(aval, str):
        return False
    if aval in gen._actual_types or aval in gen._global_var_types:
        return False
    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', aval) is None:
        return False
    # Codegen temps are excluded on purpose: a temp is where an arbitrary
    # EXPRESSION's value landed (a call result, a folded constant -- e.g.
    # std/collections/list.mojo's `__iter__` passing a null UnsafePointer
    # for `src` lowered to `_t10 = 0`, which must keep reaching the
    # callee AS NULL, not as the address of the dead temp). Only a name
    # that came straight from SOURCE -- a declared local/parameter the
    # user explicitly wrote as the out-param argument -- gets aliased.
    if re.fullmatch(r'_t\d+', aval) is not None:
        return False
    return aval in gen.var_types


def _addressable_to_target(gen, ctype: str, aval: str) -> bool:
    """`UnsafePointer(to=x)`'s discriminator (see `_lower_call`'s handling
    of that plain-call keyword shape in gimple_gen_calls.py) for whether
    `aval` is a bare declared local/parameter whose address can safely be
    taken. Deliberately NOT `_scalar_arg_is_addressable_local` (BUG-2026-
    016's out-parameter-aliasing check): that helper's `_actual_types`/
    `_global_var_types` exclusions exist to tell an opaque handle boxed
    as `int64_t` apart from a genuine numeric local, which only matters
    when `ctype == 'int64_t'` (the ambiguous erasure case) -- reusing it
    unconditionally rejected every well-typed scalar PARAMETER whose
    ctype isn't literally 'int64_t' (any UInt64/Float64/Int32/… param
    gets an `_actual_types` entry purely so OTHER dispatch sites can
    recover its real type -- see the param-registration comment in
    gimple_gen_funcs.py), silently falling through to a null pointer --
    confirmed via std/sys/_amdgpu.mojo's `hsa_signal_add(sig: UInt64,
    ...)`, `UnsafePointer(to=sig)`. A genuinely non-'int64_t' ctype can
    never be a disguised opaque handle in the first place, so the
    `_actual_types` exclusion only still applies for the ambiguous
    'int64_t' case; `_global_var_types` stays excluded unconditionally
    (a module global's own storage is the globals-struct FIELD, not a
    plain C variable -- `&aval` would take the address of a same-named
    but unrelated local shadow, not the real global)."""
    if not isinstance(aval, str):
        return False
    if aval in gen._global_var_types:
        return False
    if gimple_ctypes.TypeLattice.is_word(ctype) and aval in gen._actual_types:
        return False
    # The former `re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', aval)` /
    # `re.fullmatch(r'_t\d+', aval)` guards are GONE: `re.fullmatch` is
    # unreliable on the self-hosted path (it returned None for a plain
    # identifier), so EVERY addressable scalar target was rejected and
    # `UnsafePointer(to=value)` emitted a null pointer. They were also
    # redundant — the final `aval in gen.var_types` membership already
    # restricts `aval` to a genuine declared local/parameter name (never a
    # `_tN` temp, which is not stored in `var_types`).
    return aval in gen.var_types


#: Scalar element types a boxed list may be packed into. Deliberately a
#: closed set rather than "anything that ends in ` *`": a `void *`, a `char *`
#: and a struct pointer all end in ` *` too, and none of them is an array of
#: numbers. Packing a list into a `char *` would compile, run, and be wrong in
#: a way no test in the tree would notice, so the gate is a list of names.
_LIST_MARSHAL_ELEMS = frozenset((
    'float', 'double', 'int', 'int32_t', 'int64_t',
    'uint16_t', 'uint32_t', 'uint64_t', 'int16_t', 'uint8_t', 'int8_t',
    '__fp16', '_Bool',
))


def _list_pack_name(elem: str) -> str:
    """The generated pack helper for `elem`. Lives in device_glue so the
    name is computed the same way by the call site and by the emitter that
    defines it -- a name spelled twice is a name that eventually drifts."""
    return _gmi_glue._c_helper_name(elem)


def _list_unpack_name(elem: str) -> str:
    return _gmi_glue._c_unpack_name(elem)


def _is_pointer_view_helper(fname: str) -> bool:
    """Is `fname` one of fire_compiler.py's pointer-view identity helpers
    (`_as_dict`/`_as_list`/`_as_set`/`_as_str`), spelled bare (inside
    fire_compiler.py) or module-qualified (`fire_compiler__as_dict_<hash>`)?
    `_as_int` is deliberately not one: it asks for the raw word, and
    `mojo_box_int` would truncate a boxed double."""
    for base in ('_as_dict', '_as_list', '_as_set', '_as_str'):
        if fname == base or fname.startswith('fire_compiler_' + base):
            return True
    return False


def _sig_param_type_texts(sig: str) -> list:
    """The parameter TYPE texts of a C signature string `ret name (t1 a, t2 b)`.

    Only the shapes the import-extern block writes are supported: no function
    pointers (a parameter group containing `(` is a refusal) and no nested
    parenthesis. Returns [] when the text cannot be parsed, which callers must
    treat as "no opinion" rather than as "no parameters"."""
    op = sig.find('(')
    cp = sig.rfind(')')
    if op < 0 or cp < op:
        return []
    inner = sig[op + 1:cp].strip()
    if not inner or gimple_ctypes.TypeLattice.is_void(inner):
        return []
    if '(' in inner or ')' in inner:
        return []
    parts = []
    depth = 0
    cur = []
    for ch in inner:
        if ch in '[{':
            depth += 1
        elif ch in ']}':
            depth = max(0, depth - 1)
        if ch == ',' and depth == 0:
            parts.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append(''.join(cur))
    out = []
    for part in parts:
        toks = part.strip().split()
        if not toks:
            return []
        if len(toks) == 1:
            out.append(toks[0])
            continue
        # `type name` (or `type * name`): drop the trailing identifier.
        out.append(' '.join(toks[:-1]))
    return out


def _repr_fix_args(gen, fname: str, args: list) -> list:
    """The last step before a runtime call is spelled: give every scalar
    argument the representation its parameter really has.

    The ladder above coerces from the type the CALLER CLAIMED in its
    `(ctype, value)` pair to the type `_KNOWN_SIGS` lists.  Both can be wrong:
    the claim (`('int64_t', v)` for a `v` declared `int`), and the table (it
    lists 606 of the ~1,070 functions the runtime headers declare, so
    `mojo_dict_set_bool`, `mojo_list_eq`, `mojo_range3` got no coercion at
    all).  GCC neither checks nor converts a call argument in a `__GIMPLE`
    function, so such an argument is passed as raw register bits: measured,
    `mojo_box_word (<int>)` in `MojoString.byte_length` and `pow (2.0, <int64_t>)`.

    So this step trusts neither.  The parameter type comes from the headers
    (`rt_sigs.RT_SIGS`, generated) and the argument's type from its
    DECLARATION (`gen.var_types`).  When the two are scalars of a different
    class or width it emits exactly the conversion C would have applied
    implicitly, as its own statement.  A pointer parameter handed a variable
    declared `int64_t` (or the reverse) gets the cast that says so.  Nothing
    else about pointers is decided here: container-kind and string
    conversions are the ladder's.

    A name the program itself defines (`gen.func_param_types`) is not a
    runtime call, whatever it is spelled like."""
    params: list[str] = rt_call.rt_param_types(fname)
    if len(params) == 0:
        return args
    if fname in gen.func_param_types:
        return args
    out: list = []
    i = 0
    while i < len(args):
        a = _as_str(args[i])
        if i < len(params):
            p = params[i]
            if p == '...':
                params = []
            else:
                d = _elem_name(gen.var_types.get(a))
                if d is not None and (rt_call.arg_needs_repr_cast(p, _as_str(d))
                                      or rt_call.arg_needs_word_cast(p, _as_str(d))):
                    t = gen._new_temp(p)
                    gen._cast_into(t, p, f"{a}")
                    a = t
        out.append(a)
        i += 1
    return out


def _emit_call(gen, ret_type: str, result_var: str, fname: str, arg_pairs: list[tuple[str, str]],
               arg_nodes: list = None) -> None:
    """Emit a function call with GIMPLE-valid argument coercions.

    arg_pairs: list of (ctype, varname) for each argument.
    For each argument, if the declared parameter type differs from the
    passed type, emit an intermediate temp with the correct cast.

    `arg_nodes` is the call site's `CallExpr.args`, POSITIONALLY aligned with
    `arg_pairs`, for the callers that have it. Optional because most of the
    ~130 `_emit_call` sites emit a runtime helper or a synthesized call with no
    `CallExpr` behind it. Its ONE reader is the string slot's coercion below:
    a lowered `int` carries no bool-ness (`_TYPE_MAP` maps `'bool'` to
    `'int'`), so `Dialog(True)` and `Dialog(1)` are the same C value and only
    the node says which one CPython would print. Alignment holds for
    `_apply_kw_keys` (one pair in, one out) and for the vararg packing (which
    only fires for a callee that declares `*args`, whose string parameter is
    never the interesting case); a `f(*xs)` spread expands AFTER this point,
    so a spread argument simply arrives with no node."""
    _deferred = getattr(gen, '_callee_deferred_asserts', None)
    if _deferred and fname in _deferred:
        raise RuntimeError(_deferred[fname])
    fname, arg_pairs = _apply_kw_keys(gen, fname, arg_pairs)
    # Rename certain C library functions to mojo_* wrappers with void* params
    fname = gen._CALL_RENAMES.get(fname, fname)
    sig = gen._KNOWN_SIGS.get(fname)
    if sig:
        param_types = sig[1]
    elif fname in gen._LIBC_SIGS:
        # Raw libc symbol (e.g. pclose): the canonical C signature wins over
        # func_param_types, which a same-named Mojo wrapper may have polluted.
        param_types = gen._LIBC_SIGS[fname][1]
    else:
        # Fall back to a same-file overloaded struct method/constructor's
        # own precomputed signature (Pass 2b-bis) for a call to a sibling
        # overload whose real definition hasn't been emitted yet — see
        # _mangled_signature_ctypes's own comment.
        param_types = gen.func_param_types.get(fname)
        # An imported function's extern can spell a parameter as the erased
        # `int64_t` while the definer's own list says `struct X *` (see the
        # import-extern block's `_decl_param_types` note), and gcc checks the
        # CALL against the DECLARATION. Narrowly: same arity, and only the
        # slots the declaration spells as a word where the definer says a
        # pointer -- a blanket preference for the declared list re-typed
        # everything (measured: 11 stdlib modules, "too many arguments").
        _decl_pts2 = getattr(gen, '_decl_param_types', None)
        if _decl_pts2 and param_types:
            _dpv = _decl_pts2.get(fname)
            if _dpv and len(_dpv) == len(param_types):
                _merged = list(param_types)
                for _di in range(len(_dpv)):
                    if (gimple_ctypes.TypeLattice.is_word(_as_str(_dpv[_di]))
                            and gimple_ctypes.TypeLattice.ends_in_star(
                                _as_str(param_types[_di]))):
                        _merged[_di] = _dpv[_di]
                param_types = _merged
        mangled_sig = gen._mangled_signature_ctypes.get(fname)
        # A `*args`-taking method's func_param_types entry starts life
        # ending in the packing sentinel '...' (registered when its body
        # is generated) but gets overwritten with the concrete real
        # signature (e.g. [..., 'MojoList *']) right after, so forward
        # declarations can match exactly (see the "Store per-overload
        # param types" comment near where mangled/param_ctypes_only is
        # built). Every OTHER call site compiled afterwards then sees the
        # concrete signature and silently skips packing, casting the
        # first loose vararg straight to MojoList* instead — found via a
        # real crash: `self._is_kw("as")` (Parser__is_kw, fire_compiler.py)
        # reinterpreted the "as" string's raw pointer bits as a MojoList*
        # and segfaulted deep in mojo_list_contains_str. The sentinel form
        # survives untouched in _mangled_signature_ctypes (Pass 2b-bis
        # registers it for every method, not just overloaded ones), so
        # prefer it here whenever func_param_types's own copy lost it.
        if mangled_sig and mangled_sig[-1] == '...' and (
                not param_types or param_types[-1] != '...'):
            param_types = mangled_sig
        if param_types is None:
            param_types = mangled_sig or []

    # If function takes *args, pack variadic args into a MojoList*
    # '...' = free function varargs (pack all args)
    # [type, '...'] = method varargs (keep leading non-varargs args, pack rest)
    # A `*args` tuple the spread binder already built (`_mark_prepacked_
    # varargs`) IS the vararg pack: the binder answers the callee's complete
    # argument list, so its tail pair passes through as the packed slot
    # instead of being wrapped into a one-element list.
    if (param_types and param_types[-1] == '...'
            and len(arg_pairs) == len(param_types)
            and ggc._is_prepacked_varargs(gen, arg_pairs[-1][1])):
        arg_pairs = list(arg_pairs[:-1]) + [('MojoList *', _as_str(arg_pairs[-1][1]))]
        param_types = list(param_types[:-1]) + ['MojoList *']
    elif param_types and param_types[-1] == '...':
        # Find how many leading args to keep (everything before the '...')
        n_fixed = len(param_types) - 1
        fixed_pairs = arg_pairs[:n_fixed]
        varargs = arg_pairs[n_fixed:]
        lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
        # A `*xs` argument contributes its ELEMENTS to the pack, not itself:
        # `_hash(*parts)` forwarding a `*parts` parameter used to hand the
        # callee a one-element list holding the caller's list.
        _nodes_ok = arg_nodes is not None and len(arg_nodes) == len(arg_pairs)
        # The per-slot kinds of every NON-spread element, in slot order:
        # `mojo_list_set_kinds` records them on the packed list so each slot
        # is described by what it holds (a `char *` prints the string, a
        # double its value) instead of by the int-vs-pointer heuristic. A
        # spread's element COUNT is not known at compile time, so when one
        # is present the row is left to the spread's own
        # `mojo_list_extend` (which appends its operand's kinds at the right
        # slot) and the surrounding scalars stay undescribed, exactly as
        # before this record existed.
        _kind_bytes = []
        _has_spread = False
        for _vi in range(len(varargs)):
            atype = _as_str(varargs[_vi][0])
            aval = _as_str(varargs[_vi][1])
            _vn = arg_nodes[n_fixed + _vi] if _nodes_ok else None
            if (isinstance(_vn, gimple_ctypes.UnaryOp) and _vn.op == '*'
                    and (gimple_ctypes.TypeLattice.is_list(atype) or gimple_ctypes.TypeLattice.is_word(atype))):
                _src = aval
                if gimple_ctypes.TypeLattice.is_word(atype):
                    _src = _as_str(gen._materialize_as_list('int64_t', aval))
                gen._rt_void('mojo_list_extend', [lst, f"{_src}"])
                _has_spread = True
                continue
            # The helper owns BOTH the stored value and its kind byte: a
            # `None`/bool literal argument is a boxed word under a kind no C
            # type carries (see `_append_vararg_element`; funcs/27).
            _kind_bytes.append(
                ggc._append_vararg_element(gen, lst, atype, aval, _vn))
        if not _has_spread:
            ggc._pack_vararg_kinds(gen, lst, ''.join(_kind_bytes))
        ggc._mark_varargs_pack(gen, lst)
        arg_pairs = fixed_pairs + [('MojoList *', lst)]
        param_types = list(param_types[:-1]) + ['MojoList *']
    elif param_types and '...' in param_types:
        # MID-LIST sentinel: `def f(a, *args, b=...)` — the packing slot is
        # not last, so trailing fixed params ride after it. Before 2026-10-25
        # (row COMPILE_FAIL_zipfile___init__, the _bootstrap_external:1396:39
        # class) this shape never packed: the coercion loop treats '...' as a
        # wildcard (no coercion, no packing) while the emitted def prototype
        # has a CONCRETE MojoList * at the slot — `passing argument 2 of
        # '_bootstrap__verbose_message' from incompatible pointer type` for
        # every call whose *args is non-empty. CPython binding: the prefix
        # binds left, the trailing fixed params bind from the tail (the
        # upstream default/kw padding has already placed keyword values at
        # their tail slots before this point), and every pair in between is
        # a loose vararg. Guarded to `len(arg_pairs) >= i + n_suffix`:
        # fewer pairs than prefix+suffix is a call the padding never
        # completed (a CPython TypeError shape), and packing it would
        # double-count the overlapping tail pairs.
        i = param_types.index('...')
        n_suffix = len(param_types) - i - 1
        if len(arg_pairs) >= i + n_suffix:
            middle = arg_pairs[i:len(arg_pairs) - n_suffix]
            suffix = arg_pairs[len(arg_pairs) - n_suffix:]
        else:
            # Fewer pairs than prefix+suffix: a call the upstream padding
            # never completed (a CPython TypeError shape — required slots
            # unfilled). Packing the overlapping tail would double-count it,
            # so just insert the (possibly empty) list at the slot and keep
            # the remaining pairs in place.
            middle = []
            suffix = arg_pairs[i:]
        if middle and all(gimple_ctypes.TypeLattice.is_list(at) for at, _ in middle):
            # Every middle pair is ALREADY a list: either
            # `_pack_vararg_trailing_params` repacked this call upstream, or
            # the padding installed its empty *args placeholder for a call
            # that passed no varargs (measured: `re.split(pat, s)` — the
            # placeholder list is the correct slot value; the pre-fix C
            # passed it through and only the missing declaration erred).
            # Re-wrapping it would double-box the pointer bits into a second
            # list — so only fix the slot's declared type and pass through.
            arg_pairs = arg_pairs[:i] + middle + suffix
            param_types = (list(param_types[:i]) + ['MojoList *']
                           + list(param_types[i + 1:]))
        else:
            lst = gen._rt_call('MojoList *', 'mojo_list_new', [])
            # Per-slot kinds as in the trailing-`'...'` arm above: the
            # middle is all NON-list pairs here (the all-list shape took the
            # pass-through branch), so the record covers every slot.
            _kind_bytes = []
            for _mi in range(len(middle)):
                _mat = _as_str(middle[_mi][0])
                _mav = _as_str(middle[_mi][1])
                _kind_bytes.append(
                    ggc._append_vararg_element(gen, lst, _mat, _mav))
            ggc._pack_vararg_kinds(gen, lst, ''.join(_kind_bytes))
            ggc._mark_varargs_pack(gen, lst)
            arg_pairs = arg_pairs[:i] + [('MojoList *', lst)] + suffix
            param_types = (list(param_types[:i]) + ['MojoList *']
                           + list(param_types[i + 1:]))

    # Buffers packed for this call, written back and freed once it is emitted.
    # Local, not on `gen`: `_emit_call` can be re-entered by a nested lowering
    # while a call is still being built, and a shared list would then write the
    # inner call's buffers back at the outer call's return.
    _pending_list_unpacks: list = []
    # The argument values bound for a TAGGED-word parameter (recorded by
    # `_box_param_call_args` for THIS call): they keep their box, the callee
    # reads them with `mojo_word_is_none`. Consumed here so a nested call
    # lowered while this one is built does not see it.
    _tagged_args = gen._tagged_call_arg_vals
    gen._tagged_call_arg_vals = set()
    coerced_args = []
    for i, _apair in enumerate(arg_pairs):
        # `_as_str` on every unpacked slot — a `(ctype, varname)` tuple boxes
        # BOTH slots to int64_t on the self-hosted path, and `ctype` here is
        # C TYPE TEXT: an erased one reaches the `f'({ptype}){aval}'` casts
        # below as the string's own heap ADDRESS, so the emitted C carried
        # `_t34 = (33394789424 *)self;` for a `(Parser *)self` receiver cast
        # — invalid, and different on every run (ASLR). Same chokepoint idea
        # as `_new_temp`/`_safe_coerce_emit`/`_declare_var`, one level up at
        # the coercion loop that feeds them.
        atype = _as_str(_apair[0])
        aval = _as_str(_apair[1])
        ptype = _as_str(param_types[i]) if i < len(param_types) else atype
        # An argument `_box_param_call_args` boxed for a TAGGED-word parameter
        # is bound for the `int64_t` slot the definition declares, whatever the
        # registered signature (recorded before the evidence that boxed the
        # slot existed) still says: coercing it to that stale `int`/`double`
        # type would narrow the box (`(int)value`, gimple_lint `arg-int-widen`).
        if aval in _tagged_args and not gimple_ctypes.TypeLattice.ends_in_star(ptype):
            ptype = 'int64_t'
        # Check if int64_t actually contains a pointer (stored in _actual_types or _global_var_types)
        actual_atype = atype
        if gimple_ctypes.TypeLattice.is_word(atype):
            if aval in gen._actual_types:
                actual_atype = gen._actual_types[aval]
            # Also check if it's a global variable that should be cast
            elif aval in gen._global_var_types:
                actual_atype = gen._global_var_types[aval]

        # Only pre-load non-slit globals like _BIN_OPS; slits are already char*.
        if aval in ('_BIN_OPS', '_GD_BIN_OPS'):
            temp = gen._new_val(atype, f'{aval}')
            aval = temp
        elif aval.startswith('_slit_'):
            # Pointer form (char *): direct load, no cast needed.
            temp = gen._new_val('char *', f'{aval}')
            aval = temp
        elif aval.startswith('"') and aval.endswith('"'):
            # Raw C string literal in GIMPLE call — convert to _slit_ variable
            slit_name = gen._str_literal_to_slit(aval)
            temp = gen._new_val('char *', f'{slit_name}')
            aval = temp
        # Every path below sees the UNWRAPPED word, except the
        # `mojo_word_cstr_value` spelling, which takes this one: it opens str
        # boxes itself and answers NULL for None, where the unwrapped None is
        # the word 0 and would be spelled "0". Skipping the unwrap for every
        # `char *` slot instead let the arms that never reach that spelling
        # pass a box's own address as the string.
        _unopened: str = aval
        if (gimple_ctypes.TypeLattice.is_word(atype)
                and (gen._word_may_be_box(aval) or gen._word_is_dyn(aval))
                and (gimple_ctypes.TypeLattice.ends_in_star(ptype)
                     or _is_pointer_view_helper(fname))):
            # `_as_dict(t[1])` / `_as_list(...)` / `_as_set(...)` / `_as_str(...)`
            # exist to put a pointer-typed STATIC view on a value the compiled
            # backend erased to int64_t -- and a slot read out of a
            # heterogeneous tuple/list is exactly such a value, handed back as
            # a BOX (`mojo_list_get_boxed`) for every non-int kind. The helper
            # body is a bare cast, so passing the box through hands the
            # CONTAINER FUNCTION the box itself: `mojo_dict_update (dst, box)`
            # walked the box's first word (MOJO_BOX_MAGIC) as a slot table and
            # SIGSEGV'd on 0x4d4a424f58310001 in `infer_return_elem_type`'s
            # `_scratch_et.update(_as_dict(_saved[1]))`, which is the first
            # thing every self-hosted compile runs
            # (the stage2 empty-dump bug (its doc was deleted with the fix)). The box has to
            # come apart before the cast; `mojo_box_int` returns a non-double
            # box's raw word (the pointer) and anything that is not a box
            # unchanged.
            # A POINTER-typed parameter is the general case of the helpers
            # above: the pointer is the box's PAYLOAD. `struct.unpack('<if',
            # buf[0])` on an untyped list parameter received the kind-'s' box
            # where the bytes object was expected, and the unpacker read the
            # box header as a MojoBytes (SIGSEGV, no output:
            # gimple_struct_mixed_reads_survive_a_function_boundary).
            # `mojo_box_word` unwraps 'p'/'s'/'l' and keeps an int/'i'/'d'
            # word, so a scalar argument still casts as it always did.
            _ub = gen._new_temp('int64_t')
            gen._rt_into(_ub, 'mojo_box_int' if _is_pointer_view_helper(fname)
                         else 'mojo_box_word', [f"{aval}"])
            aval = _ub
        if (gimple_ctypes.TypeLattice.is_double(ptype)
                and gimple_ctypes.TypeLattice.is_word(atype)
                and gen._word_may_be_box(aval)
                and not rt_call.is_runtime_function(_as_str(fname))):
            # A boxed word handed to a `double` parameter (`math.sqrt(d.get(k))`):
            # the generic unbox below returns the box's BITS, not the double.
            # `mojo_box_double` reads a 'd' box's value and casts anything else.
            _db = gen._new_temp('double')
            gen._rt_into(_db, 'mojo_box_double', [f"{aval}"])
            aval = _db
            atype = 'double'
        if (gimple_ctypes.TypeLattice.is_word(atype) and gen._word_may_be_box(aval)
                and not _is_pointer_view_helper(fname)
                and not rt_call.is_runtime_function(_as_str(fname))
                and aval not in _tagged_args
                and not _keep_tagged_arg(gen, _as_str(fname), i, aval)
                and not _as_str(fname).startswith('__mojo_tuple_box_')):
            # A slot read out of a kind-mixed tuple/list arrives as a BOX, and a
            # `None` slot is the shared kind-'n' box. A USER function's
            # parameter has no None word: it is `0` (the same word a `None`
            # literal argument passes), and the callee's `ptype is None` /
            # `x or default` tests read it that way. Handing the box through
            # made `fn(name, None)` look like an annotation to `_param_ctype`
            # (the box is non-zero) and crashed the self-hosted compiler in
            # `strdup`. Every other kind of box is passed as it was; runtime
            # helpers (`mojo_*`) are box-aware and keep the box.
            _un = gen._new_temp('int64_t')
            # A slot read out of a kind-mixed tuple/list by `_tuple_elem_value`
            # is flagged in `_keep_none_unbox_vals`: its None/True/False slots
            # are the only spelling that reprs as CPython's `None`/`True`/
            # `False`, and a direct literal argument already reaches the callee
            # as that box (`box_word_value`). Flattening it here made
            # `f(*(None, False))` print `0 0` where `f(None, False)` prints
            # `None False`; every other kind still flattens as before.
            _unbox_fn = ('mojo_unbox_keep_none_bool'
                         if aval in getattr(gen, '_keep_none_unbox_vals', ())
                         else 'mojo_unbox_plain')
            gen._rt_into(_un, _unbox_fn, [f"{aval}"])
            aval = _un
        if ptype == atype or ptype == '...':
            # Skip coercion only if C types match exactly
            coerced_args.append(aval)
        elif ptype == actual_atype and atype != ptype:
            # Semantic types match but C types differ (e.g., int64_t → MojoList *)
            # Still need to cast the underlying C type
            ip3 = gen._new_temp('int64_t')
            pp = gen._new_temp(ptype)
            aval_local = gen._ensure_local('int64_t', aval)
            gen._copy(ip3, aval_local)
            gen._cast_into(pp, ptype, ip3)
            coerced_args.append(pp)
        elif gimple_ctypes.TypeLattice.is_voidp(ptype) and gimple_ctypes.TypeLattice.is_int_word_or_bool(actual_atype):
            ip = gen._new_temp('int64_t')
            vp = gen._new_temp('void *')
            if gimple_ctypes.TypeLattice.is_word(actual_atype):
                # GIMPLE: can't cast a global int64_t to int64_t (redundant cast fails)
                # Just load the value into a local temp directly
                aval_local = gen._ensure_local('int64_t', aval)
                gen._copy(f"{ip}", aval_local)
            else:
                gen._cast_into(ip, 'int64_t', f"{aval}")
            gen._cast_into(vp, 'void *', ip)
            coerced_args.append(vp)
        elif gimple_ctypes.TypeLattice.is_voidp(ptype) and gimple_ctypes.TypeLattice.ends_in_star(actual_atype):
            vp = gen._cast('void *', f"{aval}")
            coerced_args.append(vp)
        elif gimple_ctypes.TypeLattice.is_word(ptype) and ((gimple_ctypes.TypeLattice.is_c_int(actual_atype) or gimple_ctypes.TypeLattice.is_cstr(actual_atype) or gimple_ctypes.TypeLattice.is_bool(actual_atype) or gimple_ctypes.TypeLattice.is_voidp(actual_atype)) or gimple_ctypes.TypeLattice.ends_in_star(actual_atype)):
            ct = gen._new_temp('int64_t')
            if gimple_ctypes.TypeLattice.is_cstr(atype):
                aval_local = gen._ensure_local('char *', aval)
                ip2 = gen._cast('void *', aval_local)
                gen._cast_into(ct, 'int64_t', ip2)
            elif gimple_ctypes.TypeLattice.is_voidp(atype):
                aval_local = gen._ensure_local('void *', aval)
                gen._cast_into(ct, 'int64_t', aval_local)
            elif gimple_ctypes.TypeLattice.ends_in_star(atype):
                # Any struct pointer → void * → int64_t
                aval_local = gen._ensure_local(atype, aval)
                vp = gen._cast('void *', aval_local)
                gen._cast_into(ct, 'int64_t', vp)
            else:
                gen._cast_into(ct, 'int64_t', f"{aval}")
            coerced_args.append(ct)
        elif gimple_ctypes.TypeLattice.is_cstr(ptype) and (gimple_ctypes.TypeLattice.is_number_scalar(atype) or gimple_ctypes.TypeLattice.is_char(atype)):
            # A raw single char whose DECLARED type was widened to
            # int64_t (joining another assignment site in the same
            # function — e.g. `qch = stmt[i]` in fire_compiler.py's own
            # `_process_nested_tstrings`) still has its real type
            # tracked in _actual_types (actual_atype, resolved just
            # above) even though the bare `atype` check below can't see
            # it. Checking only `atype == 'char'` missed that case
            # entirely and fell to the `else` branch's raw void*
            # pointer-reinterpretation of the char's numeric byte value
            # — passing e.g. `(char *)0x22` (a garbage address built
            # from `"`'s ASCII code) to `_find_tstring_closing_quote`'s
            # `quote_ch: str` parameter, which then could never actually
            # match a real quote character, so `close` always came back
            # -1 and the caller silently fell through to its "no t/f-
            # string found" fallback. Confirmed via a from-scratch
            # instrumented stage1.ci build: `_find_tstring_closing_
            # quote_7a972f (stmt, i, _t42)`'s `_t42` was exactly this
            # `(char *)(void *)qch` cast, not a real 1-char string.
            if gimple_ctypes.TypeLattice.is_char(atype) or gimple_ctypes.TypeLattice.is_char(actual_atype):
                # `aval` itself is still C-declared as whatever `atype`
                # says (int64_t when widened) even though it's really a
                # char — cast it to a real `char` lvalue first so the
                # mojo_char_to_str call below isn't passing an int64_t
                # variable where GIMPLE expects an exact `char` match.
                cv = aval if gimple_ctypes.TypeLattice.is_char(atype) else gen._cast('char', f"{aval}")
                sv = gen._call_expr('char *', 'mojo_char_to_str', [('char', cv)])
                coerced_args.append(sv)
            else:
                # A value of UNKNOWN provenance where a `char *` is expected.
                # Two situations reach here and they need opposite answers,
                # and they are NOT statically separable in general:
                #
                #   * a genuine SCALAR. Python's answer is `str(value)`, and
                #     that is also the only answer that is not a wild pointer:
                #     the raw `(char *)bits` cast this branch replaces
                #     reinterpreted the integer as an address, so
                #     `class D: __init__(self, w: str)` called as `D(5)`
                #     stored address 5 in a `char *` field and the first
                #     `mojo_print` of it walked to it and SIGSEGV'd — while
                #     `D(2.5)` did not even compile ("cannot convert to a
                #     pointer type"). The comment above this branch already
                #     makes exactly this argument for a `char`; an `int` is
                #     the same case with a wider byte value.
                #   * an int64_t slot legitimately holding a string HANDLE —
                #     a lambda parameter, an erased dict value, a getattr
                #     result, a boxed tuple-loop var. All of them arrive here
                #     with their pointer bits and nothing recorded, and that
                #     by-value handle pass-through is load-bearing for the
                #     self-host's own compilation.
                #
                # The discriminator is "can this value BE a pointer at all?",
                # which has three independent answers and all three are
                # needed: `_int_word_vals` holds the values whose PROVENANCE
                # is known to be non-pointer (an integer LITERAL, at any
                # magnitude — `_lower_IntLiteral` is the only thing that adds
                # to it); a `double`/`_Bool` argument cannot be one whatever
                # its provenance, since its bits are an IEEE-754 double or a
                # 0/1 flag; and `is_python_bool_expr` is the ONE shared
                # predicate for "this expression is a Python bool", which a
                # pointer never is. Without them the answer was taken from
                # `_actual_types`, which records only what THIS function saw
                # type-erased: `sorted(["ccc", "a", "bb"], key=lambda s:
                # k3(s))` has no such record for the lambda's `s`, so the
                # key became `mojo_str_from_int(s)` — the DECIMAL of the
                # string's own address — `mojo_sorted_by_keys` compared those
                # correctly as strings, and the sort came out in heap order,
                # exit 0. With the gate, only a value that cannot be a
                # pointer is stringified. (This is strictly wider than the
                # `_int_word_vals`-only gate, which is what let `Dialog(2.5)`
                # print `2` and `Dialog(True)` print `1`.)
                #
                # The ambiguous case goes to `mojo_word_cstr_value`, the
                # model's OWN answer to this question — it is what
                # `_char_to_cstr` already routes every other
                # int64_t-used-where-a-string-is-needed through — and it is
                # safe in BOTH directions rather than right in only one: a
                # real boxed `char *` comes back as the very same address
                # (the cast's own result), and a genuine integer comes back
                # as its decimal, which is what CPython prints. So it is also
                # the right answer for the unprovable integer, which is why
                # the gate is about SOUNDNESS of the two arms rather than
                # about picking a winner. It is NOT `mojo_cstr_or_int_str`
                # (the display spelling): that one hands a BYTES word back as
                # its quoted repr, which corrupts a VALUE the callee then
                # dispatches on — `glob.glob(b'*.py', root_dir=b'...')`
                # reached `iglob` with the 7-character string `b'*.py'` and
                # fnmatch'd the literal `b'` prefix, printing [] instead of
                # [b'a.py'] (bugs/SUITE_globcompiled). `mojo_word_cstr_value`
                # passes a str or a registered bytes object through as the
                # word itself and spells only a genuine integer.
                #
                # Deliberately NOT registered with `_cstr_key_src`, so the
                # `mojo_cstr_or_int_release` protocol does not reclaim it:
                # the callee may STORE the pointer (`self.widgetName =
                # widgetName`), and releasing a string the value kept is a
                # use-after-free. The provable arm goes through
                # `_stringify_value`, whose integer half keeps its one block
                # — this runtime's documented no-free model for a kept string
                # (`mojo_str_from_int`'s own comment).
                #
                # `_stringify_value` is the chokepoint for "stringify this
                # typed value" and is what `str()`, f-strings and `%s` all go
                # through, so the provable arm reuses it rather than adding a
                # fourth spelling. It is what makes `Dialog(5)` print `5`
                # rather than segfault, and a refusal would have diverged
                # from CPython besides.
                _anode = None
                if arg_nodes is not None and i < len(arg_nodes):
                    _anode = arg_nodes[i]
                if _anode is not None and gen._is_none_literal(_anode):
                    # A literal `None` argument is the NULL pointer, not an integer to be
                    # spelled: `mojo_word_cstr_value(0)` is the one-character string "0",
                    # which made the callee's `x is None` / `x == None` False and
                    # `return x` print `'0'` where CPython prints `None`.
                    _nl = gen._ensure_local('int64_t', aval) if gimple_ctypes.TypeLattice.is_word(atype) else gen._cast('int64_t', f"{aval}")
                    coerced_args.append(gen._cast('char *', f"{_nl}"))
                    continue
                if aval in _tagged_args:
                    # A TAGGED argument: `_box_param_call_args` boxed this
                    # value by kind for a box-holding (tagged-word) parameter,
                    # whose definition slot is the `int64_t` word whatever
                    # this registered `char *` signature still says (the
                    # override at the top of this loop already forces the
                    # word for non-pointer slots; `char *` slipped past it
                    # because it ends in `*`). Spelling the box through
                    # `mojo_word_cstr_value` answers the DISPLAY text of the
                    # box -- a None box became the heap string "None" -- so
                    # the callee's dict-key word for the same value, which
                    # `mojo_dict_key_word` spells as the None-key sentinel,
                    # missed the entry the store wrote under the str key
                    # "None": argparse's `register('action', None,
                    # _StoreAction)` vs `_registry_get('action', None, ...)`
                    # (`ValueError: unknown action 0` in `add_argument`).
                    # The box's bits ARE the word the callee's slot holds:
                    # pass them through by cast, exactly as the literal-None
                    # arm above does, and let the runtime classify by kind
                    # (a str box's payload text, the None sentinel, an int
                    # box's decimal -- the same answers every read of the
                    # word gives). The `char *` spelling of the pair is only
                    # the stale table's; the call's argument bits are what
                    # the definition reads.
                    _tw = gen._ensure_local('int64_t', aval) if gimple_ctypes.TypeLattice.is_word(atype) else gen._cast('int64_t', f"{aval}")
                    coerced_args.append(gen._cast('char *', f"{_tw}"))
                    continue
                _provable = (
                    (gimple_ctypes.TypeLattice.is_bool(actual_atype) or gimple_ctypes.TypeLattice.is_double(actual_atype) or gimple_ctypes.TypeLattice.is_c_float(actual_atype))
                    or gen._word_is_int_word(aval)
                    or (_anode is not None
                        and gimple_exprtypes.is_python_bool_expr(gen, _anode)))
                if _provable:
                    coerced_args.append(
                        gen._stringify_value(actual_atype, aval, _anode))
                else:
                    # `_unopened`, not the unwrapped `aval` (see above): the
                    # None box must reach the spelling as a box (`f(x=None)`
                    # forwarding `x` to a `str` parameter).
                    if gimple_ctypes.TypeLattice.is_word(actual_atype):
                        _iv = _unopened
                    else:
                        _iv = (aval if gimple_ctypes.TypeLattice.is_word(atype)
                               else gen._cast('int64_t', f"{aval}"))
                    if (isinstance(_anode, gimple_ctypes.IdentExpr)
                            and gimple_ctypes.TypeLattice.is_word(atype)):
                        from mojo.backend_gimple import emit_exprs as _gex_nb
                        if _as_str(_anode.name) in _gex_nb.none_bound_locals(gen):
                            # `q = None` then `a, q = f()`: the unboxed local
                            # holds None as the word 0, which would be spelled
                            # "0". Say None so it arrives as NULL.
                            _iv = gen._call_expr('int64_t', 'mojo_box_none_if_null',
                                                 [('int64_t', _iv)])
                    coerced_args.append(gen._call_expr(
                        'char *', 'mojo_word_cstr_value', [('int64_t', _iv)]))

        elif gimple_ctypes.TypeLattice.ends_in_star(ptype) and (gimple_ctypes.TypeLattice.is_int_word(actual_atype) or gimple_ctypes.TypeLattice.is_word(atype)):
            # Parameter expects a pointer; the lowered argument is a plain
            # scalar-typed value. TWO unrelated situations reach this one
            # branch, and they need OPPOSITE handling (BUG-2026-016,
            # box.3d/game):
            #
            # (1) The argument names a real, declared local/temp of THIS
            #     function holding a genuine VALUE (e.g.
            #     `hopper_get_input(h, hin_id, hin_count)` where
            #     `hin_id: UInt64 = 0`): the old code reinterpreted the
            #     value's bits as a pointer (`(uint64_t *)_t2` from the
            #     value 0 -> NULL) and the callee's first store through it
            #     segfaulted. Auto-materialize the argument's ADDRESS
            #     instead (the bug report's option (a)): pass `&hin_id`
            #     so the callee's writes through the out-param land in
            #     the caller's own variable -- true aliasing/write-back,
            #     which is exactly what an out-parameter call means. A
            #     non-lvalue argument (call result temp, expression)
            #     gets the same treatment harmlessly: its temp is
            #     addressable memory, so the callee writes into a
            #     discarded temporary instead of crashing ("an
            #     addressable temporary", per the same report).
            # (2) The argument is an OPAQUE HANDLE boxed in an int64_t
            #     that genuinely must be passed through by value -- the
            #     convention this branch was written for (its comment
            #     cites globals). Those keep today's cast-through
            #     behavior unchanged: handles tracked by _actual_types,
            #     anything living in a global (_global_var_types -- the
            #     cited case, and the one place "int64_t holding a real
            #     FFI pointer" is common), any name we can't positively
            #     identify as a declared local, AND every parameter whose
            #     C type isn't pointer-to-numeric-scalar. That last
            #     exclusion is load-bearing: `char *` parameters are
            #     overwhelmingly STRING parameters in this dialect, and an
            #     int64_t-typed local holding a string handle passed to
            #     one must keep the by-value handle pass-through
            #     (confirmed via make check-selfhost: auto-addressing
            #     those regressed fire.py's own self-compilation with
            #     dozens of GIMPLE errors). Pointer-to-numeric-scalar
            #     (`*UInt64` -> 'uint64_t *', `*Int64` -> 'int64_t *',
            #     ...) is exactly the raw-pointer OUT-parameter spelling
            #     this dialect's FFI/helper surface uses (_mojo_type's
            #     own `*T` mapping), and the only shape BUG-2026-016
            #     reported.
            if (gen._scalar_arg_is_addressable_local(aval)
                    and gimple_ctypes._elem_type(ptype) in gimple_ctypes._PTR_OUT_PARAM_SCALAR_ELEMS
                    and aval in getattr(gen, '_scalar_annotated_locals', ())):
                _ap = gen._new_val(f'{atype} *', f'&{aval}')
                pp = gen._new_temp(ptype)
                gen._cast_into(pp, ptype, _ap)
                coerced_args.append(pp)
            else:
                # If parameter expects pointer and we have int/int64_t, cast through void*
                # This handles cases where int64_t is an opaque pointer (e.g., from globals)
                ip3 = gen._new_temp('int64_t')
                pp = gen._new_temp(ptype)
                if gimple_ctypes.TypeLattice.is_word(actual_atype) or gimple_ctypes.TypeLattice.is_word(atype):
                    # GIMPLE: can't redundantly cast int64_t to int64_t when source is global
                    aval_local = gen._ensure_local('int64_t', aval)
                    gen._copy(ip3, aval_local)
                else:
                    gen._cast_into(ip3, 'int64_t', f"{aval}")
                gen._cast_into(pp, ptype, ip3)
                coerced_args.append(pp)
        elif gimple_ctypes.TypeLattice.is_word(ptype) and gimple_ctypes.TypeLattice.ends_in_star(atype):
            # pointer passed where int64_t expected — cast via int64_t
            ip = gen._cast('int64_t', f"{aval}")
            coerced_args.append(ip)
        elif gimple_ctypes.TypeLattice.is_c_int(ptype) and (gimple_ctypes.TypeLattice.is_word(atype) or gimple_ctypes.TypeLattice.is_bool(atype)):
            ct = gen._cast('int', f"{aval}")
            coerced_args.append(ct)
        elif gimple_ctypes.TypeLattice.is_c_int(ptype) and gimple_ctypes.TypeLattice.ends_in_star(atype):
            # char*/pointer passed where int expected — convert via int64_t
            ip = gen._new_temp('int64_t')
            it = gen._new_temp('int')
            gen._cast_into(ip, 'int64_t', f"{aval}")
            gen._cast_into(it, 'int', ip)
            coerced_args.append(it)
        elif gimple_ctypes.TypeLattice.ends_in_star(ptype) and gimple_ctypes.TypeLattice.is_c_int(atype):
            # int passed where pointer expected — convert via int64_t
            ip = gen._new_temp('int64_t')
            pp = gen._new_temp(ptype)
            if (gimple_ctypes.TypeLattice.is_word(atype)
                    and (gen._word_may_be_box(aval) or gen._word_is_dyn(aval))):
                # A word of UNKNOWN KIND may be a TAGGED box, and the pointer
                # the callee wants is the box's PAYLOAD. `struct.unpack('<if',
                # buf[0])` on an untyped list parameter passed the kind-'s'
                # box as the MojoBytes argument, and the unpacker read the
                # box header as a bytes object (SIGSEGV, no output:
                # gimple_struct_mixed_reads_survive_a_function_boundary).
                # `mojo_box_word` unwraps 'p'/'s'/'l' and keeps an
                # int/'i'/'d' word, which then casts exactly as before.
                gen._rt_into(ip, 'mojo_box_word', [f"{aval}"])
            else:
                gen._cast_into(ip, 'int64_t', f"{aval}")
            gen._cast_into(pp, ptype, ip)
            coerced_args.append(pp)
        elif gimple_ctypes.TypeLattice.is_cstr(ptype) and gimple_ctypes.TypeLattice.is_voidp(atype):
            # void* to char* conversion
            cp = gen._cast('char *', f"{aval}")
            coerced_args.append(cp)
        elif gimple_ctypes.TypeLattice.is_voidp(ptype) and gimple_ctypes.TypeLattice.is_cstr(atype):
            # char* to void* conversion
            vp = gen._cast('void *', f"{aval}")
            coerced_args.append(vp)
        elif gimple_ctypes.TypeLattice.is_span(ptype) and gimple_ctypes.TypeLattice.is_cstr(actual_atype):
            # A String (or string literal) passed to a StringSlice parameter. A Span is the fat pointer
            # {_data, _len} the callee reads, so the argument must be WRAPPED in one: casting the bare
            # char * to Span * handed the callee the character bytes as a Span header and it read `x->_data`
            # from them (2026-10-28, gs3.mojo: EXC_BAD_ACCESS at the callee's first field read; real Mojo
            # prints the value). The String is NUL-terminated, so its byte length is mojo_strlen.
            gen._struct_allocs_needed.add('Span')
            _sp = gen._new_temp('Span *')
            gen._rt_into(_sp, '_alloc_Span', [])
            build.assign(gen, f'{_sp}->_data', f'{aval}')
            gen._rt_into(f'{_sp}->_len', 'mojo_strlen', [f"{aval}"])
            coerced_args.append(_sp)
        elif gimple_ctypes.TypeLattice.ends_in_star(ptype) and gimple_ctypes.TypeLattice.is_cstr(atype):
            # char* passed where other pointer type expected
            ip = gen._new_temp('int64_t')
            pp = gen._new_temp(ptype)
            gen._cast_into(ip, 'int64_t', f"{aval}")
            gen._cast_into(pp, ptype, ip)
            coerced_args.append(pp)
        elif gimple_ctypes.TypeLattice.is_module_loader(ptype) and gimple_ctypes.TypeLattice.is_int_word(atype):
            # Handle ModuleLoader* type coercions
            ip = gen._new_temp('int64_t')
            pp = gen._new_temp('ModuleLoader *')
            gen._cast_into(ip, 'int64_t', f"{aval}")
            gen._cast_into(pp, 'ModuleLoader *', ip)
            coerced_args.append(pp)
        elif (gimple_ctypes.TypeLattice.is_list(actual_atype) and gimple_ctypes.TypeLattice.ends_in_star(ptype)
                and ptype[:-2] in _LIST_MARSHAL_ELEMS):
            # A BOXED LIST where the callee declared a scalar-element pointer.
            #
            # This must never be a cast, and the branch below would make it one.
            # `MojoList` is a struct whose first field is a data pointer, so
            # `(float *)l` points at the struct HEADER and the callee reads
            # data/len/cap/the inline buffer as the array's contents. It
            # compiles, links, runs, and returns garbage at exit 0 -- measured
            # on `sumf([1.0, 2.0, 3.0], 3)`: the interpreter says 6.0, the
            # compiled path says 2.45e+26.
            #
            # So the list is packed into a real contiguous buffer, the call
            # runs against that, and the buffer is written back into the list
            # and freed afterwards. The write-back covers EVERY list-typed
            # pointer argument, not just the ones the callee writes: a
            # `T *` parameter does not say whether it is read-only, skipping a
            # write-back that was needed loses the result, and writing back an
            # argument the callee did not touch restores the values it already
            # held. Data loss is the worse of the two failures.
            #
            # `-1` for the count means "the whole list": the general call path
            # has no length argument, and the list's own length is the only
            # thing that can size the buffer. It cannot change during the call
            # -- the callee is handed a plain buffer and has no route back to
            # the list -- so the unpack side clamps to the same count.
            _elem = ptype[:-2]
            gen._list_marshalling_needed.add(_elem)
            _mb = gen._new_temp(f'{_elem} *')
            build.assign(gen, f'{_mb}', f'{_list_pack_name(_elem)}({aval}, -1)')
            coerced_args.append(_mb)
            _pending_list_unpacks.append((aval, _mb, _elem))
        elif gimple_ctypes.TypeLattice.ends_in_star(ptype) and gimple_ctypes.TypeLattice.ends_in_star(atype) and ptype != atype:
            # Two different pointer types (e.g. MojoList * where MojoDict * is
            # declared, or a struct ptr vs Span *): cast via a temp rather than
            # forwarding an un-typed mismatched pointer (review finding #5).
            #
            # A CAST, though, only converts between two pointer SPELLINGS of
            # one representation. `MojoDict *` / `MojoList *` / `MojoSet *` /
            # `MojoBytes *` are four DISTINCT runtime structs with four
            # different slot layouts (DESIGN.html R2), so casting between
            # them reinterprets one struct's memory as another's and the
            # callee reads a `len` that is really a capacity. `_sce_simple_emit`
            # refuses exactly this pair for that reason — but this branch
            # SHADOWED it, because `ptype.endswith(' *')` matches before the
            # arm below that would have routed through `_safe_coerce_emit`.
            # Real, minimal: `probe(box)` with `box` inferred `MojoList *` at
            # one call site and handed a `set` at another emitted
            # `pp = (MojoList *)s;`, and `for x in box` then read
            # `mojo_list_len`/`mojo_list_get_int` out of a `MojoSet` —
            # printing `0` for a set holding `10` and `20`, with no
            # diagnostic and reads past the set's own slot array.
            #
            # Where a real conversion exists, use it. Where none does, the
            # raw cast is KEPT rather than refused, and that is deliberate:
            # refusing makes the self-host build red (two closure modules
            # drop out and 738 gcc errors follow) without making anything
            # true, because both of those modules are parameter-type
            # INFERENCE disagreements rather than type-confused programs.
            # The inference is `mojo/middle/infra_infer.py`, not this file's
            # to fix; see the INTERFACE REQUEST
            # `bugs/INTERFACE_REQUEST_1_to_middle_infra_infer.md` for both
            # sites and for what to delete here once it lands.
            _cv = _convert_container_kind(gen, ptype, atype, aval)
            coerced_args.append(_cv if _cv is not None
                                else gen._cast(ptype, f"{aval}"))
        elif ptype and ptype != atype:
            ct = gen._new_temp(ptype)
            gen._safe_coerce_emit(atype, ptype, aval, ct)
            coerced_args.append(ct)
        else:
            coerced_args.append(aval)
    coerced_args = _repr_fix_args(gen, fname, coerced_args)
    # For imported functions with known C signatures, use the declared return type
    # to avoid "invalid conversion in gimple call" when the caller guessed wrong.
    # Priority: _LIBC_DECLARED _KNOWN_SIGS (C stdlib) > imported_symbols > func_return_types.
    # _KNOWN_SIGS for C stdlib must win because a Mojo fn can shadow a C name (e.g. atan2).
    # But _KNOWN_SIGS may contain stale struct-method entries; only trust it for _LIBC_DECLARED.
    imported_ret = None
    in_libc_known = fname in gen._LIBC_DECLARED and fname in gen._KNOWN_SIGS
    # A C library symbol's real signature is authoritative; a same-named Mojo
    # wrapper (e.g. `def dlopen(...) -> _CPointer` → int64_t) must not override
    # the caller's C return type. Otherwise the void*-returning libc dlopen gets
    # assigned into an int64_t call temp (int-from-pointer error).
    is_libc = fname in gen._LIBC_DECLARED
    if in_libc_known:
        sig_ret = gen._KNOWN_SIGS[fname][0]
        if sig_ret != ret_type:
            imported_ret = sig_ret
    if (not imported_ret and not is_libc
            and fname not in gimple_codegen._SELFHOST_HARDCODED_FUNCS):
        # ...but NOT over a self-host PINNED signature. `imported_symbols` is
        # built from `module_loader`'s TEXT SCAN of the defining module, so
        # for an UNANNOTATED `def` its `c_return_type` is the scanner's `int`
        # default rather than an observation — and `_local_sibling_module_exports`
        # deliberately skips exactly those (it can only refine a return type
        # it can read off the source). `_SELFHOST_SIGS` is the pinned
        # authority for the names it lists, `ret_type` above already came from
        # it (`_lower_named_call` seeds from the same table), and letting the
        # weaker guess win here is what emitted an `int64_t` call temp for a
        # `MojoDict *`-returning function and left the assignment's own
        # coercion as the only correctly-typed statement:
        #
        #     int64_t _t4980;
        #     _t4980 = _compute_exc_descendants (all_struct_defs);
        #     _t4981 = (int64_t)_t4980;
        #     _t4979 = (MojoDict *)_t4981;
        #
        # — a hard "assignment to 'int64_t' from 'MojoDict *'" against a
        # definition the same table declares `MojoDict *`. Same rule
        # `_lower_named_call` applies to `ret_type` itself a few hundred lines
        # up (emit_calls.py's `_SELFHOST_FUNC_RETURN_TYPES` fallback).
        imported_ret = (gen.imported_symbols.get(fname) or {}).get('c_return_type')
    # Also check func_return_types (Mojo function return types) for same mismatch,
    # but skip if fname is a known C stdlib function (to avoid Mojo shadow overriding).
    if not imported_ret and not in_libc_known and not is_libc and fname in gen.func_return_types:
        fn_ret = gen.func_return_types[fname]
        # Never coerce a used value through a 'void' call temp (would emit an
        # illegal `void t; t = f();`). A 'void' entry here is a shadow — e.g. a
        # Mojo wrapper that shares a name with a value-returning libc symbol
        # reached via external_call — so the caller's explicit ret_type wins.
        if fn_ret != ret_type and not gimple_ctypes.TypeLattice.is_void(fn_ret):
            # A GENERATOR entry is a representational claim, not a signature:
            # the handle travels as one `int64_t` word (`mojo_gen_note_a3`
            # returns it), and a method that merely RETURNS a generator call
            # is emitted `int64_t m(...)`. A caller that already emits that
            # call into a WORD must not have it re-emitted into a
            # `MojoGenerator *` temp — that is `MojoGenerator * _t14; _t14 =
            # info_X__render_item(...)`, an implicit int-to-pointer conversion
            # gcc refuses ("invalid conversion in gimple call"; 74 of them in
            # the c-analyzer `info.py` chain). The other direction is kept:
            # a caller asking for the pointer over a word-typed entry still
            # gets the word call and the coercion.
            if not (gimple_ctypes.TypeLattice.is_generator(_as_str(fn_ret))
                    and gimple_ctypes.TypeLattice.is_int_word(_as_str(ret_type))):
                imported_ret = fn_ret
    if result_var and imported_ret and imported_ret != ret_type:
        call_tmp = gen._new_temp(imported_ret)
        note_call_result(gen, _as_str(call_tmp), fname)
        build.call_into(gen, call_tmp, fname, coerced_args)
        gen._safe_coerce_emit(imported_ret, ret_type, call_tmp, result_var)
    elif result_var:
        note_call_result(gen, _as_str(result_var).strip(), fname)
        build.call_into(gen, result_var, fname, coerced_args)
    else:
        build.call_void(gen, fname, coerced_args)
    # H1 (stage 5c): an IMPORTED method whose defining unit decided its
    # return slot is a MIXED field (`return self.v`, a scalar beside None)
    # returns the shared None box, but this TU only knows `int64_t`. Record
    # the fact the callee's decision established — a box-holding word, never
    # a float box — rather than a generic "dyn": the mixed-field mark is what
    # the None identity/equality compare reads (`mojo_word_is_none`), and it
    # keeps arithmetic on the word (the field is int/str/bool or None, so
    # the float kind-select does not apply). The symbol set is built by the
    # imported-struct-method loop in `module_gen`
    # (`_imported_mixed_ret_syms`).
    if (result_var
            and gimple_ctypes.TypeLattice.is_int_word(_as_str(ret_type))
            and _as_str(fname) in (getattr(gen, '_imported_mixed_ret_syms', None) or ())):
        gen._word_mark_mixed_field(result_var)
    # H2: an imported method whose defining unit published a REFS-ONLY return
    # (`ret_class == 'refs'`): the word is a reference or the bare 0 that means
    # None (rule 1), so print/str spell it by the runtime's word-or-None rule.
    if (result_var
            and gimple_ctypes.TypeLattice.is_int_word(_as_str(ret_type))
            and _as_str(fname) in (getattr(gen, '_imported_refs_ret_syms', None) or ())):
        gen._word_mark_refs_none(result_var)
    # What a list from another Python file holds is a run-time fact: its own kinds row says
    # which slots are floats. `x[0]` read one as an integer word.
    if (result_var and gimple_ctypes.TypeLattice.is_list(_as_str(ret_type))
            and attr_dispatch_boxes_floats(gen) and _cross_module.returns_from_typed_file(fname)):
        gen._word_mark_slot_kinds(_as_str(result_var).strip())
    for _lv, _bv, _le in _pending_list_unpacks:
        build.if_block(gen, _bv)
        build.call_void(gen, _list_unpack_name(_le), [_lv, _bv, '-1'], True, 4)
        build.call_void(gen, 'free', [_bv], False, 4)
        build.end_block(gen)
    _release_transient_cstr_args(gen, arg_pairs, fname)


def _emit_str_cat(gen, lv: str, rv: str, free_left: bool = False, free_right: bool = False) -> str:
    """`mojo_str_cat(lv, rv)` -> a fresh heap string temp, freeing the operands
    that the CALLER has proven are temporaries nobody else can reference.

    `mojo_str_cat` always copies, so an operand that was itself a
    concatenation result (`a + b + c`, an f-string's running accumulator) or a
    conversion temp (`String + Int` -> `mojo_str_from_int`) is dead the moment
    the outer cat returns. Freeing it there is the whole ownership rule for
    these temporaries: the lowering that created it is the only thing that
    ever names it, so it is also the thing that frees it. An operand that
    might be a variable read, a literal, a field or a call result of unknown
    ownership must NOT be passed as `free_*` (see the two `_is_fresh_operand`
    call sites). The result is registered fresh so a parent cat can free it in
    turn.
    """
    t = gen._call_expr('char *', 'mojo_str_cat', [('char *', lv), ('char *', rv)])
    if free_left:
        gen._emit_call('void', '', 'free', [('char *', lv)])
        gen._fresh_vals.discard(lv)
    if free_right:
        gen._emit_call('void', '', 'free', [('char *', rv)])
        gen._fresh_vals.discard(rv)
    gen._fresh_str_tmps.add(t)
    return t


def str_accumulator_value(gen, v: str) -> str:
    """A heap copy of `v` that the accumulator owns (`mojo_str_own`): the value
    an owned string accumulator's declaration starts from, and the value of a
    reassignment whose new value is not already a fresh temp."""
    return gen._call_expr('char *', 'mojo_str_own', [('char *', v)])


def str_accumulator_store(gen, target, vtype: str, v: str) -> str:
    """A reassignment of an owned string accumulator (`analyze_str_accumulators`:
    its declaration already gave it a heap value). Returns the value to store.

    The value it replaces is freed AFTER the new one is computed and BEFORE the
    store, so `out = out + ch` reads `out` through the cat and then releases
    it. A new value that is not a fresh temp is copied first, so the value
    freed here can never be the value the store keeps. A non-`char *` store
    frees nothing (it leaks the old value, the safe direction)."""
    if not gimple_ctypes.TypeLattice.is_cstr(vtype):
        return v
    if v not in gen._fresh_str_tmps:
        v = str_accumulator_value(gen, v)
    _ot, old = gen.lower_expr(target)
    gen._emit_call('void', '', 'free', [('char *', old)])
    return v


def _is_fresh_operand(gen, node, val: str) -> bool:
    """True iff `val` is the value of operand expression `node` AND it is a
    concatenation result `_emit_str_cat` built for exactly that expression.
    Both halves are required: the syntactic check (`node` is itself a `+`)
    stops an identifier/field read that merely *aliases* a fresh temp (`s = a
    + b` then `s + c`: the operand node is an IdentExpr) from being freed
    out from under the variable."""
    if val in gen._fresh_str_tmps:
        return isinstance(node, gimple_ctypes.BinaryOp) and node.op == '+'
    # A fresh string that did not come from a `+` of this function's own cat
    # (`String(i)`, a slice, an f-string): still a value a fresh-producing
    # runtime call created that no consumer has claimed, from an expression that
    # can only have produced it (never an identifier).
    return is_fresh_container_operand(gen, node, val)


# Dict runtime functions that have a `_kw` twin taking the key as a raw word.
_KW_DICT_FNS = frozenset([
    'mojo_dict_get_int', 'mojo_dict_get_double', 'mojo_dict_get_str',
    'mojo_dict_set_int', 'mojo_dict_set_double', 'mojo_dict_set_str',
    'mojo_dict_contains', 'mojo_dict_pop_int', 'mojo_dict_pop_str',
    'mojo_dict_pop_double', 'mojo_dict_setdefault_int',
    'mojo_dict_setdefault_str',
    # The BOXED read. It is the one dict read that keeps a slot's own kind
    # (`_dict_slot_boxed`: a bool stays a boxed bool, a None stays None), so it
    # cannot be swapped for `mojo_dict_get_int_kw` on an int key -- that hands
    # back the raw word and `print(d[True])` would say `1` where CPython says
    # `True`. Its twin boxes the same slot the integer lookup finds, so an
    # integer key reads the same value the char* spelling produces with nothing
    # formatted to get there (`d[i]` on a `Dict[Int, Int]` used to stringify the
    # key and release it every access).
    'mojo_dict_slot_boxed',
    # The SUBSCRIPT reads (raising, unlike the sentinel getters) have the same
    # `_kw` twins and the same three key kinds; without this the word is
    # materialised as text and a tuple key misses the content key the store
    # wrote (caught by gimple_tuple_dict_key_is_content_keyed).
    'mojo_dict_subscript_int', 'mojo_dict_subscript_double',
    'mojo_dict_subscript_str', 'mojo_dict_subscript_boxed',
    # The no-default `.get` read (None on a miss, the slot's own word on a
    # hit): its `_kw` twin is the same one-lookup read for an integer key.
    'mojo_dict_get_boxed',
    # The defaulted `.get` reads taken in one lookup (emit_methods `_ldm_get`): their
    # `_kw` twins are the same one-lookup reads for an integer key.
    'mojo_dict_get_int_or', 'mojo_dict_get_or_tagged',
    # `del d[k]`: its miss raises, so it cannot be the defaulted pop. With the
    # twin here a word key keeps the integer/content-key domain the store used.
    'mojo_dict_del_item',
    # The bool / None / struct setters. Absent from this set they were not
    # refused — `_apply_kw_keys` fell through to the "build the decimal string
    # now" arm, which stores the entry in the plain char* key DOMAIN while the
    # matching `_kw` READ looks it up in the content-keyed one. So
    # `d[("a",)] = True; print(d[("a",)])` stored under the tuple's address as
    # text and read the content key: two entries for one assignment, and the
    # read saw neither. Every setter `emit_dict_int_value_store` can emit has
    # to be here; a list and a membership test are how the next one gets
    # noticed, and `test_runtime_header_scan.py` walks the header against this
    # set's spelling.
    'mojo_dict_set_bool', 'mojo_dict_set_none', 'mojo_dict_set_struct',
    'mojo_dict_set_other_struct',
    # The BOX-HOLDING store (stage 5c): a mixed struct field read, a mixed-kind
    # local. Same rule as the three above — without the twin an integer key
    # stores in the str domain while the `_kw` read looks in the content-keyed
    # one, so `d[1] = c.s` would be one assignment and two entries.
    'mojo_dict_set_word',
])


def _apply_kw_keys(gen, fname: str, arg_pairs: list):
    """Resolve the placeholder keys `_char_to_cstr(word_ok=True)` handed out.
    For a dict function with a `_kw` twin: call the twin and pass the raw
    integer word. For anything else: build the decimal string now, exactly as
    the non-word path would have, and let the release hook free it after the
    call. Returns `(fname, arg_pairs)`."""
    reg = gen._kw_key_src
    if not reg:
        return fname, arg_pairs
    out = []
    renamed = False
    for _apair in arg_pairs:
        _k = _as_str(_apair[1])
        if _k in reg:
            _word = reg[_k]
            del reg[_k]
            if fname in _KW_DICT_FNS:
                out.append(('int64_t', _word))
                renamed = True
            else:
                _s = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', _word)])
                gen._cstr_key_src[_s] = _word
                out.append(('char *', _s))
        else:
            out.append(_apair)
    if renamed:
        return fname + '_kw', out
    return fname, out


def _release_transient_cstr_args(gen, arg_pairs: list, fname: str = '') -> None:
    """Free every transient dict-key/compare-operand string among a call's
    arguments, right after that call (see `_char_to_cstr`'s `transient`).
    An entry is consumed on release, so a key can be released at most once.

    The one caller that learns more from the release than it learns from the
    free is a DICT STORE: a pooled canonical decimal among the call's
    arguments is a key that reached the store as an INTEGER, so the store's
    twin `mojo_dict_key_release` marks the slot the store just wrote with
    the integer spelling (its repr prints the key unquoted), while a str key
    of the same characters keeps the quoted spelling the str-domain setter
    recorded. Every other caller — a get, a membership test, a string
    compare — frees the block and says nothing, exactly as
    `mojo_cstr_or_int_release` always did."""
    if not gen._cstr_key_src:
        return
    _dict = (arg_pairs[0][1] if (arg_pairs
              and gimple_ctypes.TypeLattice.is_dict(arg_pairs[0][0])) else None)
    for _apair in arg_pairs:
        _k = _as_str(_apair[1])
        if _k in gen._cstr_key_src:
            _orig = gen._cstr_key_src[_k]
            del gen._cstr_key_src[_k]
            if fname.startswith('mojo_dict_set_') and _dict is not None:
                gen._emit_call('void', '', 'mojo_dict_key_release',
                               [('MojoDict *', _dict),
                                ('int64_t', _orig), ('char *', _k)])
            else:
                gen._emit_call('void', '', 'mojo_cstr_or_int_release',
                               [('int64_t', _orig), ('char *', _k)])


def _declared_int_ctype(gen, val: str) -> str | None:
    """The C type a value was *declared* with, when `val` names a plain
    variable/parameter/global (not a temp, literal, or expression).

    This deliberately consults the declaration tables (var_types /
    _global_var_types) rather than the value's *semantic* type. A
    scalar-newtype parameter like `mask: UInt8` is physically declared
    `int64_t` at the ABI level (see `_param_ctype`/`_resolve_type` and the
    ABI-widened `func_param_types` the signature is built from) even
    though the codegen's `_actual_types` records its semantic type as
    `uint8_t`. Any copy of that value into a `uint8_t`-typed local must be
    cast explicitly: GIMPLE rejects the implicit `int64_t` -> `uint8_t`
    narrowing ("non-trivial conversion in 'parm_decl'",
    std/builtin/dtype.mojo `_match(self, mask: UInt8)`), and likewise
    rejects the reverse direction — see `_SCALAR_INT_TYPES`'s comment.

    Returns None when `val` isn't a resolvable plain variable, or its
    declared type isn't a scalar integer (pointers/containers/structs keep
    their existing handling)."""
    if not val or not (val[0] in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_'):
        return None
    declared = _elem_name(gen.var_types.get(val))
    if declared is not None:
        return declared if declared in gimple_ctypes._SCALAR_INT_TYPES else None
    declared = gen._global_var_types.get(val)
    if declared is not None:
        # Globals are declared at C level in the module struct; a boxed
        # container global is stored as int64_t regardless of its Mojo
        # type, so the real declared storage type is authoritative for
        # deciding whether a cast is needed.
        #
        # The OWNER-FIRST rule, not the shared dicts (bugs/CODEGEN_global_c_
        # type_depends_on_shared_state.md's audit): `_global_var_types`/
        # `_global_c_decl_types` are keyed by bare name across every module in
        # the compile, so once another module has declared a same-named global
        # the entry can describe THAT one. `_own_overlay_global_ctype` is the
        # one rule the field declaration and the store coercion already use,
        # and it falls back to the shared chain when this instance concluded
        # nothing for the name.
        _own = getattr(gen, '_own_overlay_global_ctype', None)
        real = _own(val) if _own is not None else None
        if real is None:
            real = gen._global_c_decl_types.get(val, declared)
        return real if real in gimple_ctypes._SCALAR_INT_TYPES else None
    return None


def _ensure_local(gen, ctype: str, val: str) -> str:
    """If val is a global variable (not a local temp or constant), load it into
    a local temp first.  GIMPLE requires all cast/unary operands to be registers."""
    is_numeric_literal = bool(val.lstrip('-').replace('.', '', 1).isdigit())
    is_local = (val.startswith('_t') or val.startswith('"') or val.startswith("'")
                or is_numeric_literal)
    if is_local:
        # A bare integer/float literal's own GIMPLE type defaults to
        # 'int' (no '.') or 'double' (has a '.'), regardless of what
        # ctype the CALLER actually needs it typed as — a caller that
        # assigns this return value directly into a temp DECLARED as a
        # different scalar type (e.g. `int64_t _t = <this>;`) hits a
        # real GIMPLE "non-trivial conversion in 'integer_cst'" error,
        # since (unlike ordinary C) GIMPLE requires the RHS of a plain
        # assignment to already have the exact declared type, no
        # implicit int-widening. Confirmed via `Lib/importlib/
        # _bootstrap.py`'s with-statement `__exit__` dummy-None-arg
        # plumbing (_gen_stmt_WithStmt's `_extra_args = [('int64_t',
        # '0')] * n`, reaching `_emit_call`'s `_ensure_local('int64_t',
        # '0')`, then a caller emitting `{temp} = {this_return};`
        # verbatim with no cast of its own — see bugs/CODEGEN_
        # with_stmt_exit_dummy_arg_literal_int64_cast.md). Only cast
        # when the literal's own default type doesn't already match
        # ctype — a plain 'int' literal assigned into an 'int'-typed
        # temp needs no cast (and GIMPLE rejects a cast whose source
        # and destination types are identical as a redundant no-op).
        if is_numeric_literal:
            _native = 'double' if '.' in val else 'int'
            if ctype != _native:
                # The cast must land in a register, not in the returned text.
                # A caller that feeds this into a further cast (`_to_int64`
                # wrapping a padded `False` default as `(int64_t)(_Bool)0`,
                # from `box_word_value`) builds a cast of a cast, which GIMPLE
                # rejects inside a __GIMPLE body ("expected expression before
                # '(' token"). This function's own contract is that cast
                # operands are registers, so materialize the literal here.
                return gen._new_val(ctype, f'({ctype}){val}')
        return val
    # Copying a wider-declared scalar into a narrower integer temp is an
    # implicit conversion GIMPLE rejects (e.g. an int64_t ABI parameter
    # copied into a uint8_t temp) — cast explicitly. `_declared_int_ctype`
    # only fires for a genuine *declared-type* mismatch; same-type copies
    # keep the existing bare load.
    declared = gen._declared_int_ctype(val)
    if declared is not None and declared != ctype and ctype in gimple_ctypes._SCALAR_INT_TYPES:
        t = gen._new_temp(ctype)
        gen._cast_into(t, ctype, val)
        return t
    t = gen._new_val(ctype, f'{val}')
    return t


def _key_word_text(gen, word: str, key_node=None) -> str:
    """The transient decimal block for an INTEGER-or-BOOL dict key, under the
    constructor that records WHICH it is.

    A Python bool lowers to the same `int64_t` 0/1 an integer does, so the key
    expression is the only place the difference survives — `is_python_bool_expr`
    is the one predicate every consumer asks (print, a bool VALUE's slot kind,
    this). `mojo_bool_str_transient` spells the same canonical decimal but
    marks the block as bool-produced, so the dict's canonical normalisation
    records `_DictSlot.keybool` on the entry it creates and every view yields
    `True`/`False`; `mojo_int_str_transient` is the plain integer key.

    ONE helper for the two places that need it (the dict store's int arm and
    `_char_to_cstr`'s), so a bool key cannot be recorded at one and not the
    other. Same ownership as either constructor: a pool block the release hook
    returns to its own free list."""
    fn = ('mojo_bool_str_transient'
          if key_node is not None
          and gimple_exprtypes.is_python_bool_expr(gen, key_node)
          else 'mojo_int_str_transient')
    return gen._rt_call('char *', fn, [f"{word}"])


def _char_to_cstr(gen, typ: str, val: str, transient: bool = False, word_ok: bool = False,
                  key_node=None) -> tuple[str, str]:
    """Convert a char-type value to char * for string operations.
    Returns (new_type, new_val) — if typ is 'char', calls mojo_char_to_str.
    If typ is 'int64_t' and actual type isn't a pointer, also converts.
    Otherwise casts through (char *)(int64_t) for boxed pointers.

    `key_node` is the key EXPRESSION, for the one decision the lowered word
    cannot carry: a Python bool key (`True`/`a_bool`) is the integer 1 at
    runtime, and only the expression says the key OBJECT is a bool. It is
    optional and consulted only on the key path (`word_ok`), so callers
    without the node behave exactly as before."""
    if gimple_ctypes.TypeLattice.is_char(typ):
        return 'char *', gen._call_expr('char *', 'mojo_char_to_str', [('char', val)])
    # A Python BOOL key: the same 0/1 word an integer key is, so the
    # expression is the last place the OBJECT survives — spell it through
    # the bool-marked constructor (`_key_word_text`) before either the
    # dyn-word or the untracked-word arm below can hand it back as a plain
    # decimal or as a raw `_kw` word (`m[True] = 10` printed `{1: 10}`).
    # The typ test takes `_Bool` too: a local bound to a comparison
    # (`o = n > 100; d[o]`) is typed `_Bool`, and the int-only gate let it
    # fall to the `(char *)` cast below, a NULL key (KeyError: None).
    if (gimple_ctypes.TypeLattice.is_int_word_or_bool(typ)
            and transient and word_ok and key_node is not None
            and gimple_exprtypes.is_python_bool_expr(gen, key_node)):
        _bv = gen._cast('int64_t', val)
        _bk = _key_word_text(gen, _bv, key_node)
        gen._cstr_key_src[_bk] = val
        return 'char *', _bk
    if gimple_ctypes.TypeLattice.is_int_word(typ):
        # A word whose kind only the runtime knows (a boxed mixed-kind name,
        # a dict-slot read): render it BY KIND before it becomes a key. A
        # str box is a registered `MojoBox`, which the dict layer's
        # "is this word a string?" tests deliberately reject, so handing the
        # box word through keyed the entry by the box's ADDRESS
        # (`s = 3000000000; s = "sk"; d2[s] = 6; d2["sk"]` missed).
        # `mojo_cstr_or_int_str` answers the same way `print` does; the
        # result is a transient key, released after its one consuming call.
        # For a DICT KEY (`word_ok`) the answer is `mojo_dict_key_word`
        # instead: a bool box prints `True` but is KEYED as the integer 1, and
        # the key spelling has to be the canonical decimal — marked as
        # bool-produced — or `for k in d: d[k]` looks the entry up in the str
        # domain. Printing still uses `mojo_cstr_or_int_str`, so it keeps
        # saying `True`.
        if (gen._word_is_dyn(val)
                or _as_str(val) in getattr(gen, '_dyn_word_locals', ())):
            _dk = gen._call_expr('char *',
                                 'mojo_dict_key_word' if word_ok
                                 else 'mojo_cstr_or_int_str',
                                 [('int64_t', val)])
            if transient:
                gen._cstr_key_src[_dk] = val
            return 'char *', _dk
        actual = gen._actual_types.get(val)
        if gimple_ctypes.TypeLattice.is_char(actual):
            cv = gen._cast('char', val)
            return 'char *', gen._call_expr('char *', 'mojo_char_to_str', [('char', cv)])
        if actual is not None and gimple_ctypes.TypeLattice.ends_in_star(actual):
            # A KNOWN-boxed pointer (a char*/MojoDict*/... value that was
            # type-erased through an int64_t slot elsewhere in this
            # codegen's dynamic-typing convention, tracked explicitly in
            # _actual_types — e.g. `name = node.name` from the A5
            # getattr, where `name` really is a string pointer that was
            # never re-typed as char*) — round-trip the bit pattern back
            # instead of stringifying it. The OLD check (any int64_t with
            # no pointer record → char) truncated such a local to a
            # single byte, so `name in self.var_types` looked up the low
            # byte of the pointer as the key and ALWAYS missed.
            ip = gen._cast('int64_t', val)
            return 'char *', gen._cast('char *', ip)
        # No tracked boxed-pointer origin: this is a genuine numeric Int
        # dict key (e.g. `Dict[Int, V]`'s `d[k] = v` / `k in d` / `d[k]`)
        # — convert it to its decimal string, the same way
        # _lower_dict_literal already does for literal `{intkey: v}`
        # pairs (see its own comment: "Int key 0 -> '0' instead of
        # C-casting the int to char* which produces NULL for 0"). Every
        # OTHER dict-key site (subscript get/set/augmented-assign/`in`/
        # comprehension) used to skip that conversion and just
        # bit-reinterpret the int as a pointer — NULL for 0 (an
        # immediate SIGSEGV the instant the runtime strdup()s/strcmp()s
        # it), a wild unmapped read for any other small int. The
        # previous default here (assume boxed pointer whenever
        # _actual_types has no entry) was backwards: an untracked
        # int64_t is overwhelmingly a real Int, not a pointer — every
        # genuinely-boxed-pointer case in this codegen explicitly
        # registers itself in _actual_types (see the call sites above).
        # Found via box.3d/game/lib/recipes.mojo's
        # `var _fuel_burn_times: Dict[Int, Int] = {}` — `init_recipes()`
        # crashed with `strdup(NULL)` inside `_dict_set_raw_seq` on the
        # very first `_fuel_burn_times[item_id] = ...` (item_id was a
        # genuine, tracked-nowhere `Int` value of 0).
        # Runtime discriminator rather than a flat stringify: an UNTRACKED
        # int64_t is usually a real Int, but a lambda parameter is typed
        # int64_t whatever it is given, so a string passed to one arrives
        # with its pointer bits here and nothing recorded — and stringifying
        # that looked the key up by decimal address (`lambda k: d[k]` called
        # with "a" searched for "97" and returned 0).
        #
        # `transient=True` is the caller's promise that exactly ONE runtime
        # call consumes this key and that call copies or merely reads it
        # (dict get/set/contains/pop copy via strdup; string compare reads).
        # The heap decimal is then freed right after that call (see
        # `_release_transient_cstr_args`), so an Int-keyed dict in a hot
        # loop no longer leaks one string per access. A caller that stores
        # the pointer, or reuses it across several calls, must not pass it.
        if transient and word_ok:
            if gen._word_is_int_word(val):
                # This codegen PROVABLY knows the word is an integer (see
                # `gen._int_word_vals`), so it supplies the answer instead of
                # asking the runtime to work it out — which is the whole
                # point: `mojo_boxed_is_str` is a range test, so it calls
                # every positive int64 in [2^31, 2^47) a pointer and the `_kw`
                # twin dereferenced it. `d[3000000000] = 1` was a SIGSEGV,
                # at -O0, -O2 and under ASan alike.
                #
                # So render the decimal and use the ORDINARY dict entry
                # point, exactly as this function already does for a
                # non-transient key. That is not a demotion: the dict
                # re-normalises the text through `_canon_int`, so `d[5]` and
                # `d["5"]` stay the one integer slot they have always been
                # and `d[3000000000] = 1` finds what it stored. It costs a
                # format the `_kw` twin skips — that is the price of not
                # guessing, paid only where guessing was wrong.
                #
                # Transient, same as every other key here: the block comes
                # from the same pool and is released by
                # `_release_transient_cstr_args` right after the one call
                # that consumes it, so an Int-keyed dict in a hot loop still
                # leaks nothing.
                iv = (val if gimple_ctypes.TypeLattice.is_word(typ)
                      else gen._cast('int64_t', val))
                ikey = gen._call_expr('char *', 'mojo_int_str_transient',
                                     [('int64_t', iv)])
                gen._cstr_key_src[ikey] = val
                return 'char *', ikey
            # A dict operation's key that is an untracked int64_t: hand the
            # consumer the raw machine WORD instead of a string. `_emit_call`
            # turns the dict call into its `_kw` twin, which decides string vs
            # integer at runtime exactly as `mojo_cstr_or_int_str` does but looks
            # an integer up directly (nothing formatted, nothing to release). The
            # `char *` returned here is only a placeholder for `_apply_kw_keys` to
            # recognise; if it reaches a function without a `_kw` twin, that
            # function materialises the string the old way.
            ipw = gen._cast('int64_t', val)
            marker = gen._cast('char *', ipw)
            gen._kw_key_src[marker] = val
            return 'char *', marker
        key = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', val)])
        if transient:
            gen._cstr_key_src[key] = val
        return 'char *', key
    if (gimple_ctypes.TypeLattice.is_double(typ) or gimple_ctypes.TypeLattice.is_c_float(typ)):
        # A FLOATING-POINT dict key: the runtime keys every dict by a `char *`,
        # so the value has to be rendered to text. The old fall-through below
        # emitted a raw `(char *)value` bit-cast, which for a `double` is not
        # valid C ("cannot convert to a pointer type") and would have been a
        # garbage pointer even if it had compiled — real on
        # `d[Float64(0.0)] = "zero"` in the stdlib's test_dict.mojo.
        #
        # One helper for both widths: a `float` widens to `double` exactly
        # (C's usual arithmetic conversions), and `%.17g` of the widened value
        # is the same text `%.9g` of the original would print for every value
        # that round-trips — so a separate float formatter would be a second
        # spelling of the same key for no gain.
        # Register the string as a class-C temporary so
        # `_release_transient_cstr_args` frees it after its one consuming call
        # (§4.1's protocol). Without this a float-keyed dict access in a loop
        # leaks the rendered key every time — measured +32.17 B/iter on
        # build/memprobes/float_dict_key.mojo, which is exactly the
        # "Int-keyed dict in a hot loop leaks nothing" result §10.4 reports for
        # the integer case.
        #
        # Recorded with `_orig = 0`, not the double's own bits: the protocol's
        # release test is `release(s) iff s != (char *)orig`, and its purpose is
        # to spare the BORROWED case where the helper returned its argument
        # unchanged (`mojo_cstr_or_int_str` on an already-boxed string). A
        # rendered float key has no borrowed case — `mojo_str_from_double`
        # always returns a block of its own, from the transient pool or a fresh
        # malloc, never the argument — so 0, which is never a live pointer, says
        # "always release" outright instead of relying on the double's bit
        # pattern not colliding with the string it just produced.
        #
        # "Release" rather than "free" is load-bearing since the float key moved
        # onto the pool: the key is a `_INT_STR_BLOCK`-sized block, and
        # `mojo_cstr_or_int_release` is what puts it back. Passing a pool block
        # to plain `free()` is a live memory-corruption bug, which is the whole
        # reason `_cstr_key_src` is consulted here rather than a bare free.
        # An INTEGRAL float keys as its integer decimal (Python's
        # `1.0 == 1` and one hash), which `mojo_double_key_str` decides at
        # run time; a non-integral float keeps the same `%.17g` spelling this
        # always produced. The pool/ownership contract is unchanged.
        key = gen._call_expr('char *', 'mojo_double_key_str', [(typ, val)])
        if transient:
            gen._cstr_key_src[key] = '0'
        return 'char *', key
    if (gimple_ctypes.TypeLattice.is_set(typ) or gimple_ctypes.TypeLattice.is_dict(typ) or gimple_ctypes.TypeLattice.is_list(typ)) and transient and word_ok:
        # A CONTAINER used as a dict key. This used to fall through to the raw
        # `(char *)value` below, which makes the key the container's ADDRESS —
        # so `d[(p, mtime)]` never found the entry an equal tuple stored, every
        # miss re-inserted, and with no GC the tuple leaked per miss (about 16
        # of the 19 GB live on `mojoc --dump-full fire.py`; see
        # the content-keyed tuple-dict leak hunt (fixed by mojo_dict_key_for, see test_dict_tuple_key.py).
        #
        # The fix is in the runtime (`mojo_dict_key_for` renders a tuple's
        # CONTENT into a length-delimited key) and this is the half that routes
        # to it: hand the raw WORD over, exactly as the untracked-int64_t arm
        # above does, so `_apply_kw_keys` selects the `_kw` twin and the twin
        # decides between the three kinds a key word can be. A new pair of
        # `mojo_dict_*_container` entry points would have meant a second
        # dispatch table to keep in step with this one.
        #
        # `word_ok` is the dict-key signal, so this arm is reached ONLY for a
        # key: a container in any other position keeps the raw cast below,
        # which is what it wants.
        # `ipw`, not `val`: `_apply_kw_keys` emits the registered expression
        # as the `int64_t` argument of the `_kw` twin verbatim, and this
        # codegen rejects an implicit pointer-to-integer conversion.
        ipw = gen._cast('int64_t', val)
        marker = gen._cast('char *', ipw)
        gen._kw_key_src[marker] = ipw
        return 'char *', marker
    if not gimple_ctypes.TypeLattice.is_cstr(typ):
        # A CONTAINER (a list, or a tuple, which is the same MojoList with a
        # marker) or any other pointer used as a DICT KEY -- `d[(a, b)]`, the
        # shape fire_compiler.py's own `(module, line)` lookups and
        # `os.path.getmtime` caches use. `word_ok` is the signal that this value
        # is a dict key: every dict-key site passes it (subscript get/set/
        # augmented-assign, `in`, `pop`, `setdefault`, a comprehension's key)
        # and nothing else does.
        #
        # The old fall-through below bit-cast the pointer and let the runtime
        # key on the ADDRESS, so equal tuples never hit and a reused address
        # could: measured, `k = (p, os.path.getmtime(p)); if k in _C: ...
        # _C[k] = 2` printed `0 0 0 / 3` where CPython prints `0 1 1 / 1`,
        # and the misses grew the dict once per lookup (the ~16 GB of
        # `mojoc --dump-full fire.py` in
        # CODEGEN_tuple_dict_key_hashed_by_address). Passing the WORD
        # instead lets `mojo_cstr_or_int_str` ask what it is and render a
        # container by VALUE, which is what makes the key agree with the tuple's
        # own `==` (`mojo_list_eq`, a by-value compare) and with the key the
        # same tuple gets in a dict LITERAL — `_emit_dict_pair_store` has
        # rendered a non-scalar literal key through `_repr_value` for a while,
        # and a subscript store that disagreed with it was two spellings of one
        # dict.
        #
        # The key string is the caller's to release (`transient`): registered
        # with `_cstr_key_src`, whose `mojo_cstr_or_int_release` frees a
        # content key outright rather than pooling it, because it is a repr
        # walker's heap string and not a pool block.
        if word_ok and (gimple_ctypes.TypeLattice.ends_in_star(typ) or gimple_ctypes.TypeLattice.is_voidp(typ)):
            # ONE cast, not `(int64_t)(intptr_t)`: a GIMPLE-tagged body's
            # assignment RHS accepts a single cast and rejects a NESTED one
            # ("expected expression before '(' token" at the inner cast,
            # measured on `a = (int64_t)(intptr_t)p;` and on
            # `a = (int64_t)(void *)p;`, while `a = (int64_t)p;` compiles).
            # The two-step spelling is fine as a call ARGUMENT, which is why
            # the same idiom elsewhere in this file is not affected. Same bits
            # on LP64, and `_cast` is the one place a C representation change
            # is spelled.
            #
            # `mojo_dict_key_word` (not `mojo_cstr_or_int_str`): this is a
            # dict KEY, and the dict-key spelling must preserve object
            # identity for identity-keyed pointers (a t-string Template's
            # repr text would collide distinct objects). Same choice the
            # dyn-word key path above makes.
            word = gen._cast('int64_t', val)
            key = gen._call_expr('char *', 'mojo_dict_key_word',
                                 [('int64_t', word)])
            gen._cstr_key_src[key] = word
            return 'char *', key
        return 'char *', gen._cast('char *', val)
    # A local declared `char *` by a LATER assignment but which earlier held
    # a known integer (see `_track_pointer_actual_type`'s carry): consult the
    # provenance before bit-casting, since the integer's bits are not a pointer.
    if gen._word_is_int_word(val):
        iv = gen._cast('int64_t', val)
        ikey = gen._call_expr('char *', 'mojo_int_str_transient',
                              [('int64_t', iv)])
        # The release's `orig` is the int64_t WORD, not `val`: `val` is a
        # `char *` here (this is the pointer-typed arm), and passing it as the
        # release's int64_t argument is the `-Wint-conversion` the self-host
        # build hit. `iv` is the same word, already typed.
        gen._cstr_key_src[ikey] = iv
        return 'char *', ikey
    return typ, val






def _lb_add(table: dict, name, value) -> None:
    """Append `value` to `table[name]` (a presence test, not `.get`: an untyped miss is a truthy box)."""
    _k: str = _as_str(name)
    if _k not in table:
        table[_k] = []
    _lst: list = table[_k]
    _lst.append(value)


def _lb_idents(table: dict, root) -> None:
    """Record a `None` binder for every identifier in `root`."""
    for n in _iter_ast(root):
        if isinstance(n, gimple_ctypes.IdentExpr):
            _lb_add(table, n.name, None)


def _local_bindings_table(gen) -> dict:
    """`name -> bindings` for EVERY name the current function body binds, from ONE walk of the body.

    `_local_bindings` used to walk the whole body once per queried name (the cache was keyed by name, so
    it never hit across names): a function with N names and an AST of M nodes cost N*M reflective node
    visits, and under the compiled compiler each visit builds a dict. `fire_compiler.py --dump` under
    stage2/mojo ran for 26 minutes where the reference compiler takes 6 seconds. The entries per name,
    and their order, are exactly what the per-name walk produced."""
    table: dict = {}
    _has_ternary = False
    for stmt in (gen._cur_func_body or []):
        for n in _iter_ast(stmt):
            if isinstance(n, gimple_ctypes.TernaryExpr):
                _has_ternary = True
            if isinstance(n, gimple_ctypes.AssignStmt):
                if isinstance(n.target, gimple_ctypes.IdentExpr):
                    _lb_add(table, n.target.name, n.value)
                else:
                    _lb_idents(table, n.target)
            elif isinstance(n, gimple_ctypes.AugAssignStmt):
                _lb_idents(table, n.target)
            elif isinstance(n, gimple_ctypes.MultiAssignStmt):
                for t in (n.targets or []):
                    _lb_idents(table, t)
            elif isinstance(n, gimple_ctypes.ForStmt):
                if isinstance(n.target, str):
                    _seen: set = set()
                    for _w in re.findall(r'\w+', n.target):
                        _wk: str = _as_str(_w)
                        if _wk not in _seen:
                            _seen.add(_wk)
                            _lb_add(table, _wk, None)
                else:
                    _lb_idents(table, n.target)
            elif isinstance(n, gimple_ctypes.WithStmt):
                for it in (n.items or []):
                    _lb_idents(table, getattr(it, 'alias', None))
            elif isinstance(n, gimple_ctypes.Comprehension):
                for gn in (n.generators or []):
                    _lb_idents(table, gn)
            elif not isinstance(n, gimple_ctypes.IdentExpr):
                _nm = getattr(n, 'name', None)
                if _nm is not None:
                    _lb_add(table, _nm, None)
    # Recorded beside the table (this walk already visits every node): whether
    # THIS body binds any name from a ternary at all, which is one of
    # `tagged_mixed_name`'s tagged sources and so gates its cheap exit.
    # Keyed by the body's own id, like the table cache, so a body swap that
    # bypasses `_reset_func` cannot serve another function's flag.
    gen._lb_ternary_flag = (id(gen._cur_func_body), _has_ternary)
    return table


def _func_has_ternary(gen) -> bool:
    """Whether the current function body contains a `TernaryExpr` anywhere,
    from the bindings-table walk's own record (building the table once via
    `_local_bindings` when the record is stale or absent — the same cached
    walk every other binding query pays)."""
    _flag = getattr(gen, '_lb_ternary_flag', None)
    if _flag is not None and _flag[0] == id(gen._cur_func_body):
        return bool(_flag[1])
    _local_bindings(gen, '')
    _flag = getattr(gen, '_lb_ternary_flag', None)
    return bool(_flag is not None and _flag[0] == id(gen._cur_func_body)
                and _flag[1])


def _local_bindings(gen, name) -> list:
    """Every binding of `name` in THIS function's body, as a list of the
    `value` expression for a plain `name = <value>` assignment, or `None` for
    any other binder form (an augmented or multi-assign, a for or with target,
    a comprehension generator, a walrus, an except name, a nested def or a
    declaration). A form that is ambiguous is counted as a binder: an
    over-count only refuses the caller's optimisation, which is the safe
    answer. Computed on demand from `gen._cur_func_body`, so nothing new has
    to be saved or restored per function."""
    cache = getattr(gen, '_local_bindings_cache', None)
    # Keyed by id(body) so that a body swap that bypasses `_reset_func` (module_gen swaps
    # `_cur_func_body` directly) cannot serve a stale table for a different function.
    _tk = (id(gen._cur_func_body) * 2 + 1, '\x00table')
    table: dict = {}
    if cache is not None and _tk in cache:
        table = cache[_tk]
    else:
        table = _local_bindings_table(gen)
        if cache is not None:
            cache[_tk] = table
    _nk: str = _as_str(name)
    if _nk in table:
        _got: list = table[_nk]
        return _got
    return []


def cur_func_param_set(gen) -> set:
    """The parameter names of the function being lowered, as a SET.

    Spelled as a function with a `set` annotation instead of
    `getattr(gen, '_cur_func_params', None) or ()` at each use: that expression
    joins a set with an empty TUPLE, which the compiled compiler types as a
    `MojoList *`, so `name in params` ran `mojo_list_contains_str` over a set's
    memory and the stage2 binary segfaulted on any function with parameters."""
    out: set = set()
    if hasattr(gen, '_cur_func_params'):
        got = gen._cur_func_params
        if got:
            out = got
    return out


def dict_get_call_is_tagged(gen, node) -> bool:
    """Is this expression a no-default `d.get(k)` whose result is the tagged
    word (`_ldm_get`'s scalar/unknown-value arm: the slot's own word on a hit,
    the shared None box on a miss)?

    Such a binding must keep the box when it is stored into a name, or the
    miss's None box is unwrapped to the integer 0 and `x = d.get(k)` prints
    `0` where CPython prints `None`. A str/double/container value domain is
    excluded because those `.get` results keep their own C type."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return False
    fn = getattr(node, 'func', None)
    if not isinstance(fn, gimple_ctypes.MemberExpr) \
            or _as_str(getattr(fn, 'member', '')) != 'get':
        return False
    obj = getattr(fn, 'obj', None)
    if not isinstance(obj, gimple_ctypes.IdentExpr):
        return False
    if len(getattr(node, 'args', None) or []) != 1 \
            or getattr(node, 'kwargs', None):
        return False
    try:
        _vt = _as_str(gen._dict_val_of(_as_str(obj.name)))
    except Exception:
        return False
    # A double DOMAIN is boxed too (the box carries 'd'); only the str and
    # container domains keep their own C type.
    return (not (gimple_ctypes.TypeLattice.is_list(_vt) or gimple_ctypes.TypeLattice.is_cstr(_vt) or gimple_ctypes.TypeLattice.is_dict(_vt) or gimple_ctypes.TypeLattice.is_set(_vt)))


def tagged_next_bind_name(gen, name, _seen=frozenset()) -> bool:
    """True iff every binding of `name` in THIS function is a tagged word:
    either `name = next(g)` for one and the same generator local `g`, where
    `g` itself is bound exactly once (so it is one generator, whose yields are
    tagged the same way every time), or a copy `name = x` of another local
    that is itself such a name (`y = x` stays tagged, and `_seen` breaks a
    copy cycle). `name` must not be a parameter.

    This is the rule a tagged-word bind needs. A local that keeps a yield's
    box is read as a box by every consumer, so it must never be stored a bare
    word: the rule guarantees every store into `name` is the same tagged
    word. Anything else (a rebinding to a plain value, a second generator, a
    for target) answers False, and the caller unwraps as it always did."""
    params = cur_func_param_set(gen)
    if name in params:
        return False
    values = _local_bindings(gen, name)
    if not values:
        return False
    gen_names = set()
    copies = 0
    for v in values:
        if isinstance(v, gimple_ctypes.IdentExpr):
            src = v.name
            if src == name or src in _seen:
                return False
            # A copy of a for-loop target over a tagged generator is itself a
            # tagged word (the loop's box, see `tagged_for_target_name`).
            if not (tagged_for_target_name(gen, src)
                    or tagged_next_bind_name(gen, src, _seen | {name})):
                return False
            copies += 1
            continue
        if isinstance(v, gimple_ctypes.TernaryExpr):
            # A ternary with a `None` branch and a word/scalar other branch is
            # lowered to the tagged word (`_lower_TernaryExpr` boxes the None
            # branch when the joined type is a word), so a name bound to one
            # keeps the box: `x = v if c else None` then prints None, not 0.
            _tn_t = gen._is_none_literal(v.then_val)
            _te_t = gen._is_none_literal(v.else_val)
            if _tn_t != _te_t:
                _ot_t = gen._quick_type(v.else_val if _tn_t else v.then_val)
                if (gimple_ctypes.TypeLattice.is_word(_ot_t)
                        or gimple_ctypes.TypeLattice.is_c_int(_ot_t)):
                    continue
            return False
        # A no-default `d.get(k)` with a scalar/unknown value domain is the
        # boxed read (`_ldm_get`): None on a miss, the slot's own word on a
        # hit. Keep the box, or the miss's None unwraps to the integer 0.
        # A name ALREADY declared a container/pointer cannot keep it: its
        # consumers read the declared C type (a real dict of lists, e.g.
        # `param_ctypes = self._mangled_signature_ctypes.get(mangled)`), and
        # the store unwraps the word.
        if dict_get_call_is_tagged(gen, v):
            _nt = _elem_name(gen.var_types.get(_as_str(name)))
            if gimple_ctypes.TypeLattice.ends_in_star(_nt) and not (gimple_ctypes.TypeLattice.is_const_cstr(_nt) or gimple_ctypes.TypeLattice.is_cstr(_nt)):
                return False
            copies += 1
            continue
        # A call to a mixed-return function (`x = h(0)` where `h` returns
        # `None` on one path and an int on another) is a tagged word by its
        # own shape; the bind keeps the box (`_call_tagged` in emit_stmts), and
        # a copy of such a name must keep it too, or `y = x` turns the None box
        # into 0 and `y is None` / `print(y)` answer for the integer.
        if (isinstance(v, gimple_ctypes.CallExpr)
                and isinstance(v.func, gimple_ctypes.IdentExpr)
                and _as_str(v.func.name) in getattr(gen, '_ret_may_hold_mixed', ())):
            copies += 1
            continue
        if not (isinstance(v, gimple_ctypes.CallExpr)
                and isinstance(v.func, gimple_ctypes.IdentExpr)
                and v.func.name == 'next'
                and v.args
                and isinstance(v.args[0], gimple_ctypes.IdentExpr)):
            return False
        # ... and the iterator must really be a TAGGED one. "`g` is bound once"
        # says it is ONE generator, not that its yields are tagged: pprint.py's
        # `_format_items` does `it = iter(items)` then `next_ent = next(it)`,
        # which is a LIST iterator whose element is read with a typed accessor,
        # so the word is not a box at all. Claiming one here made every store
        # into such a name "must keep the box", which the first store never did
        # (there was nothing to keep) — and the first COPY of it then raised
        # `internal: copy of a tagged for-loop target into 'ent' did not keep
        # the box (source 'next_ent')` while both values were ordinary
        # int64_t. `_tagged_generator_iterable` is the precise question
        # (`_generator_api[...]['mixed_slots']`, the same test
        # `tagged_mixed_name` already uses), so a genuinely mixed generator
        # keeps the rule and a plain iterator stops claiming a box.
        if not _tagged_generator_iterable(gen, v.args[0]):
            return False
        gen_names.add(v.args[0].name)
    if len(gen_names) > 1:
        return False
    if gen_names:
        (gname,) = gen_names
        if gname in params:
            return False
        if len(_local_bindings(gen, gname)) != 1:
            return False
    return bool(gen_names) or copies > 0


# The refusal for a tagged generator word stored into a name whose type is not
# int64, or a non-int64 store into a name that holds a tagged word. A Mojo name
# has one type, and a box-holding local cannot be given a str or float store
# (a bare word is read as a box, and an int word is not a char* or a double),
# so the copy used to compile to a segfault (str) or to `1.0` / `0.0` (float).
MIXED_NAME_NON_INT64_REFUSAL = (
    "a name bound to a tagged generator word (a yield of more than one kind) "
    "cannot also hold a value of another C type (str or float): the box "
    "cannot carry it; refused")


def mixed_name_non_int64_refusal(other_ctype) -> str:
    """Diagnostic for a name bound to a tagged generator word and also to a
    value the tagged box cannot carry. Names the other binding by C type so a
    container refusal is not described as str/float."""
    if (gimple_ctypes.TypeLattice.is_const_cstr(other_ctype) or gimple_ctypes.TypeLattice.is_cstr(other_ctype)):
        other = 'a str value (char *)'
    elif other_ctype in gimple_ctypes._SCALAR_FLOAT_TYPES:
        other = f'a float value ({other_ctype})'
    elif other_ctype is not None and gimple_ctypes.TypeLattice.ends_in_star(str(other_ctype)):
        other = f'a container or pointer value ({other_ctype})'
    elif other_ctype is not None:
        other = f'a value of another C type ({other_ctype})'
    else:
        other = 'a value of another C type'
    return (
        "a name bound to a tagged generator word (a yield of more than one kind) "
        f"cannot also hold {other}: the box cannot carry it; refused")


def is_non_int_c_type(ctype) -> bool:
    """True for a C type a tagged word cannot be unwrapped into: a float/double
    or a pointer (a str is a `char *`, a container a `Mojo... *`). An integer
    type, bool included, is the word's own kind and is not refused here."""
    return ctype is not None and (
        ctype in gimple_ctypes._SCALAR_FLOAT_TYPES or gimple_ctypes.TypeLattice.ends_in_star(ctype))


def _ternary_arms_need_word(gen, tnode, enode, res_type) -> bool:
    """Do the two arms of `a if c else b` belong to different VALUE KINDS, so
    the C type `join` picked would silently reinterpret one of them?

    Measured: `get_count(2) if get_count(2) is not None else "never"`
    (params/33) joins an `int64_t` arm with a `char *` arm, and the joined
    type is `char *` — so the integer 0 became a NULL pointer and `print`
    rendered it `None` where CPython prints `0`. The correct representation is
    the tagged word: a str/bytes/container arm is boxed by its kind, an
    integer stays the bare word, and every consumer (print, str, `==`,
    truthiness) already resolves that word by the kind it carries.

    Deliberately narrow: only a NUMERIC arm beside a TEXT/TEMPLATE arm (or
    vice versa), or a TEMPLATE arm beside a TEXT arm, is re-represented. A
    Template/Interpolation is a registry-tracked runtime pointer
    (`MojoTStrTemplate *` / `MojoTStrInterpolation *`): mixing it with a
    number must not let `join` coerce the number into that pointer type, and
    mixing it with a C string must not let `join` erase it to `char *`. Two
    pointers of the same family, two numbers, or a container beside anything
    keep the join's answer, because those are the shapes where the joined C
    type is already the value's real type — re-representing a container would
    hand a `for` loop a word where it needs the container itself.

    ONE predicate, two readers, by construction: `_lower_TernaryExpr`
    (emit_exprs) marks the result bind-tagged exactly when this answers True
    (or a `None` arm joins to a word), and `tagged_mixed_name` below counts
    the same shape as a tagged binding of the target name. They cannot drift
    apart, which is what left Lib/multiprocessing/shared_memory.py's
    `encoded_value` ternary refused against its `MojoBytes *` declaration."""
    def _fam(t):
        t = _as_str(t)
        if (gimple_ctypes.TypeLattice.is_cstr(t)
                or gimple_ctypes.TypeLattice.is_bytes(t)):
            return 'text'
        if (gimple_ctypes.TypeLattice.is_list(t)
                or gimple_ctypes.TypeLattice.is_dict(t)
                or gimple_ctypes.TypeLattice.is_set(t)):
            return 'container'
        if (gimple_ctypes.TypeLattice.is_tstr_template(t)
                or gimple_ctypes.TypeLattice.is_tstr_interpolation(t)):
            return 'tstr'
        if (gimple_ctypes.TypeLattice.is_int_word_or_bool(t)
                or gimple_ctypes.TypeLattice.is_c_int(t)
                or gimple_ctypes.TypeLattice.is_double(t)):
            return 'num'
        return None

    _tf = _fam(gen._quick_type(tnode))
    _ef = _fam(gen._quick_type(enode))
    if _tf is None or _ef is None or _tf == _ef:
        return False
    _kinds = {_tf, _ef}
    # A numeric arm beside a text/template arm: the joined C type would
    # reinterpret one of them (int-as-pointer, or template-as-char*).
    if 'num' in _kinds and ('text' in _kinds or 'tstr' in _kinds):
        return True
    # A template arm beside a text arm: join picks char* (both pointers,
    # one is cstr) and would treat the Template* as a C string.
    if 'tstr' in _kinds and 'text' in _kinds:
        return True
    return False


def tagged_mixed_name(gen, name, _seen=frozenset()) -> bool:
    """True iff `name` is bound to a tagged word somewhere in THIS function
    (a copy of a tagged for-loop target, a copy of a tagged `next()` name,
    a copy of a tagged-MIXED name (this rule on the source), `next(g)` over
    a tagged generator, a call to a mixed-return function
    whose result is the tagged word, a copy / `iter(x)` of an unannotated
    `= None`-default parameter whose reads `_reset_func` seeds bind-tagged,
    or a ternary `_lower_TernaryExpr` marks bind-tagged)
    AND also to plain values elsewhere, so
    `tagged_next_bind_name` answers False for it.

    Such a name is a box-holding local whose every store must be a box: a
    plain int64 store (`x = 0`, `x = 7`, `x = w` over a plain generator) is
    boxed with `mojo_box_int` at the bind site, so `print(x)` and `x == None`
    see the kind of the value last stored. Without this, a store of a bare
    word unwrapped the tagged box's payload, and a None yield copied into `x`
    printed `0` (`x = 0; for v in g(): x = v`).

    The mixed-return call shape is `compile_info_target`'s
    `target = None` ... `target = _target_of(...)` (a tuple or None): the
    pre-pass declares `target` the container its second binding returns
    (`MojoList *`), so the tagged call store met the refusal in emit_stmts
    ("also to a tagged generator word here") and the module fell back to a
    stub -- and every consumer of the module then bound against the stub.
    `tagged_next_bind_name` already counts such a call as a tagged binding
    (its `_ret_may_hold_mixed` arm); this rule is its mixed twin.

    The parameter shape is Lib/http/client.py's `_send_output` (`chunks`
    bound to a generator-method call, to `iter(message_body)` and to
    `(message_body,)`): `message_body=None` is one of this function's
    `_cur_default_none_params`, so `_reset_func` seeds its read temp
    bind-tagged and `iter()`'s identity lowering (`_lc_iter` returns the
    argument's own temp) carries that fact to the store, which met the
    container-vs-tagged refusal against the `MojoList *` the tuple binding
    declared. A bare copy of such a parameter is the same store shape.

    The copy-of-a-tagged-mixed shape is the self-host closure's
    `_lower_outer_closure_call` / `_lower_closure_call` pair (in
    `emit_calls.py`): `arg_pairs` is tagged-mixed (bound beside a list
    literal to a mixed-return call's result through `_star_pairs`), so
    its reads are bind-tagged, and `full_arg_pairs = arg_pairs` in the
    no-env arm stored that tagged read into the `MojoList *` the
    env-arm binding (`[...] + arg_pairs`) declared -- refused, and the
    whole self-host build fell back to a stub module. A copy of a
    tagged-mixed source is a tagged binding of the target by the same
    read-fact rule as a copy of a purely tagged one, so the Ident arm
    below asks this rule on the source too (`_seen` breaks a copy
    cycle `x = y; y = x`)."""
    if _as_str(name) in _seen:
        return False
    # Cheap exit first: this runs for every int64 simple-name bind, and the
    # body walk below is linear in the function. A module with no tagged
    # generator (no `mixed_slots` API), no mixed-return callee
    # (`_ret_may_hold_mixed`), no `= None`-default parameter seeded
    # bind-tagged (`_cur_default_none_params`) and no ternary in this body
    # (`_func_has_ternary`, from the bindings-table walk's own record) has no
    # tagged word to mix in.
    if not getattr(gen, '_ret_may_hold_mixed', None) \
            and not getattr(gen, '_cur_default_none_params', None) \
            and not any((api or {}).get('mixed_slots')
                        for api in (getattr(gen, '_generator_api', None) or {}).values()) \
            and not _func_has_ternary(gen):
        return False
    _dn_params = set()
    for _dp in (getattr(gen, '_cur_default_none_params', None) or ()):
        _dn_params.add(_as_str(_dp))
    params = cur_func_param_set(gen)
    if name in params:
        return False
    values = _local_bindings(gen, name)
    if not values:
        return False
    tagged = False
    for v in values:
        if isinstance(v, gimple_ctypes.IdentExpr):
            if (v.name != name and
                    (_as_str(v.name) in _dn_params
                     or tagged_for_target_name(gen, v.name)
                     or tagged_next_bind_name(gen, v.name)
                     or tagged_mixed_name(gen, v.name,
                                          _seen | {_as_str(name)}))):
                # A copy of an unannotated `= None`-default parameter: its
                # read temp is seeded bind-tagged by `_reset_func`, so the
                # copy store is a tagged bind exactly as a copy of a tagged
                # loop target is. A copy of a tagged-MIXED name is the same
                # store: that source's reads are bind-tagged because the
                # source keeps the box (docstring above).
                tagged = True
        elif (isinstance(v, gimple_ctypes.CallExpr)
              and isinstance(v.func, gimple_ctypes.IdentExpr)
              and _as_str(v.func.name) == 'iter' and len(v.args) == 1
              and 'iter' not in (getattr(gen, 'func_return_types', None) or {})
              and isinstance(v.args[0], gimple_ctypes.IdentExpr)
              and (_as_str(v.args[0].name) in _dn_params
                   or tagged_for_target_name(gen, v.args[0].name)
                   or tagged_next_bind_name(gen, v.args[0].name)
                   or tagged_mixed_name(gen, v.args[0].name,
                                        _seen | {_as_str(name)}))):
            # `iter(x)` is the identity on its argument (`_lc_iter`), so the
            # result temp carries the argument's bind facts: a bind-tagged
            # parameter (or a purely or mixed tagged name) read through
            # `iter()` is still a tagged binding of THIS name.
            tagged = True
        elif isinstance(v, gimple_ctypes.TernaryExpr):
            # A ternary whose result `_lower_TernaryExpr` marks bind-tagged:
            # the arms need the word (`_ternary_arms_need_word`, the ONE
            # predicate both sides ask — emit_exprs' lowering and this scan
            # cannot drift apart), or a `None` arm joined to a word type.
            # Lib/multiprocessing/shared_memory.py's `encoded_value`
            # (`value.encode(_encoding) if isinstance(value, str) else
            # value` beside a `MojoBytes *` declaration) is the measured
            # shape. `_quick_type` here is the same estimate the lowering
            # made; if it cannot answer, this scan answers False and the
            # lowering surfaces its own error when it reaches the expression.
            try:
                _joined = gimple_ctypes.TypeLattice.join(
                    gen._quick_type(v.then_val), gen._quick_type(v.else_val))
                _is_none = getattr(gen, '_is_none_literal', None)
                _none_arm = (_is_none is not None
                             and (_is_none(v.then_val) or _is_none(v.else_val)))
                if ((_none_arm
                        and gimple_ctypes.TypeLattice.is_word(_joined))
                        or _ternary_arms_need_word(gen, v.then_val, v.else_val,
                                                   _joined)):
                    tagged = True
            except Exception:
                pass
        elif (isinstance(v, gimple_ctypes.CallExpr)
              and isinstance(v.func, gimple_ctypes.IdentExpr)
              and v.func.name == 'next' and v.args
              and isinstance(v.args[0], gimple_ctypes.IdentExpr)
              and _tagged_generator_iterable(gen, v.args[0])):
            tagged = True
        elif (isinstance(v, gimple_ctypes.CallExpr)
              and isinstance(v.func, gimple_ctypes.IdentExpr)
              and _as_str(v.func.name) in getattr(gen, '_ret_may_hold_mixed', ())):
            # A call to a mixed-return function: its result IS the tagged
            # word (emit_calls marks it `_word_mark_tagged`, and emit_stmts'
            # `_call_tagged` keeps the box for exactly this shape). Counting
            # it here is what lets a name beside a plain binding (`target =
            # None` then `target = _target_of(...)`) become box-holding --
            # declared `int64_t`, every store boxed by kind -- instead of
            # keeping the container type its inferred declaration chose and
            # meeting the tagged-word refusal at this store.
            tagged = True
    return tagged and not tagged_next_bind_name(gen, name)


def _tagged_generator_iterable(gen, node) -> bool:
    """True iff the `for` iterable `node` is a call of a generator whose value
    slot is a TAGGED word (`mixed_slots`: its yields are of more than one
    kind, so each is boxed), either spelled directly (`for v in g():`) or
    through a local bound once to such a call (`g = gen(); for v in g:`).
    Resolved from `gen._generator_api`, which is built before any body is
    emitted, so the answer does not depend on the order of the lowering."""
    fname = None
    if (isinstance(node, gimple_ctypes.CallExpr)
            and isinstance(node.func, gimple_ctypes.IdentExpr)):
        fname = node.func.name
    elif isinstance(node, gimple_ctypes.IdentExpr):
        params = cur_func_param_set(gen)
        if node.name in params:
            return False
        bound = _local_bindings(gen, node.name)
        if (len(bound) == 1
                and isinstance(bound[0], gimple_ctypes.CallExpr)
                and isinstance(bound[0].func, gimple_ctypes.IdentExpr)):
            fname = bound[0].func.name
    if fname is None:
        return False
    api = (getattr(gen, '_generator_api', None) or {}).get(fname)
    return bool(api) and bool(api.get('mixed_slots')) and gimple_ctypes.TypeLattice.is_word(api.get('value_ctype'))


def tagged_for_target_name(gen, name) -> bool:
    """True iff every binding of `name` in THIS function is a `for name in
    <tagged generator>` loop target (`_tagged_generator_iterable`), so every
    value the name holds is the loop's box, the same tagged word a
    `next(g)` bind holds. Such a name is a copy source for
    `tagged_next_bind_name`: `x = v` inside the loop keeps the box, so
    `print(x)` and `x == None` see the yield's kind (a None yield prints
    None, not 0).

    Sound against a later rebinding: the count of loop targets over `name`
    must equal every binder of `name` (`_local_bindings` answers None for each
    of them, and any plain assignment, tuple target or other binder makes the
    answer False). The loops are found by walking the whole body, so a loop
    emitted after the copy counts too."""
    params = cur_func_param_set(gen)
    if name in params:
        return False
    values = _local_bindings(gen, name)
    if not values or any(v is not None for v in values):
        return False
    loops = 0
    for stmt in (gen._cur_func_body or []):
        for n in _iter_ast(stmt):
            if (isinstance(n, gimple_ctypes.ForStmt)
                    and isinstance(n.target, str)
                    and not for_target_is_tuple(n.target)
                    and for_target_single_name(n.target) == name):
                if not _tagged_generator_iterable(gen, n.iterable):
                    return False
                loops += 1
    return loops == len(values)


def tagged_recv_name(gen, name) -> bool:
    """True iff every binding of `name` in THIS function is `name = yield`
    (an int-valued `yield` used as a value, `__mojo_coro_yield_i`), so every
    value the name holds is the generator's resume word: the None box when the
    generator was resumed by `next()` / `send(None)`, or a bare integer when it
    was sent one. Such a name keeps the box (the caller registers it in
    `_boxed_vals` / `_tagged_word_vals`), so `print(x)` and `x == None` see the
    resume's kind, and `x = yield` after `next(it)` prints None, not 0.

    A bare word and a box are both legal here: a consumer of a tagged name
    renders an unboxed integer as itself (`mojo_repr_boxed`). A name with any
    other binder (a plain store, a copy, a loop target) answers False and the
    bind unwraps as it always did."""
    params = cur_func_param_set(gen)
    if name in params:
        return False
    values = _local_bindings(gen, name)
    if not values:
        return False
    return all(isinstance(v, gimple_ctypes.CallExpr)
               and isinstance(v.func, gimple_ctypes.IdentExpr)
               and v.func.name == '__mojo_coro_yield_i'
               for v in values)


def _walk_func_stmts(stmts: list, visit, into_defs=False):
    """Call `visit` on every statement of a function body, nested bodies
    included. By default a nested `def` is skipped whole (its locals are its
    own); `into_defs=True` also visits the `def` and walks its body, for a
    whole-module scan (the accessor pass wants every `from X import` an
    importer binds, in a `def` body or not)."""
    if not stmts:
        return
    for s in stmts:
        if isinstance(s, gimple_ctypes.FunctionDef) and not into_defs:
            continue
        visit(s)
        for attr in ('then_body', 'else_body', 'body', 'finalbody'):
            _walk_func_stmts(getattr(s, attr, None), visit, into_defs)
        for _c, eb in (getattr(s, 'elifs', None) or ()):
            _walk_func_stmts(eb, visit, into_defs)
        for h in (getattr(s, 'handlers', None) or ()):
            _walk_func_stmts(getattr(h, 'body', None), visit, into_defs)
        # A `match` arm body is an ordinary statement list of THIS function:
        # a capture rebound inside its arm (`case v: v = "hi"`) is a mixed
        # binding exactly like a top-level rebind, and every scan built on
        # this walker (the mixed-scalar / mixed-value box decisions) must
        # see it -- MatchStmt has no `body` attr of its own, so without
        # this the arm bodies were invisible and the capture kept the
        # subject's declared type.
        for _mc in (getattr(s, 'cases', None) or ()):
            _walk_func_stmts(getattr(_mc, 'body', None), visit, into_defs)


def _scalar_mixed_prescan(gen, body) -> tuple:
    """The one pre-scan `mixed_scalar_locals` and `mixed_value_locals` share:
    `(dict_val_types, annotated)` for the function `body`.

    `dict_val_types` maps each `name = {...}` dict literal to its value's
    C type, so a SUBSCRIPT read of it is classified before the literal is
    lowered (`_quick_type` cannot answer that yet); a name bound to two
    different value types is `'mixed'`. `annotated` is every name declared
    with a type annotation -- a deliberate single type, never a mixed name."""
    dict_val_types: dict = {}

    def visit(s):
        if isinstance(s, gimple_ctypes.AssignStmt) \
                and isinstance(s.target, gimple_ctypes.IdentExpr) \
                and isinstance(s.value, gimple_ctypes.DictExpr):
            _name = _as_str(s.target.name)
            _dv = gimple_exprtypes.dict_literal_val_ctype(gen, s.value.pairs)
            _prev = dict_val_types.get(_name)
            if _prev is None:
                dict_val_types[_name] = _dv
            elif _prev != _dv:
                dict_val_types[_name] = 'mixed'

    _walk_func_stmts(body, visit)
    return dict_val_types, annotated_local_names(body)


def mixed_container_locals(gen) -> set:
    """The names in THIS function's body that are assigned values of more
    than one distinct container kind (`MojoDict *` / `MojoList *` /
    `MojoSet *`), which is computed once per function and cached.

    A local rebound to a different container kind is NOT a retyping of one
    slot, it is a name that has held values of no single C type — the exact
    rule `infra_infer._prebound_local_ctypes` states for STRUCTS ("a name
    is recorded only while every pointer-shaped binding of it agrees; a
    disagreement disqualifies it and the int64_t box is the answer"), and
    the same reason `_scan_body_for_local_field_access` refuses to mint
    fields on a name rebound to different node types. A `MojoDict` and a
    `MojoSet` are distinct runtime structs with distinct slot layouts
    (DESIGN.html R2), so no container pointer describes both.

    The consequence is not academic: the store site reads the local's
    DECLARED type, first-decl-wins, so a name first bound to a dict and
    then to a set stayed declared `MojoDict *` and the set store reached
    `_sce_simple_emit`'s container-kind chokepoint — the one that refuses
    rather than reinterpreting one struct's memory as another's — and the
    whole module failed to compile with "cannot coerce MojoSet * to
    MojoDict *". Real: `mojo/backend_gimple/module_gen.py`'s
    `gen_module_impl`, where `_lens` is a dict at line 1257
    (`self._device_launch_lengths.get(_nm) or {}`) and a set at line 6114
    (`_lens = {len(e.elements) for e in _els}`) — one function, one name,
    two container kinds, and the self-host closure could not be generated.

    Answers from `gen._cur_func_body`, which `_reset_func` keeps for
    exactly this kind of "how is this local used?" question (the lambda
    beta-reduction reads it too), so no new AST walk infrastructure is
    introduced. Cached per function because the declaration site asks once
    per newly declared local and a large body has many of those; the cache
    is cleared by `_reset_func`, since local names recycle between
    functions.

    Deliberately NOT consulted for a name assigned a container exactly
    once. That is the overwhelmingly common case, and it keeps its real
    container type — declaring it `int64_t` would send every later read
    through dynamic dispatch for no reason. Only a genuine disagreement
    costs the box."""
    cached = getattr(gen, '_mixed_container_locals', None)
    if cached is not None:
        return cached
    kinds: dict = {}

    def note(name, ctype):
        if ctype in gimple_ctypes._CONTAINER_KIND_TYPES:
            kinds.setdefault(name, set()).add(ctype)

    def walk(stmts):
        for s in (stmts or []):
            if isinstance(s, gimple_ctypes.FunctionDef):
                continue
            if isinstance(s, gimple_ctypes.AssignStmt):
                if isinstance(s.target, gimple_ctypes.IdentExpr):
                    note(s.target.name, gen._quick_type(s.value))
            elif isinstance(s, gimple_ctypes.MultiAssignStmt):
                _mv = gen._quick_type(s.value)
                for t in (s.targets or []):
                    if isinstance(t, gimple_ctypes.IdentExpr):
                        note(t.name, _mv)
            for attr in ('then_body', 'else_body', 'body', 'finalbody'):
                walk(getattr(s, attr, None))
            for _c, eb in (getattr(s, 'elifs', None) or []):
                walk(eb)
            for h in (getattr(s, 'handlers', None) or []):
                walk(getattr(h, 'body', None))
            for _mc in (getattr(s, 'cases', None) or []):
                walk(getattr(_mc, 'body', None))
    walk(gen._cur_func_body)
    # The annotation is the parameter's FIRST binding. A body that stores a
    # different container kind is the same "no single C type" case as a local
    # rebound between two container kinds: `def f(x: list): x = {"a": 1}` was
    # declared `int64_t` by the annotation/body conflict rule but was not in
    # this set, so the return slot kept reading the dict pointer as one kind
    # and printed its address. A LOCAL annotation is deliberately not added:
    # it is a deliberate single type, and `_declare_var` honours it.
    for _pn in (getattr(gen, '_cur_param_ann', None) or {}):
        _pct = gen._cur_param_ann.get(_pn)
        if _as_str(_pct) in gimple_ctypes._CONTAINER_KIND_TYPES:
            kinds.setdefault(_as_str(_pn), set()).add(_as_str(_pct))
    mixed = set()
    for _n, _ks in kinds.items():
        if len(_ks) > 1:
            mixed.add(_n)
    gen._mixed_container_locals = mixed
    return mixed


def _mixed_scalar_int_binding(value) -> bool:
    """Is this binding a REAL integer, not `_quick_type`'s int64_t fallback?

    `int64_t` is also the answer `_quick_type` gives an unresolved name (a
    loop target, an operand it cannot type), so trusting it boxes names that
    only ever hold one real kind: `s = 0.0; s = s + x` became
    {double, int} and its double store was boxed (measured: `test_gimple_
    runner.py`'s `gimple_param_receiving_a_call_result_has_an_element_type`
    printed a pointer as a float, and the string-concat tests allocated one
    box per iteration). Only a numeric LITERAL (or unary sign on one) is a
    provable integer here, which is the same `_is_confident_scalar` rule
    `_infer_local_var_types` applies, reduced to the shapes this scan needs.
    An unprovable int binding simply contributes no kind, so a real mix that
    includes it falls back to the old refusal rather than guessing."""
    if isinstance(value, (gimple_ctypes.IntLiteral, gimple_ctypes.BoolLiteral)):
        return True
    if isinstance(value, gimple_ctypes.UnaryOp) and value.op in ('+', '-'):
        return _mixed_scalar_int_binding(value.operand)
    return False


def _mixed_scalar_binding_kind(gen, value, dict_val_types,
                               func_key: str = '',
                               local_kinds=None) -> str | None:
    """The canonical SCALAR kind of one binding's value: 'int', 'double' or
    'str', or None when the value is not a provable scalar.

    `dict_val_types` is this function's own pre-scan of `name = {..}`
    literal value types, used for a SUBSCRIPT read of such a dict: the scan
    runs before the literal is lowered, so `gen._dict_val_types` does not
    have the entry yet and `_quick_type` would answer its int64_t default.
    An `int64_t` from `_quick_type` is deliberately NOT taken as a STRING or
    FLOAT kind -- it is also that helper's unknown fallback -- but it IS a
    real integer kind here: the box stores a bare int word, so an int beside
    a float/str is exactly the mix the box exists for.

    `func_key` names the function body being scanned. The pre-scan runs
    before the function's locals are emitted, so `gen.var_types` is still
    empty and `_quick_type` answers its `int64_t` fallback for a plain local
    name -- even one whose inferred type (`gen._inferred_var_types`) is
    `_Bool`. That fallback must not be trusted as an integer, but the
    inferred `_Bool` IS provable bool evidence (see the `is_bool` arm below).

    `local_kinds` maps a local proven to hold exactly one scalar kind on ALL
    of its bindings in this function (`_provable_local_scalar_kinds`) to its
    canonical kind. A plain copy (`v = n`) from such a local has that kind,
    where `_quick_type` only answers its ambiguous `int64_t` fallback; the
    arithmetic operand checks recurse through this same function so an
    expression over proven locals (and literals) is proven too, rather than
    trusting `int64_t` for an unknown call result."""
    if value is None:
        return None
    if (isinstance(value, gimple_ctypes.IdentExpr)
            and local_kinds is not None
            and _as_str(value.name) not in (getattr(gen, 'var_types', None) or {})):
        _lk = local_kinds.get(_as_str(value.name))
        if _lk is not None:
            return _lk
    t = None
    try:
        t = gen._quick_type(value)
    except Exception:
        t = None
    if (isinstance(value, gimple_ctypes.IdentExpr)
            and _as_str(value.name) not in (getattr(gen, 'var_types', None) or {})):
        _ivt = (getattr(gen, '_inferred_var_types', None) or {}).get(func_key) or {}
        _it = _as_str(_ivt.get(_as_str(value.name), ''))
        if gimple_ctypes.TypeLattice.is_bool(_it):
            t = _it
    if (isinstance(value, gimple_ctypes.SubscriptExpr)
            and isinstance(value.obj, gimple_ctypes.IdentExpr)):
        _dv = dict_val_types.get(_as_str(value.obj.name))
        if _dv is not None:
            t = _dv
    t = _as_str(t)
    if isinstance(value, gimple_ctypes.UnaryOp) and value.op in ('+', '-'):
        _uk = _mixed_scalar_binding_kind(gen, value.operand, dict_val_types,
                                         func_key, local_kinds)
        if _uk in ('int', 'double'):
            return _uk
    # An ARITHMETIC expression of integer words is an int even when
    # `_quick_type` cannot name it (it answers '' for `n * 2`): a local whose
    # other binding is a string was then seen as str-only and declared
    # `char *`, and the `n * 2` 0 store became NULL — the
    # `flow/14_try_else_finally` `None`-for-0. Checked BEFORE the `not t`
    # early return, and against each operand's own quick type (a parameter or
    # a call result is an integer word; a string operand is not, which keeps
    # `"ab" * 3` out).
    _ak = arith_expr_kind(gen, value)
    if _ak is not None:
        return 'double' if gimple_ctypes.TypeLattice.is_float(_ak) else 'int'
    if isinstance(value, gimple_ctypes.BinaryOp):
        _bop = _as_str(value.op)
        if _bop == '/' or is_scalar_arith_op(_bop):
            _lk = _mixed_scalar_binding_kind(gen, value.left, dict_val_types,
                                             func_key, local_kinds)
            _rk = _mixed_scalar_binding_kind(gen, value.right, dict_val_types,
                                             func_key, local_kinds)
            if _lk in ('int', 'double') and _rk in ('int', 'double'):
                if _bop == '/' or _lk == 'double' or _rk == 'double':
                    return 'double'
                return 'int'
    if not t:
        return None
    if gimple_ctypes.TypeLattice.is_cstr(t):
        return 'str'
    if gimple_ctypes.TypeLattice.is_float(t):
        return 'double'
    if gimple_ctypes.TypeLattice.is_bool(t):
        # `_Bool` is explicit evidence, never `_quick_type`'s `int64_t`
        # fallback, so a binding from a bool-typed NAME (`b = True; v = b`)
        # proves the int/bool kind just as a bool literal does. Without this,
        # `v = b; v = "hi"` saw only `str`, declared `v` from the joined hint
        # and cast the bool store (`(char *)1`), which the first print read
        # as the int `1` (CODEGEN_bool_copy_then_str_rebind_prints_int).
        # The same evidence was already recovered from `_quick_type` for a
        # match capture (`case v:` over a bool subject); this is the plain
        # assignment spelling of it.
        return 'int'
    if (gimple_ctypes.TypeLattice.is_signed(t)
            or gimple_ctypes.TypeLattice.is_unsigned(t)):
        return 'int' if _mixed_scalar_int_binding(value) else None
    return None


def _provable_local_scalar_kinds(gen, body, dict_val_types, func_key: str = '',
                                 annotated=None, skip=None) -> dict:
    """`{local name: 'int' | 'double' | 'str'}` for every local of `body`
    whose EVERY binding is a provable scalar of that one canonical kind.

    The pre-scan runs before locals are emitted, so a plain `v = n` copy
    from a local `n` only quick-types as `_quick_type`'s ambiguous `int64_t`
    fallback and contributed no scalar kind to `mixed_scalar_locals`: a name
    later rebound (`v = n; v = "hi"`) was then seen as str-only, declared
    `char *`, and the first print read n's integer 0 / -3 / 1 as a pointer
    word (CODEGEN_scalar_local_copy_then_rebind_unboxed). A local whose every
    binding is a literal, signed literal, copy of another proven local, or
    arithmetic over proven ones IS evidence, and it is collected here as a
    fixpoint so copy chains resolve in any statement order.

    Sound by construction: a name touched by a binder shape this walk does
    not model (for/with/except/comprehension/walrus/match capture, import,
    nested def, `global`, annotated declaration), or by an expression binding
    anywhere in the body, or a parameter/global/annotated name, is removed
    from the candidates; and a local only enters the map once ALL of its
    bindings classify to the SAME kind. An unknown call result still
    classifies None and therefore never proves anything."""
    if not body:
        return {}
    values: dict = {}
    unknown: set = set()
    for _n in (annotated or ()):
        unknown.add(_as_str(_n))
    for _n in (skip or ()):
        unknown.add(_as_str(_n))
    for _gk in (getattr(gen, '_global_var_types', None) or {}):
        unknown.add(_as_str(_gk))

    def mark_unknown(name):
        _nm = _as_str(name)
        if _nm:
            unknown.add(_nm)

    def add_binding(name, value):
        _nm = _as_str(name)
        if not _nm or _nm in unknown:
            return
        _vals = values.get(_nm)
        if _vals is None:
            values[_nm] = [value]
        else:
            _vals.append(value)

    def mark_target_unknown(target):
        if target is None:
            return
        if isinstance(target, str):
            for _n in for_target_names(target):
                mark_unknown(_n[1:] if _n.startswith('*') else _n)
            return
        if isinstance(target, gimple_ctypes.IdentExpr):
            mark_unknown(target.name)
            return
        for _node in _iter_ast(target):
            if isinstance(_node, gimple_ctypes.IdentExpr):
                mark_unknown(_node.name)

    for s in _each_binding(body, include_defs=True):
        if isinstance(s, gimple_ctypes.AssignStmt):
            _t = s.target
            if getattr(s, 'type_ann', None) is not None:
                mark_target_unknown(_t)
                continue
            if isinstance(_t, gimple_ctypes.IdentExpr):
                add_binding(_t.name, s.value)
            elif (isinstance(_t, gimple_ctypes.TupleExpr)
                    and isinstance(s.value, gimple_ctypes.TupleExpr)
                    and len(_t.elements) == len(s.value.elements)):
                for _i in range(len(_t.elements)):
                    _el = _t.elements[_i]
                    if isinstance(_el, gimple_ctypes.IdentExpr):
                        add_binding(_el.name, s.value.elements[_i])
                    else:
                        mark_target_unknown(_el)
            else:
                mark_target_unknown(_t)
        elif isinstance(s, gimple_ctypes.VarDecl):
            _nm = s.name
            if getattr(s, 'type_ann', None) is not None \
                    or not isinstance(_nm, str) or ',' in _nm:
                if isinstance(_nm, str):
                    for _pn in _nm.split(','):
                        mark_unknown(_pn.strip())
                else:
                    mark_unknown(_nm)
            else:
                add_binding(_nm, s.value)
        elif isinstance(s, gimple_ctypes.AugAssignStmt):
            _t = s.target
            if isinstance(_t, gimple_ctypes.IdentExpr) and not getattr(s, 'type_ann', None):
                add_binding(_t.name, gimple_ctypes.BinaryOp(
                    op=_as_str(s.op)[:-1], left=_t, right=s.value,
                    line=getattr(s, 'line', 0), col=getattr(s, 'col', 0)))
            else:
                mark_target_unknown(_t)
        elif isinstance(s, gimple_ctypes.MultiAssignStmt):
            for _t in (s.targets or []):
                if isinstance(_t, gimple_ctypes.IdentExpr):
                    add_binding(_t.name, s.value)
                else:
                    mark_target_unknown(_t)
        elif isinstance(s, (gimple_ctypes.ForStmt,
                            gimple_ctypes.ComptimeForStmt)):
            mark_target_unknown(getattr(s, 'target', None))
        elif isinstance(s, gimple_ctypes.ComptimeVarStmt):
            mark_target_unknown(getattr(s, 'target', None))
        elif isinstance(s, gimple_ctypes.TryStmt):
            for _h in (getattr(s, 'handlers', None) or ()):
                if getattr(_h, 'name', None):
                    mark_unknown(_h.name)
        elif isinstance(s, gimple_ctypes.WithStmt):
            for _it in (getattr(s, 'items', None) or ()):
                _al = getattr(_it, 'alias', None)
                if _al is not None:
                    mark_target_unknown(_al)
        elif isinstance(s, gimple_ctypes.MatchStmt):
            for _mc in (getattr(s, 'cases', None) or ()):
                for _pat in (getattr(_mc, 'patterns', None) or ()):
                    _pstack = [_pat]
                    while _pstack:
                        _p0 = _pstack.pop()
                        if isinstance(_p0, gimple_ctypes.IdentExpr):
                            mark_unknown(_p0.name)
                        elif isinstance(_p0, gimple_ctypes.BinaryOp):
                            _pstack.append(_p0.right)
                            _pstack.append(_p0.left)
                        elif isinstance(_p0, gimple_ctypes.CallExpr):
                            for _a in (getattr(_p0, 'args', None) or ()):
                                _pstack.append(_a)
                        elif isinstance(_p0, (gimple_ctypes.TupleExpr,
                                              gimple_ctypes.ListExpr)):
                            for _el in (getattr(_p0, 'elements', None) or ()):
                                _pstack.append(_el)
        elif isinstance(s, (gimple_ctypes.FunctionDef,
                            gimple_ctypes.StructDef,
                            gimple_ctypes.TraitDef)):
            mark_unknown(getattr(s, 'name', ''))
        elif isinstance(s, gimple_ctypes.ImportStmt):
            mark_unknown(getattr(s, 'alias', '') or
                         _as_str(getattr(s, 'module', '')).split('.')[0])
            for _mod, _al in (getattr(s, 'extra', None) or ()):
                mark_unknown(_al or _as_str(_mod).split('.')[0])
        elif isinstance(s, gimple_ctypes.FromImportStmt):
            for _name, _al in (getattr(s, 'names', None) or ()):
                mark_unknown(_al or _name)
        elif isinstance(s, (gimple_ctypes.GlobalStmt,
                            gimple_ctypes.NonlocalStmt)):
            for _gn in (getattr(s, 'names', None) or ()):
                mark_unknown(_gn)
        elif isinstance(s, gimple_ctypes.DelStmt):
            for _dt in (getattr(s, 'targets', None) or ()):
                mark_target_unknown(_dt)
    # Expression-position binders (walrus, comprehension loop targets) leak
    # into this function's scope too; the shared sweep is the one the
    # single-store census uses, and any name it names is not proven.
    _expr_bound: set = set()
    for _stmt in (body or []):
        _lbn_compr_targets(_expr_bound, _stmt)
    for _en in _expr_bound:
        mark_unknown(_en)

    proven: dict = {}
    if not values:
        return proven
    for _round in range(len(values) + 1):
        changed = False
        for _nm in values:
            if _nm in unknown or _nm in proven:
                continue
            _ks: set = set()
            _ok = True
            for _v in values[_nm]:
                _k = _mixed_scalar_binding_kind(gen, _v, dict_val_types,
                                                func_key, proven)
                if _k is None:
                    _ok = False
                    break
                _ks.add(_k)
            if _ok and len(_ks) == 1:
                _only = ''
                for _kk in _ks:
                    _only = _kk
                proven[_nm] = _only
                changed = True
        if not changed:
            break
    return proven


def mixed_scalar_locals(gen) -> set:
    """The names in THIS function's body assigned values of more than one
    distinct SCALAR kind (`int`, `double`, `str`), computed once per
    function and cached.

    A Mojo/Python name has one type; a name rebound from a float to a str (or
    an int to a str -- `x = 1; x = "s"` segfaulted, the int stored into a
    `char *` slot) has no single C type. Before this, the store site pinned
    the first binding's C type and every later one was a bare C cast: a
    `double` truncated to an int, a `char *` reinterpreted as a pointer, or a
    `double = char *` that gcc refuses outright. The answer is the runtime
    `MojoBox` (`mojo_box_from_double` / `mojo_box_from_str`), the same
    representation a kind-mixed generator word already uses: the local is
    declared `int64_t`, a float/str store is boxed, an int store stays its
    bare word, and every consumer reads the kind from the box
    (`mojo_repr_boxed`, `mojo_box_word`, `mojo_float_arith_select`).

    The scalar twin of `mixed_container_locals`, and it answers from
    `gen._cur_func_body` for the same reason. Deliberately NOT consulted for
    a name bound once: it keeps its real C type, as always."""
    cached = getattr(gen, '_mixed_scalar_locals', None)
    if cached is not None:
        return cached
    body = gen._cur_func_body
    dict_val_types, annotated = _scalar_mixed_prescan(gen, body)

    kinds: dict = {}

    _func_key = _as_str(getattr(gen, 'current_func_name', ''))
    local_kinds = _provable_local_scalar_kinds(
        gen, body, dict_val_types, _func_key, annotated,
        cur_func_param_set(gen))

    def note(name, value):
        _k = _mixed_scalar_binding_kind(gen, value, dict_val_types, _func_key,
                                        local_kinds)
        if _k is not None:
            _nm = _as_str(name)
            _ks = kinds.get(_nm)
            if _ks is None:
                _ks = set()
                kinds[_nm] = _ks
            _ks.add(_k)

    def visit(s):
        if isinstance(s, gimple_ctypes.AssignStmt):
            if isinstance(s.target, gimple_ctypes.IdentExpr):
                note(s.target.name, s.value)
            elif (isinstance(s.target, gimple_ctypes.TupleExpr)
                    and isinstance(s.value, gimple_ctypes.TupleExpr)
                    and len(s.value.elements) == len(s.target.elements)):
                for _i in range(len(s.target.elements)):
                    _t = s.target.elements[_i]
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        note(_t.name, s.value.elements[_i])
        elif isinstance(s, gimple_ctypes.AugAssignStmt):
            # `n += 5` / `n /= 2`: an augmented store BINDS its target to the
            # operator's result kind, and that is how one local comes to hold
            # an int and then a float (`n = 10; n += 5; ...; n /= 2`), which
            # is exactly the mix this scan exists to box (flow/25's first
            # line printed 15.0). The result kind is the synthetic BinaryOp's.
            if isinstance(s.target, gimple_ctypes.IdentExpr):
                note(s.target.name, gimple_ctypes.BinaryOp(
                    op=_as_str(s.op)[:-1], left=s.target, right=s.value,
                    line=getattr(s, 'line', 0), col=getattr(s, 'col', 0)))
        elif isinstance(s, gimple_ctypes.MultiAssignStmt):
            _mts = s.targets
            if _mts is not None:
                for _t in _mts:
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        note(_t.name, s.value)
        elif isinstance(s, gimple_ctypes.VarDecl):
            if (isinstance(s.name, str) and ',' not in s.name
                    and s.value is not None
                    and getattr(s, 'type_ann', None) is None):
                note(s.name, s.value)
        elif isinstance(s, gimple_ctypes.MatchStmt):
            # A bare capture binds the subject like an assignment of it,
            # so its kind joins the capture name's kinds beside the arm
            # body's rebinds (walked separately above): `case v: v = "hi"`
            # over an int subject is the {int, str} mix the box exists
            # for, exactly like `v = 7; v = "hi"`. Only parameters and
            # module globals are excluded -- for those a bare pattern name
            # is a value pattern and their slot is not this local box.
            _cap_kind = _mixed_scalar_binding_kind(gen, s.subject,
                                                   dict_val_types, _func_key,
                                                   local_kinds)
            if _cap_kind is None:
                try:
                    _cap_qt = _as_str(gen._quick_type(s.subject))
                except Exception:
                    _cap_qt = ''
                if gimple_ctypes.TypeLattice.is_bool(_cap_qt) \
                        or gimple_ctypes.TypeLattice.is_int(_cap_qt):
                    _cap_kind = 'int'
                elif gimple_ctypes.TypeLattice.is_float(_cap_qt):
                    _cap_kind = 'double'
                elif gimple_ctypes.TypeLattice.is_cstr(_cap_qt):
                    _cap_kind = 'str'
            _skip = set(getattr(gen, 'func_param_names', None) or ())
            for _gk in (getattr(gen, '_global_var_types', None) or {}):
                _skip.add(_as_str(_gk))
            for _mc in (getattr(s, 'cases', None) or ()):
                _pstack = list(getattr(_mc, 'patterns', None) or [])
                while _pstack:
                    _p0 = _pstack.pop(0)
                    if (isinstance(_p0, gimple_ctypes.BinaryOp)
                            and _as_str(getattr(_p0, 'op', '')) == '|'):
                        _pstack.insert(0, _p0.right)
                        _pstack.insert(0, _p0.left)
                    elif isinstance(_p0, gimple_ctypes.IdentExpr):
                        _pn = _as_str(_p0.name)
                        if _cap_kind is not None and _pn != '_' and _pn not in _skip:
                            kinds.setdefault(_pn, set()).add(_cap_kind)
                    elif isinstance(_p0, gimple_ctypes.CallExpr):
                        # A class-pattern capture binds the matched
                        # attribute: its kind is that field's kind. Read
                        # from the field table by capture name (the common
                        # `case Op(n)` over field `n`); a capture named
                        # differently from its field contributes nothing
                        # here and the arm's rebinds speak alone.
                        _cls = ''
                        if isinstance(_p0.func, gimple_ctypes.IdentExpr):
                            _cls = _as_str(_p0.func.name)
                        elif isinstance(_p0.func, gimple_ctypes.MemberExpr):
                            _cls = _as_str(getattr(_p0.func, 'member', '') or '')
                        _fields = (getattr(gen, 'struct_field_types', None) or {}).get(_cls) or {}
                        for _sub in (getattr(_p0, 'args', None) or []):
                            if not isinstance(_sub, gimple_ctypes.IdentExpr):
                                continue
                            _pn = _as_str(_sub.name)
                            if _pn == '_' or _pn in _skip or _pn not in _fields:
                                continue
                            _ft = _as_str(_fields.get(_pn))
                            _fk = ''
                            if (gimple_ctypes.TypeLattice.is_bool(_ft)
                                    or gimple_ctypes.TypeLattice.is_signed(_ft)
                                    or gimple_ctypes.TypeLattice.is_unsigned(_ft)):
                                _fk = 'int'
                            elif gimple_ctypes.TypeLattice.is_float(_ft):
                                _fk = 'double'
                            elif gimple_ctypes.TypeLattice.is_cstr(_ft):
                                _fk = 'str'
                            if _fk:
                                kinds.setdefault(_pn, set()).add(_fk)

    _walk_func_stmts(body, visit)

    mixed = set()
    for _n, _ks in kinds.items():
        if len(_ks) > 1 and _n not in annotated:
            mixed.add(_n)
    _nb_key = ''
    if gen._number_locals and gen._current_func_node is not None and gen._current_filename:
        _nb_key = os.path.abspath(_as_str(gen._current_filename)) + ':' + str(gen._current_func_node.line)
    if _nb_key in gen._number_locals:
        # The closure's exact solve saw both kinds (`y = x` for an int parameter `x`, then
        # `y = 0.5`). A name that is only ever added to keeps its C double: a box for each
        # step of `t += x` would be a new allocation each time.
        _stepped: dict = {}
        for _bn in gimple_exprtypes._walk_ast(body):
            if isinstance(_bn, gimple_ctypes.AugAssignStmt) and isinstance(_bn.target, gimple_ctypes.IdentExpr):
                _stepped[_as_str(_bn.target.name)] = 1
        for _nl in gen._number_locals[_nb_key]:
            if _as_str(_nl) not in _stepped and _as_str(_nl) not in annotated:
                mixed.add(_as_str(_nl))
    # A MODULE-LEVEL name is a struct FIELD, not a local: it has its own
    # declared C type and its own reader, neither of which knows the box. The
    # mixed-local rule is the local twin of the parameter rule and stops at
    # the module boundary (`x = 9; x /= 2; print(x)` at top level printed the
    # box's address and `y += 0.5` printed 16, the
    # gimple_float_augmented_assignment_widens_a_module_global row).
    if getattr(gen, '_in_toplevel_gen', False):
        mixed = set()
    gen._mixed_scalar_locals = mixed
    return mixed


def pure_none_locals(gen) -> set:
    """The locals of the function being lowered that are None on EVERY
    binding: each binding is the literal `None`, and no other binding of the
    name exists anywhere in the function (a parameter, a `for`/`with`/walrus
    target, a tuple destructure, an annotated declaration, a `global`, a
    nested def of the same name, or a module global of that name).

    Sound and flow-insensitive, which is what a COPY needs: `arg = p` where
    `p` is in this set stores None on every path, so the copy may be the NULL
    word a pointer slot holds for None (`emit_stmts`' None arm). That is not
    the same question as `emit_exprs.none_only_locals`, which answers a
    membership needle and is deliberately lenient about conditional bindings.
    Every binding form is enumerated by `emit_exprs._names_bound_by`, the same
    walk that function uses. Cached per function (`_reset_func` clears it)."""
    from mojo.backend_gimple import emit_exprs as _gex_pn
    cached = gen._pure_none_names
    if cached is not None:
        return cached
    out: set = set()
    body = gen._cur_func_body
    if body is not None:
        nones: set = set()
        other: set = set(cur_func_param_set(gen))
        other |= set(getattr(gen, '_global_var_types', None) or {})
        for n in gimple_exprtypes._walk_ast(body):
            if (isinstance(n, gimple_ctypes.AssignStmt)
                    and isinstance(n.target, gimple_ctypes.IdentExpr)
                    and _gex_pn._is_none_literal(n.value)):
                nones.add(_as_str(n.target.name))
            elif (isinstance(n, gimple_ctypes.VarDecl)
                    and n.value is not None
                    and _gex_pn._is_none_literal(n.value)
                    and getattr(n, 'type_ann', None) is None):
                nones.add(_as_str(n.name))
            else:
                other |= _gex_pn._names_bound_by(n)
        out = nones - other
    gen._pure_none_names = out
    return out


def mixed_value_locals(gen) -> set:
    """The names in THIS function's body that must be the box-holding word:
    a CONTAINER beside a provable SCALAR (`int` / `double` / `str` / `bool`),
    `None` beside a provable SCALAR or CONTAINER, `None` on every binding, or
    `None` beside a binding the declaration pass could only join to a scalar
    (see `gen._none_box_bodies`); computed once per function and cached.

    The container/scalar twin of `mixed_scalar_locals`, and the case that
    neither of the two existing sets covers: `mixed_container_locals` sees
    only container-vs-container, `mixed_scalar_locals` only scalar-vs-scalar.
    `x = [1, 2]; x = 3` has no single C type, and `resolve_shared`'s
    `_multi_kind_locals` already declares it `int64_t`, but nothing made the
    STORES box by kind or the READS dispatch on the runtime kind, so `print(x)`
    read the stale `MojoList *` after the `x = 3` ran (a SIGSEGV for a program
    CPython runs cleanly).

    A name in this set is a box-holding local (`mixed_box_name`): a container
    store is its bare pointer word, an int store its bare int, and a float,
    str or bool store is boxed by kind, so every consumer -- `print`, `str`,
    `len`, truthiness -- reads the word by kind through the runtime
    dispatchers (`mojo_cstr_or_int_str`, `mojo_len_word`, `mojo_truthy_word`),
    which already recognise every kind this set can hold.

    `None` is in this set for the same reason as a str/float: its bare word 0
    is the integer 0, so a local that is None on one path and a scalar or
    container on another could not answer a membership or dict-key question by
    its VALUE (the static flow state had to pick None whenever ANY path left it
    None). Its store is the shared None box (`mojo_box_none`), which the same
    word-aware consumers read back as kind 'n' — see
    `is_none_needle` (a box-holding local is not answered statically) and
    `mojo_in_dispatch_int` (the runtime's box-aware membership arm).

    An ANNOTATED local is declared as its one type on purpose and is not a
    mixed-kind name (the same exclusion `mixed_scalar_locals` makes) — except
    for the None arms, which exclude annotated and module-global names too. A
    binding whose value is not provably a container or a scalar (None, a
    struct pointer, an unresolved call) contributes no kind, so it cannot
    turn an ordinary container local into a box by itself; a name with such an
    UNPROVEN binding beside `None` joins this set when the DECLARATION pass
    forced its slot to the `int64_t` box (`gen._none_box_bodies`: the joined
    type is a scalar, where None and the integer 0 are one word) and keeps
    its pointer slot, unboxed, when the join answered a pointer (None is the
    NULL that slot already spells)."""
    cached = getattr(gen, '_mixed_value_locals', None)
    if cached is not None:
        return cached
    body = gen._cur_func_body
    dict_val_types, annotated = _scalar_mixed_prescan(gen, body)

    kinds: dict = {}
    # Names with a binding that is neither None nor a provable
    # container/scalar: their other kind is unknown (a str/struct/call
    # handle), so they must NOT be turned into a box just because one
    # binding is None (see the `{'none'}` rule below).
    unproven: set = set()

    _func_key = _as_str(getattr(gen, 'current_func_name', ''))
    local_kinds = _provable_local_scalar_kinds(
        gen, body, dict_val_types, _func_key, annotated,
        cur_func_param_set(gen))

    def note(name, value):
        _nm = _as_str(name)
        _ks = kinds.setdefault(_nm, set())
        try:
            _qt = _as_str(gen._quick_type(value))
        except Exception:
            _qt = ''
        _is_none = (isinstance(value, gimple_ctypes.NoneLiteral) or (
            isinstance(value, gimple_ctypes.IdentExpr)
            and gimple_ctypes.TypeLattice.is_none_type(_as_str(value.name))))
        _is_contain = _qt in gimple_ctypes._CONTAINER_KIND_TYPES
        _is_scalar = _mixed_scalar_binding_kind(
            gen, value, dict_val_types, _func_key, local_kinds) is not None
        if _is_contain:
            _ks.add('container')
        if _is_scalar:
            _ks.add('scalar')
        if not (_is_none or _is_contain or _is_scalar):
            unproven.add(_nm)
        # `x = None` is a binding of a kind of its own: None is the shared
        # None box, not the integer 0, so a name that holds it must be the
        # box-holding word (`mixed_box_name`) whose reads dispatch by kind.
        # Before this, `x = None; print(x)` printed `0` (the None-prints-as-0
        # and None-equals-0 bug, whose doc was deleted with the fix).
        if _is_none:
            _ks.add('none')

    def visit(s):
        if isinstance(s, gimple_ctypes.AssignStmt):
            if isinstance(s.target, gimple_ctypes.IdentExpr):
                note(s.target.name, s.value)
            elif (isinstance(s.target, gimple_ctypes.TupleExpr)
                    and isinstance(s.value, gimple_ctypes.TupleExpr)
                    and len(s.value.elements) == len(s.target.elements)):
                for _i in range(len(s.target.elements)):
                    _t = s.target.elements[_i]
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        note(_t.name, s.value.elements[_i])
            elif isinstance(s.target, gimple_ctypes.TupleExpr):
                # A tuple destructure of a call (`a, b = f(x)`) binds each
                # target to an element whose kind this pass cannot prove.
                # It must still be recorded: otherwise a name bound only to
                # None here and to that element looks None-only, is boxed,
                # and a copy of the box into a container-declared name is
                # refused (`p = None; p, _ = f(); arg = p`).
                for _t in s.target.elements:
                    if isinstance(_t, gimple_ctypes.IdentExpr):
                        _nm = _as_str(_t.name)
                        kinds.setdefault(_nm, set())
                        unproven.add(_nm)
        elif isinstance(s, gimple_ctypes.VarDecl):
            if (isinstance(s.name, str) and ',' not in s.name
                    and s.value is not None
                    and getattr(s, 'type_ann', None) is None):
                note(s.name, s.value)
        elif isinstance(s, gimple_ctypes.MatchStmt):
            # A bare capture binds the subject: note it like the assignment
            # it is, so a capture of a scalar rebound to a container in the
            # arm (or the reverse) is the container-beside-scalar box. A
            # bool-typed subject is a scalar even when the literal-shaped
            # classifier above cannot prove it from the name alone.
            _skip = set(getattr(gen, 'func_param_names', None) or ())
            for _gk in (getattr(gen, '_global_var_types', None) or {}):
                _skip.add(_as_str(_gk))
            try:
                _cap_qt = _as_str(gen._quick_type(s.subject))
            except Exception:
                _cap_qt = ''
            for _mc in (getattr(s, 'cases', None) or ()):
                _pstack = list(getattr(_mc, 'patterns', None) or [])
                while _pstack:
                    _p0 = _pstack.pop(0)
                    if (isinstance(_p0, gimple_ctypes.BinaryOp)
                            and _as_str(getattr(_p0, 'op', '')) == '|'):
                        _pstack.insert(0, _p0.right)
                        _pstack.insert(0, _p0.left)
                    elif isinstance(_p0, gimple_ctypes.IdentExpr):
                        _pn = _as_str(_p0.name)
                        if _pn != '_' and _pn not in _skip:
                            note(_pn, s.subject)
                            if gimple_ctypes.TypeLattice.is_bool(_cap_qt):
                                kinds.setdefault(_pn, set()).add('scalar')
                                unproven.discard(_pn)
                    elif isinstance(_p0, gimple_ctypes.CallExpr):
                        # A class-pattern capture binds the matched
                        # attribute: record that field's kind (container
                        # or scalar) for the capture name when it is read
                        # from the field table by name, as in
                        # `mixed_scalar_locals`.
                        _cls = ''
                        if isinstance(_p0.func, gimple_ctypes.IdentExpr):
                            _cls = _as_str(_p0.func.name)
                        elif isinstance(_p0.func, gimple_ctypes.MemberExpr):
                            _cls = _as_str(getattr(_p0.func, 'member', '') or '')
                        _fields = (getattr(gen, 'struct_field_types', None) or {}).get(_cls) or {}
                        for _sub in (getattr(_p0, 'args', None) or []):
                            if not isinstance(_sub, gimple_ctypes.IdentExpr):
                                continue
                            _pn = _as_str(_sub.name)
                            if _pn == '_' or _pn in _skip or _pn not in _fields:
                                continue
                            _ft = _as_str(_fields.get(_pn))
                            if _ft in gimple_ctypes._CONTAINER_KIND_TYPES:
                                kinds.setdefault(_pn, set()).add('container')
                            elif (gimple_ctypes.TypeLattice.is_bool(_ft)
                                    or gimple_ctypes.TypeLattice.is_signed(_ft)
                                    or gimple_ctypes.TypeLattice.is_unsigned(_ft)
                                    or gimple_ctypes.TypeLattice.is_float(_ft)
                                    or gimple_ctypes.TypeLattice.is_cstr(_ft)):
                                kinds.setdefault(_pn, set()).add('scalar')
                            else:
                                kinds.setdefault(_pn, set())
                                unproven.add(_pn)

    _walk_func_stmts(body, visit)

    mixed = set()
    for _n, _ks in kinds.items():
        # A name bound to `None` beside one other provable kind is the
        # box-holding word: None is the shared None box, so it stays distinct
        # from the integer 0 on every path (see the {'none','scalar'} and
        # {'none','container'} arms below). Module globals are excluded
        # outright: their cross-function type is the module field's, not a
        # local box (`x = None` then `global x; x = "abc"` must stay a
        # `char *` field). A name whose other binding this walk cannot prove
        # is joined by the DECLARATION's own verdict below
        # (`gen._none_box_bodies`), which is the only side that can tell a
        # scalar slot (the box is required) from a pointer one (None is NULL
        # there, and the pointer slot stays).
        if (_ks == {'none'} and _n not in annotated
                and _n not in unproven
                and _n not in (getattr(gen, '_global_var_types', None) or {})):
            mixed.add(_n)
        elif _ks == {'container', 'scalar'} and _n not in annotated:
            mixed.add(_n)
        elif (_ks == {'none', 'scalar'} and _n not in annotated
                and _n not in unproven
                and _n not in (getattr(gen, '_global_var_types', None) or {})):
            # None beside a provable scalar: the first binding is `None`, a
            # later one an int/float/str literal (or the reverse). The bare
            # `int64_t` word for None is 0 -- the same bits as the integer 0
            # -- so a membership test on the local (`n in ["a", 1]`) cannot
            # tell which path ran: the static flow state is forced to answer
            # "None" whenever ANY path leaves the local None, which is wrong
            # on every path that reassigned it (and answering "int" is wrong
            # on the None path). Box the None side by kind instead, exactly
            # as the container-beside-scalar arm above boxes its scalar side:
            # the local then holds the shared None box or an int box, and the
            # word-aware consumers (`mojo_in_dispatch_int`, `mojo_box_word`,
            # `mojo_repr_boxed`) answer from the runtime kind. This is the
            # value-level fix the flow-sensitive join tracking needs; a
            # static classification cannot be right for both paths.
            mixed.add(_n)
        elif (_ks == {'none', 'container'} and _n not in annotated
                and _n not in (getattr(gen, '_global_var_types', None) or {})):
            # None beside a CONTAINER (`x = None` then `if cond: x = []`).
            # Same reason as the scalar arm above: the static flow state
            # claims None on the container path, so `x in [[1], None]`
            # answered False where CPython says True. The box carries both
            # kinds already -- a container store is its bare pointer word
            # (`box_word_value`'s container arm), which `mojo_len_word`,
            # `mojo_cstr_or_int_str` and `mojo_in_dispatch_int` all read back
            # by kind, exactly as the container-beside-scalar arm relies on.
            mixed.add(_n)
    # The declaration's own None-box verdict for this body: names bound to
    # `None` beside a binding the pre-pass cannot prove is a POINTER, whose
    # slot `_infer_local_var_types_core` therefore forced to the `int64_t`
    # box. The two sides must agree exactly — a name declared a word by that
    # rule but not box-holding here would store its None as the bare 0 the
    # rule exists to rule out, so this is the BIND half of one decision rather
    # than a second, independently-drifting scan. Keyed by body identity
    # because that is what the declaration pass and this emission share (see
    # `_none_box_bodies` there).
    _nb_tbl = getattr(gen, '_none_box_bodies', None)
    if _nb_tbl is not None:
        _nb_names = _nb_tbl.get(gimple_exprtypes._nid(body))
        if _nb_names is not None:
            # `_as_set`, not `set(...)`: the value read back out of an untyped
            # dict is a word on the self-hosted path, and `set(<word>)` is
            # "set of int64_t" there (the reason `_as_set` exists).
            mixed |= _as_set(_nb_names)
    # A PARAMETER whose annotation the body contradicts is the same
    # box-holding word, with the annotation as its first binding. Its reads
    # must dispatch by kind exactly like a local's (print/str go through
    # `_repr_boxed_container`, arithmetic through the box helpers), so it
    # joins this set even though no body ASSIGNMENT alone would have made it
    # mixed. The annotation itself is not a `VarDecl` with `type_ann`, so the
    # `annotated` exclusion above does not apply to it.
    mixed |= boxed_param_names(gen)
    gen._mixed_value_locals = mixed
    return mixed


def boxed_param_names(gen) -> set:
    """The parameters of the function being lowered whose ANNOTATION the body
    contradicts, so the slot is the tagged `int64_t` word rather than the
    annotation's C type.

    `_param_ctype` already made that declaration decision (`funcs_shared`);
    this is the body-side half: a box name must have every store boxed by
    kind and every read dispatched by kind, exactly like a local the body
    itself rebinds (`mixed_value_locals`). Computed from the SAME
    `param_annotation_conflicts` rule the resolver uses, so the declaration
    and the stores cannot disagree about which parameters are boxed.

    Only the two categories that need a box are included. A
    container-vs-container disagreement is already a bare word in both arms
    (`mixed_container_locals`), and a same-family numeric rebinding is
    deliberately not a conflict, so neither needs the runtime tag.

    The UNANNOTATED parameters of the same function go through the rule's
    annotation-less twin (`untyped_param_mixed_kinds`) from
    `_cur_untyped_params`, the name set `_reset_func` built from the same
    params list: a body that binds one kind beside a read of another is the
    same box-holding word with no annotation half, and its slot is already
    the `int64_t` word `_param_ctype` declared, so the stores and reads must
    take the same by-kind representation or the call site's box and the
    body's read would be two spellings of one value.

    An UNANNOTATED parameter declared `= None` is the box for the other
    reason: None and the integer 0 are the same `int64_t` bits, so the slot
    must hold the shared None box (`_reset_func`'s `_cur_default_none_params`,
    selected by `infra_infer.param_default_none_names`)."""
    cached = getattr(gen, '_cur_boxed_params', None)
    if cached is not None:
        return cached
    out: set = set()
    for _pn in (getattr(gen, '_cur_param_ann', None) or {}):
        _pct = gen._cur_param_ann.get(_pn)
        try:
            _conf = param_annotation_conflicts(gen, _as_str(_pn), _pct,
                                              gen._cur_func_body)
        except Exception:
            _conf = None
        if _conf == 'value' or _conf == 'scalar':
            out.add(_as_str(_pn))
    _cur_pdefs = getattr(gen, '_cur_param_defaults', None)
    for _pn in (getattr(gen, '_cur_untyped_params', None) or ()):
        try:
            _conf = untyped_param_mixed_kinds(
                gen, _as_str(_pn), gen._cur_func_body, _cur_pdefs)
        except Exception:
            _conf = None
        if _conf is not None:
            out.add(_as_str(_pn))
    # A parameter declared `= None` is a box-holding word too (see
    # `_reset_func`): its reads dispatch on the box's kind.
    out |= set(getattr(gen, '_cur_default_none_params', ()) or ())
    # A parameter stored into a MIXED field of its own struct
    # (`collect_mixed_field_param_names`): the call site boxes its argument by
    # kind, so the body's slot holds a box and every read must dispatch on it.
    out |= set(getattr(gen, '_cur_mixed_field_params', ()) or ())
    gen._cur_boxed_params = out
    return out


def _self_field_stores(node, out: list) -> None:
    """Append `(field, value node)` for every `self.<field> = <value>` under
    `node` (a statement, a list of statements, or a nested block).

    One flat `_walk_ast`, not a recursion over `dataclasses.fields`: the compiled
    compiler has no dataclass reflection, so there the recursion saw the
    statement list and nothing under it, found no store, and every `None` field
    store was the bare word 0."""
    for n in gimple_exprtypes._walk_ast(node):
        if isinstance(n, gimple_ctypes.AssignStmt):
            t = n.target
            if isinstance(t, gimple_ctypes.MemberExpr) \
                    and isinstance(t.obj, gimple_ctypes.IdentExpr) \
                    and t.obj.name == 'self':
                out.append((t.member, n.value))


# The value classes of GIR stage 5c ("DECISION"): what a slot can hold
# decides how `None` is spelled in it. A bitmask per (callee, parameter), keyed
# by one flat string so the table has no tuple key.
_PV_REFS = 1       # a struct pointer, str, list, dict, set, bytes, ...
_PV_SCALAR = 2     # an int, float or bool
_PV_UNKNOWN = 4    # an argument whose kind nothing here proves
_PV_SEP = '\x1f'


# The four constants above as FUNCTIONS: a module-level int / str is not reliably readable in
# the self-hosted compiler, so `bits == _PV_REFS` never held there and `param_value_class`
# answered 'unknown' for every parameter (classes_12: `Node.next`'s `=None` parameter lost its
# refs-only evidence).
def _pv_refs() -> int:
    return 1


def _pv_scalar() -> int:
    return 2


def _pv_unknown() -> int:
    return 4


def _pv_sep() -> str:
    return '\x1f'
# Builtins whose RESULT is always a number or bool, whatever the argument is.
# `value_class_of` uses these so `return len(xs)` beside `return None` proves
# the scalar half of the slot (GIR stage 5c's "next, in order" item 1).
# A builtin that can return a str (`chr`, `bin`, `hex`, `oct`, `str`, `repr`,
# `min`/`max` over strings) is deliberately absent.
_PV_SCALAR_BUILTINS = frozenset({
    'len', 'int', 'float', 'bool', 'abs', 'ord', 'hash', 'id', 'round', 'sum',
})
# The arithmetic operators whose two proven-scalar operands are a scalar; `/`
# is always a scalar (Python's true division answers a float).
_PV_SCALAR_BINOPS = SCALAR_ARITH_OPS   # one definition: mojo.middle.infra_infer


def _pv_is_scalar_binop(op) -> bool:
    """`op in SCALAR_ARITH_OPS`, asked through `infra_infer.is_scalar_arith_op`
    (a call, not a read of the module-level alias above): in the self-hosted
    compiler the alias is a global bound from another module's frozenset and
    `op in <alias>` answered False for `*`, so `return n * 10` had no scalar
    arm and `only_some` (params/32) lost its `return None` epilogue."""
    return is_scalar_arith_op(op)
# Builtin callees whose result is always a REFERENCE (a str/bytes/container:
# never None, never a scalar), by dotted name. `os.path.*` is spelled as a
# MemberExpr chain at this layer, so the callee is matched by its full name;
# the members are the same ones `mojo.middle.exprtypes` types as `char *` /
# `MojoList *` (join/basename/dirname/splitext/normpath/abspath/realpath are
# strings, split is a list), stated there in its two CallExpr arms. A callee
# that is a function DEFINED in this unit is not listed here -- its declared
# or inferred return type answers instead (`_pv_func_result_class`).
_PV_REF_CALLS = frozenset({
    'str', 'String', 'repr', 'bytes', 'bytearray', 'chr', 'bin', 'hex', 'oct',
    'list', 'tuple', 'dict', 'set', 'sorted', 'map', 'filter',
    'os.path.join', 'os.path.basename', 'os.path.dirname',
    'os.path.splitext', 'os.path.normpath', 'os.path.abspath',
    'os.path.realpath', 'os.path.split',
})


def param_value_key(func_name, param_name) -> str:
    """The flat key of one parameter in `gen._param_value_obs`."""
    return _as_str(func_name) + _pv_sep() + _as_str(param_name)


def param_value_class(gen, func_name, param_name) -> str:
    """What an UNANNOTATED parameter receives at its call sites, as `'refs'`,
    `'scalar'` or `'unknown'` (GIR stage 5c).

    `None` arguments (and a padded `= None` default) are ignored: they say
    nothing about the kind of the non-`None` values. `'refs'` means every
    other call site passes a reference, `'scalar'` that every one passes an
    int/float/bool. BOTH kinds is `'mixed'`: evidence of more than one kind,
    so the slot is the tagged word (the box) and its reads dispatch by kind.
    `'unknown'` is rule 3's silence: no observation, or an argument whose
    kind nothing proves. `func_name` is the callee key the
    call-site pass records under: the bare name for a free function,
    `<Struct>_<method>` for a method (a constructor is `<Struct>___init__`)."""
    obs: dict = _as_dict(getattr(gen, '_param_value_obs', None) or {})
    if len(obs) == 0:
        return 'unknown'
    _pvk = param_value_key(func_name, param_name)
    bits: int = 0
    if _pvk in obs:
        bits = _as_int(obs[_pvk])
    if bits == _pv_refs():
        return 'refs'
    if bits == _pv_scalar():
        return 'scalar'
    # BOTH kinds at the call sites (`push(1)` and `push("x")`): the slot is
    # the DynWord/box, not "no evidence". Rule 3's silence is for a parameter
    # with NO informative argument, which is the `_PV_UNKNOWN`-only case below.
    if (bits & _pv_refs()) and (bits & _pv_scalar()):
        return 'mixed'
    return 'unknown'


def _pv_type_class(t) -> str:
    """The value class a C type spelling proves: `'refs'`, `'scalar'`, or
    `'unknown'` (the `int64_t` word is also the default for "cannot tell")."""
    t = _as_str(t)
    if not t:
        return 'unknown'
    if gimple_ctypes.TypeLattice.is_double(t) or gimple_ctypes.TypeLattice.is_float(t):
        return 'scalar'
    if gimple_ctypes.TypeLattice.ends_in_star(t):
        return 'refs'
    return 'unknown'


def _pv_var_type(gen, caller_key, name) -> str:
    """The C type of local `name` in `caller_key`: the inference table's
    answer, else the struct a plain `name = Struct(...)` binding proves (the
    inference has not typed module-level code yet when this pass runs), else a
    module global."""
    n = _as_str(name)
    t = (getattr(gen, '_inferred_var_types', None) or {}).get(
        _as_str(caller_key), {}).get(n)
    if not t:
        t = (getattr(gen, '_pv_local_structs', None) or {}).get(
            _as_str(caller_key), {}).get(n)
    if not t:
        t = (getattr(gen, '_global_var_types', None) or {}).get(n)
    return _as_str(t)


def _pv_bind_local_structs(node, structs: dict, out: dict,
                           owner_struct=None, field_types=None) -> None:
    """Record `name -> '<Struct> *'` for every `name = Struct(...)` under
    `node`, not descending into a nested `def`/`class`; a name bound to two
    different structs is dropped (`''`). Also follows `name = self.<field>`
    and `name = <known local>.<field>` when the field's declared type is a
    struct pointer (`cur = self.head; cur = cur.next`), which is the receiver
    a later `cur.value` field read needs. `field_types` is
    `gen.struct_field_types`; `owner_struct` is the enclosing struct.

    Flat `_walk_ast` plus a set of the nodes that sit inside a nested
    definition, not a recursion over `dataclasses.fields`: the compiled compiler
    has no dataclass reflection (see `_self_field_stores`)."""
    nodes: list = gimple_exprtypes._walk_ast(node)
    inside: set = set()
    for n in nodes:
        if isinstance(n, (gimple_ctypes.FunctionDef, gimple_ctypes.StructDef)):
            for k in gimple_exprtypes._walk_ast(n):
                if k is not n:
                    inside.add(gimple_exprtypes._nid(k))
    for n in nodes:
        if gimple_exprtypes._nid(n) in inside:
            continue
        if isinstance(n, gimple_ctypes.AssignStmt) \
                and isinstance(n.target, gimple_ctypes.IdentExpr) \
                and isinstance(n.value, gimple_ctypes.CallExpr) \
                and isinstance(n.value.func, gimple_ctypes.IdentExpr) \
                and _as_str(n.value.func.name) in structs:
            nm = _as_str(n.target.name)
            ty = _as_str(n.value.func.name) + ' *'
            if nm in out and out[nm] != ty:
                out[nm] = ''
            else:
                out[nm] = ty
        elif isinstance(n, gimple_ctypes.AssignStmt) \
                and isinstance(n.target, gimple_ctypes.IdentExpr) \
                and isinstance(n.value, gimple_ctypes.MemberExpr) \
                and isinstance(n.value.obj, gimple_ctypes.IdentExpr):
            _recv = _as_str(n.value.obj.name)
            _rs = _as_str(owner_struct) if _recv == 'self' else ''
            if not _rs:
                _rt = _as_str(out.get(_recv, ''))
                if gimple_ctypes.TypeLattice.ends_in_star(_rt):
                    _rs = _rt[:-2]
            if _rs:
                _ft = _as_str((_as_dict((field_types or {}).get(_rs) or {})).get(
                    _as_str(n.value.member)))
                if not _ft or not gimple_ctypes.TypeLattice.ends_in_star(_ft):
                    # The field is a WORD by usage inference (`head` is None or
                    # a `Node(...)`, so its C type is the int64_t default). The
                    # STRUCT it points at is still recoverable from the
                    # constructor store that created it, and that is the owner
                    # `cur.value` needs.
                    _ost = structs.get(_rs)
                    if _ost is not None:
                        for _om in (getattr(_ost, 'methods', None) or []):
                            _ofs: list = []
                            _self_field_stores(getattr(_om, 'body', []), _ofs)
                            for _ofi in range(len(_ofs)):
                                if _as_str(_ofs[_ofi][0]) != _as_str(n.value.member):
                                    continue
                                _ofv = _ofs[_ofi][1]
                                if isinstance(_ofv, gimple_ctypes.CallExpr) \
                                        and isinstance(_ofv.func, gimple_ctypes.IdentExpr) \
                                        and _as_str(_ofv.func.name) in structs:
                                    _ft = _as_str(_ofv.func.name) + ' *'
                if _ft and gimple_ctypes.TypeLattice.ends_in_star(_ft):
                    _nm2 = _as_str(n.target.name)
                    if _nm2 in out and out[_nm2] != _ft:
                        out[_nm2] = ''
                    else:
                        out[_nm2] = _ft


def _pv_dotted_callee(func) -> str:
    """The dotted name of a call's callee (`os.path.join`), or '' when it is not a plain name chain.

    A bare name is an IdentExpr; an attribute chain is nested MemberExprs
    ending in one. Anything else (a call result, a subscript) has no name."""
    if isinstance(func, gimple_ctypes.IdentExpr):
        return _as_str(func.name)
    if not isinstance(func, gimple_ctypes.MemberExpr):
        return ''
    head = _pv_dotted_callee(func.obj)
    if head == '':
        return ''
    return head + '.' + _as_str(func.member)


def _pv_func_result_class(gen, callee) -> str:
    """The value class a callee's RETURN TYPE proves for its call result.

    A function defined in this unit publishes a C return type (its annotation,
    or the whole-module inference): `char *` / `... *` is a reference, and
    `double`/`float` is a scalar. That is the general answer for `self.<f> =
    make(...)` where `make` returns a str; only BUILTINS, which have no
    FunctionDef here, need the `_PV_REF_CALLS` table. An int64_t answer is
    silence, not ``scalar``: it is also the spelling of the generic word (the
    box), exactly the ambiguity `_pv_type_class` documents."""
    try:
        _rt = gen._func_return_type_for_call(_as_str(callee), '')
    except (AttributeError, KeyError, TypeError):
        return 'unknown'
    return _pv_type_class(_as_str(_rt or ''))


def _pv_annotation_class(gen, caller_key, param_name) -> str:
    """The value class a parameter's ANNOTATION proves.

    `collect_param_value_obs` deliberately records no call-site kind for an
    annotated parameter -- the annotation IS the representation decision. But
    a field store `self.<f> = <param>` still needs that parameter's kind, and
    `param_value_class` only answers for unannotated slots, so without this
    arm such a store was `unknown` and the field kept the None BOX instead of
    the NULL word (`self.name = None` then `set_name("abc")` left
    `self.name is None` False).

    Deliberately conservative about structs: `param_annotation_ctype` knows
    only the builtin `_TYPE_MAP`, so a user type resolves to `int64_t` there
    and the `_pv_structs` membership test is what proves those are references.
    `object` is excluded first, because "any value" is not a representation
    decision (its call sites decide)."""
    _anns = _as_dict(getattr(gen, '_pv_param_ann', None) or {})
    _ck = _as_str(caller_key)
    if _ck not in _anns:
        return 'unknown'
    _per = _as_dict(_anns[_ck])
    _pn = _as_str(param_name)
    if _pn not in _per:
        return 'unknown'
    _ann = _as_str(_per[_pn]).strip()
    if not _ann or _ann == 'object':
        return 'unknown'
    # `is_scalar_annotation` covers the Python spellings (`int`/`float`/`bool`,
    # via `_PY_SCALAR_ANNOTATIONS` in types.py) and the Mojo ones through
    # `_TYPE_MAP`; spelling the tuple here is what the type-string ratchet
    # counts, and a second copy of the vocabulary would drift from it.
    if gimple_ctypes.is_scalar_annotation(_ann):
        return 'scalar'
    if _ann in _as_dict(getattr(gen, '_pv_structs', None) or {}):
        return 'refs'
    _ct = _as_str(gimple_ctypes.param_annotation_ctype(_ann))
    if gimple_ctypes.TypeLattice.ends_in_star(_ct):
        return 'refs'
    return 'unknown'


def value_class_of(gen, node, caller_key, caller_struct, depth) -> str:
    """The value class of one expression evaluated inside `caller_key` (a
    callee key, `'<toplevel>'` for module code), owned by struct
    `caller_struct` or None: `'none'`, `'refs'`, `'scalar'`, `'mixed'` (both
    kinds, the tagged word) or `'unknown'` (no evidence).

    Only shapes that PROVE a kind answer; everything else is `'unknown'`,
    which is silence rather than a second kind (the same discipline the
    old literal-only store scan had)."""
    if node is None:
        return 'unknown'
    if is_none_literal_expr(node):
        return 'none'
    if isinstance(node, gimple_ctypes.UnaryOp) \
            and _as_str(node.op) in ('-', '+') \
            and isinstance(node.operand, (gimple_ctypes.IntLiteral,
                                          gimple_ctypes.FloatLiteral)):
        return 'scalar'
    if isinstance(node, (gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral,
                         gimple_ctypes.BoolLiteral)):
        return 'scalar'
    if isinstance(node, (gimple_ctypes.StringLiteral, gimple_ctypes.ListExpr,
                         gimple_ctypes.DictExpr, gimple_ctypes.SetExpr,
                         gimple_ctypes.TupleExpr, gimple_ctypes.Comprehension)):
        return 'refs'
    # Shapes that are provably a scalar with NO type information: a comparison
    # and `not x` are bools, `/` is a float, and a ternary with two scalar
    # branches is a scalar. These widen the evidence for a return/field/param
    # slot whose other arm is `None` (GIR stage 5c's item 1).
    if isinstance(node, gimple_ctypes.CompareChain):
        return 'scalar'
    if isinstance(node, gimple_ctypes.UnaryOp):
        _op = _as_str(node.op)
        if _op in ('-', '+') and isinstance(
                node.operand, (gimple_ctypes.IntLiteral,
                               gimple_ctypes.FloatLiteral)):
            return 'scalar'
        if _op == 'not':
            return 'scalar'
    if gen is None:
        return 'unknown'
    if isinstance(node, gimple_ctypes.BinaryOp):
        _op = _as_str(node.op)
        if _op == '/':
            return 'scalar'
        if _pv_is_scalar_binop(_op):
            # Each operand's class is bound to a str name and compared through
            # `_as_str`: the recursive answers are untyped words self-hosted.
            _bl: str = _as_str(value_class_of(gen, node.left, caller_key, caller_struct, depth))
            _br: str = _as_str(value_class_of(gen, node.right, caller_key, caller_struct, depth))
            if _bl == 'scalar' and _br == 'scalar':
                return 'scalar'
        return 'unknown'
    if isinstance(node, gimple_ctypes.TernaryExpr):
        _tl: str = _as_str(value_class_of(gen, node.then_val, caller_key, caller_struct, depth))
        _tr: str = _as_str(value_class_of(gen, node.else_val, caller_key, caller_struct, depth))
        if _tl == 'scalar' and _tr == 'scalar':
            return 'scalar'
        return 'unknown'
    structs = getattr(gen, '_pv_structs', None) or {}
    if isinstance(node, gimple_ctypes.CallExpr):
        if _pv_dotted_callee(node.func) in _PV_REF_CALLS:
            return 'refs'
        if isinstance(node.func, gimple_ctypes.IdentExpr):
            _cn = _as_str(node.func.name)
            if _cn in _PV_SCALAR_BUILTINS:
                return 'scalar'
            if _cn in structs:
                return 'refs'
            # A user function's return type: `-> str` is `char *` (a
            # reference), `-> float` a scalar, a struct/container result a
            # `... *`. `self.<f> = make(...)` used to be `unknown`, so the
            # field kept the None box and `self.<f> is None` was False.
            _rc = _pv_func_result_class(gen, _cn)
            if _rc != 'unknown':
                return _rc
        return 'unknown'
    if isinstance(node, gimple_ctypes.IdentExpr):
        n = _as_str(node.name)
        if n == 'self' and caller_struct:
            return 'refs'
        pnames = (getattr(gen, '_pv_param_names', None) or {}).get(_as_str(caller_key))
        if pnames and n in pnames:
            _pc = param_value_class(gen, caller_key, n)
            if _pc != 'unknown':
                return _pc
            # An ANNOTATED parameter has no call-site observation (the
            # annotation is the decision); its declared type still proves
            # the kind of a `self.<f> = <param>` store.
            return _pv_annotation_class(gen, caller_key, n)
        # A plain scalar local (`x = 5` bound once) proves a scalar kind from
        # its body binding, where `_mixed_scalar_locals` deliberately stays
        # silent (it only answers the multi-kind box case). Without this a call
        # site `c.put(x)` over such a local went `unknown` and the field kept
        # its refs-only word.
        # Presence tests over a DECLARED `dict` field (gimple_codegen), not
        # `getattr(.., None) or {}` + `.get(key, {})`: a miss is the boxed None on
        # the self-hosted path, and an undeclared `_pv_*` attribute never met its
        # reader there (see `_pv_structs`).
        _lks: dict = _as_dict(gen._pv_local_scalar_kinds)
        _ck: str = _as_str(caller_key)
        if _ck in _lks and n in _as_dict(_lks[_ck]):
            # The table records the binding's SCALAR kind spelling
            # ('int'/'double'/'str'). Only the numeric kinds are the
            # `'scalar'` value class; a `str` local is a REFERENCE, and
            # calling it scalar made a param receiving it beside a str
            # literal look mixed (`rename(s)`/`rename("")`) and boxed it.
            _lk = _as_str(_as_dict(_lks[_ck])[n])
            if _lk == 'str':
                return 'refs'
            return 'scalar'
        return _pv_type_class(_pv_var_type(gen, caller_key, n))
    if isinstance(node, gimple_ctypes.MemberExpr) \
            and isinstance(node.obj, gimple_ctypes.IdentExpr):
        on = _as_str(node.obj.name)
        owner = None
        if on == 'self':
            owner = caller_struct
        else:
            t = _pv_var_type(gen, caller_key, on)
            # A local bound from a struct FIELD (`cur = self.head`) is typed
            # `int64_t` by the word-inference but its STRUCT is recorded in
            # `_pv_local_structs`; that is the owner a `cur.value` read needs.
            _lst = _as_str((_as_dict((getattr(gen, '_pv_local_structs', None) or {}).get(
                _as_str(caller_key)) or {})).get(on))
            if _lst and gimple_ctypes.TypeLattice.ends_in_star(_lst):
                t = _lst
            if t and gimple_ctypes.TypeLattice.ends_in_star(t):
                owner = t[:-2]
        if owner and _as_str(owner) in structs:
            return field_value_class(gen, _as_str(owner), _as_str(node.member), depth)
    return 'unknown'


def _field_store_classes(gen, struct, field_name, depth) -> list:
    """The value class of every `self.<field_name> = <value>` store in
    `struct`'s methods (one entry per store)."""
    classes: list = []
    sname = _as_str(struct.name)
    for m in getattr(struct, 'methods', []) or []:
        found: list = []
        _self_field_stores(getattr(m, 'body', []), found)
        ckey = sname + '_' + _as_str(m.name)
        for i in range(len(found)):
            if _as_str(found[i][0]) != field_name:
                continue
            classes.append(value_class_of(gen, found[i][1], ckey, sname, depth + 1))
    return classes


def field_value_class(gen, struct_name, field_name, depth) -> str:
    """What a struct field's NON-`None` stores are: `'refs'`, `'scalar'` or
    `'unknown'` (no store, a store of unproven kind, or both kinds). The
    recursion is bounded by `depth` because a field may be stored from
    another field of the same struct."""
    if depth > 3:
        return 'unknown'
    structs = getattr(gen, '_pv_structs', None) or {}
    struct = structs.get(_as_str(struct_name))
    if struct is None:
        return 'unknown'
    classes = _field_store_classes(gen, struct, _as_str(field_name), depth)
    saw_refs = False
    saw_scalar = False
    saw_mixed = False
    for c in classes:
        if c == 'refs':
            saw_refs = True
        elif c == 'scalar':
            saw_scalar = True
        elif c == 'mixed':
            saw_mixed = True
        elif c != 'none':
            return 'unknown'
    if saw_mixed or (saw_refs and saw_scalar):
        # The field holds values of more than one kind; the box is the only
        # representation whose reads dispatch on what is actually there.
        return 'mixed'
    if saw_refs:
        return 'refs'
    if saw_scalar:
        return 'scalar'
    return 'unknown'


def struct_member_none_store(gen, struct, field_name) -> int:
    """Does any method of `struct` store a maybe-None-box word into
    `field_name` (`self.<field_name> = <value>`)? Returns 2, 1 or 0.

    Two evidences, per store: the stored expression is a parameter
    DECLARED `=None` (`param_default_is_none`) -- 2, because a forwarded
    `=None` parameter's `_pv` class is `unknown` at exactly the sites
    that matter (a dynamic `action_class(**kwargs)` construction leaves
    no observation, and `param_value_class` ignores None arguments by
    design), while the word it carries at run time IS the shared None
    box whenever the caller omits it, stored verbatim into the field
    whatever the field's non-None value class (`Action.choices` holds
    lists otherwise -- `refs` -- yet its omitted default is the box);
    or the value class is `none`/`mixed`
    (`_field_store_classes`'s classification) -- 1, subject to the
    caller's `refs` exclusion (a refs field's literal-None stores are
    the bare 0 by rule 1, where the kind test would answer False).
    The param-store evidence (2) is NOT subject to that exclusion: it
    proves the box bits themselves are what the store writes."""
    _fname = _as_str(field_name)
    _sname = _as_str(struct.name)
    _ans = 0
    for _m in (getattr(struct, 'methods', None) or []):
        _found: list = []
        _self_field_stores(getattr(_m, 'body', []), _found)
        _ckey = _sname + '_' + _as_str(_m.name)
        for _fi in range(len(_found)):
            if _as_str(_found[_fi][0]) != _fname:
                continue
            _fval = _found[_fi][1]
            if isinstance(_fval, gimple_ctypes.IdentExpr) \
                    and param_default_is_none(_m, _as_str(_fval.name)):
                return 2
            _cls = value_class_of(gen, _fval, _ckey, _sname, 1)
            if _cls == 'none' or _cls == 'mixed':
                _ans = 1
    return _ans


def field_may_hold_none(gen, struct_name, field_name) -> bool:
    """May the word of `struct_name.field_name` BE `None` -- the evidence is
    the DEFINING module's stores?

    The question the truth tests ask of a typed field read: a field some
    store gives `None` to holds the None as the shared BOX for a word field
    (a non-zero pointer, which a `!= 0` condition read as truthy --
    `if obj.field:` printed for a field holding None,
    bugs/mid/CODEGEN_none_in_word_field_reads_true) or as the bare 0 for a
    refs field (where `!= 0` already agrees). The evidence is
    `struct_member_none_store`'s tri-state (a `=None`-parameter store
    writes the box bits whatever the field's class; a `none`/`mixed` store
    class is a None store), asked of the struct the DEFINING module holds:
    `_pv_structs` for a struct this module defines, else the imported
    StructDef (`_imported_struct_def`, which follows re-exports) so an
    importer reads the field with the definer's convention -- the same rule
    `dataclass_none_kind` applies to a dataclass default. A field whose
    stores prove nothing (no store, an unproven parameter) is silence, not
    evidence: marking EVERY word field read is too wide, the runtime
    dispatch would be a cost with no answer to give.

    Cached per (struct, field) as string MEMBERSHIP facts, the discipline
    `_lme_struct_field`'s refs-none cache states: a set held as a dict
    VALUE is a boxed word once compiled, so the answer is read back as
    `key in cache`, never as a tuple or an int out of an untyped dict."""
    _sn = _as_str(struct_name)
    _mem = _as_str(field_name)
    _rc = getattr(gen, '_pv_none_field_cache', None)
    if _rc is None:
        _rc = set()
        gen._pv_none_field_cache = _rc
    _rk = _sn + '\x1f' + _mem
    if (_rk + '|seen') in _rc:
        return (_rk + '|none') in _rc
    _ans = 0
    _structs: dict = _as_dict(getattr(gen, '_pv_structs', None) or {})
    _st = _structs[_sn] if _sn in _structs else None
    # Truthiness, not `is None`: `_imported_struct_def`'s miss is a NULL
    # `StructDef *`, which stored into this word is 0, and compiled `is None`
    # knows only the boxed None -- the NULL was dereferenced for its `.name`.
    if not _st:
        try:
            _st = _imported_struct_def(gen, _sn)
        except Exception:
            _st = None
    if _st:
        try:
            _ans = _as_int(struct_member_none_store(gen, _st, _mem))
        except Exception:
            _ans = 0
    _rc.add(_rk + '|seen')
    if _ans != 0:
        _rc.add(_rk + '|none')
    return (_rk + '|none') in _rc


def _field_read_owner_struct(gen, recv_name) -> str:
    """The struct a field-read receiver (`y` in `y.g`) denotes, as a bare
    name: `self` is the struct being lowered, any other name is its recorded
    type (a parameter, or a local bound to a struct). '' when nothing proves
    it -- the caller then has no source convention to consult."""
    _rn = _as_str(recv_name)
    if not _rn:
        return ''
    _t = _as_str(_elem_name((getattr(gen, 'var_types', None) or {}).get(_rn)))
    if not gimple_ctypes.TypeLattice.ends_in_star(_t):
        # A local bound from a struct FIELD (`cur = self.head`) is typed
        # `int64_t` by the word-inference but its STRUCT is recorded in
        # `_pv_local_structs` -- the same fallback `value_class_of` uses for
        # the receiver of a `cur.value` read.
        _t = _as_str(_pv_var_type(gen,
                                  _as_str(getattr(gen, 'current_func_name', '') or ''),
                                  _rn))
    if gimple_ctypes.TypeLattice.ends_in_star(_t):
        return gimple_exprtypes._struct_name_of(_t)
    if _rn == 'self':
        # `self` is the struct being lowered even when the var table lost it.
        return _as_str(getattr(gen, '_current_struct_name', '') or '')
    return ''


def field_store_none_conversion(gen, dst_struct, dst_field, value_node) -> str:
    """The None-convention conversion a FIELD-TO-FIELD store needs: '',
    `'refs_to_box'` or `'box_to_refs'`.

    `x.f = y.g` copies the word verbatim. When the two fields spell `None`
    differently -- `g`'s None is the bare 0 (a refs field, stage 5c rule 1)
    and `f`'s None is the shared box (a word field with None evidence) -- the
    stored word is "None" under the source's convention and the integer 0
    under the destination's, so every later reader of `f` misreads it
    (CODEGEN_field_to_field_store_mixes_none_conventions, fixed 2026-12-24 --
    the doc is deleted with the fix). The conversion happens at the store:
    the source's bare 0 becomes the box in
    the destination (`refs_to_box`), and the mirror turns a None box back
    into the bare 0 (`box_to_refs`).

    The conventions are the per-field facts the read side already uses:
    `field_value_class` ('refs' -> the bare 0) and `field_may_hold_none` (a
    store gives `None` to the field, so a word field's None is the box).
    Both sides must be structs THIS module defines: `field_value_class`
    answers 'unknown' for an imported struct -- silence, not evidence that
    its None is the box -- so an imported side gets no conversion (today's
    verbatim copy), and a conversion driven by a wrong convention fact would
    store a word the destination's readers cannot read. `value_node` is the
    store's RHS; only a read of another struct field (`y.g`, receiver struct
    known) has a source convention to consult -- anything else answers ''.

    Fields that keep ONE convention end to end (the classes/12 refs-none
    family: a refs field stored into another refs field) answer '' and keep
    the verbatim copy."""
    if not isinstance(value_node, MemberExpr) \
            or not isinstance(value_node.obj, IdentExpr):
        return ''
    _structs = getattr(gen, '_pv_structs', None) or {}
    _dst_s = _as_str(dst_struct)
    _src_s = _field_read_owner_struct(gen, _as_str(value_node.obj.name))
    if _dst_s not in _structs or _src_s not in _structs:
        return ''
    _src_m = _as_str(value_node.member)
    _dst_m = _as_str(dst_field)
    _src_fvc = _as_str(field_value_class(gen, _src_s, _src_m, 0))
    _dst_fvc = _as_str(field_value_class(gen, _dst_s, _dst_m, 0))
    if _src_fvc == 'refs' and _dst_fvc != 'refs' \
            and field_may_hold_none(gen, _dst_s, _dst_m):
        return 'refs_to_box'
    if _src_fvc != 'refs' and field_may_hold_none(gen, _src_s, _src_m) \
            and _dst_fvc == 'refs':
        return 'box_to_refs'
    return ''


def member_may_be_none_box(gen, field_name) -> bool:
    """May a dispatch-getattr read of member `field_name` (receiver struct
    unknown -- an untyped word) hold the shared None BOX?

    Asked by `_lbt_boxed_none_compare`'s MemberExpr arm for a read whose
    receiver carries no struct type (`action.nargs` on an untyped `action`
    parameter in argparse's `HelpFormatter._format_args`): the read temp is
    a bare dispatch-getattr word with no mark, so `action.nargs is None`
    lowered to the raw compare against `mojo_box_word(None)` -- the bare 0
    -- while `_Action.__init__` stored the shared None box the signature
    registry padded for `nargs=None`. The test answered False, every
    `elif` missed, and `_format_args` reached `range(action.nargs)` with
    the box pointer as the bound: a multi-GB allocation loop.

    The answer asks every known struct's stores for this member name
    (`struct_member_none_store` tri-state): a store of a parameter
    declared `=None` writes the box bits whatever the field's class and
    qualifies outright; a `none`/`mixed` store class in a field whose
    value class is not `refs` also qualifies (`refs` fields spell a
    literal-None store as the bare 0, where the kind test would answer
    False for None). A `refs` field with only none/mixed store evidence
    for the same member name disqualifies: the receiver is ambiguous
    between the two conventions and the refs case (bare 0 IS None,
    load-bearing for erased-pointer walks) keeps today's word compare.
    No scan result is cached on `gen`:
    the existing per-struct arm calls `_field_store_classes` per compare
    site too, and a member-keyed cache would go stale if a shared gen's
    `_pv_structs` changed under it."""
    _fname = _as_str(field_name)
    _structs = getattr(gen, '_pv_structs', None) or {}
    _field_maps = getattr(gen, 'struct_field_types', None) or {}
    _ans = False
    _saw_refs = False
    for _sn in list(_structs.keys()):
        _sst = _structs[_sn]
        if _sst is None:
            continue
        _sn_s = _as_str(_sn)
        if _sn_s in _field_maps and _fname not in (_field_maps.get(_sn_s) or {}):
            continue
        _code = struct_member_none_store(gen, _sst, _fname)
        if _code == 2:
            # A `=None`-parameter store writes the box bits themselves,
            # whatever this field's non-None value class: qualifies
            # outright (see struct_member_none_store).
            return True
        if _code == 1:
            _fvc_mb: str = _as_str(field_value_class(gen, _sn_s, _fname, 0))
            if _fvc_mb == 'refs':
                _saw_refs = True
            else:
                _ans = True
    return _ans and not _saw_refs


def member_word_none_param_obs(gen, field_name) -> bool:
    """Could a bare 0 in member `field_name` BE None -- the WORD convention?

    The companion of `member_may_be_none_box` (which answers the BOX
    convention: could the member hold the shared None box), asked by the same
    dispatch-read arms, which mark the read temp `refs_none` in addition to
    `maybe_none` when this answers True -- a word carrying both facts takes
    the union test (`_lbt_boxed_none_compare`'s both-conventions arm), and a
    word carrying only this fact keeps the bare-0 word compare.

    The evidence is a `=None`-defaulted parameter store (`self.<f> = <param>`,
    the tri-state's code 2) whose call-site observations are REFS-ONLY
    (`param_value_class` == 'refs'): every observed argument is a reference
    and none is a scalar, so a bare 0 reaching the field came from a
    refs-shaped word -- a refs-only field read (`Node(value, self.head)` in
    `classes/12_linked_list_nodes`, whose bare 0 IS None under stage 5c rule
    1) or a NULL pointer -- both None answers. A SCALAR observation
    (`Action("z", nargs=0)` in the dispatch-field pin) disqualifies the
    member: the field's bare 0 can then be the integer 0, and the box-kind
    read is the right test there. 'unknown' (no observation at all) also
    disqualifies: nothing here proves a bare 0, and the tri-state's code-2
    evidence is about the padded default's box, which `member_may_be_none_box`
    already answers. A pointer field is excluded for the same reason the
    member-name survey excludes it: a pointer field's None is the bare NULL
    the word compare already answers right.
    """
    _fname = _as_str(field_name)
    _structs = getattr(gen, '_pv_structs', None) or {}
    _field_maps = getattr(gen, 'struct_field_types', None) or {}
    for _sn in list(_structs.keys()):
        _sst = _structs[_sn]
        if _sst is None:
            continue
        _sn_s = _as_str(_sn)
        _flds = _as_dict(_field_maps.get(_sn_s) or {})
        if _fname not in _flds:
            continue
        if not gimple_ctypes.TypeLattice.is_int_word(_as_str(_flds[_fname])):
            continue
        for _m in (getattr(_sst, 'methods', None) or []):
            _found: list = []
            _self_field_stores(getattr(_m, 'body', []), _found)
            # Indexed reads, never `for _f, _v in _found`: a tuple-unpack loop
            # target is boxed in the compiled compiler (the same shape
            # `struct_member_none_store` reads; classes_12 dispatch reads lost
            # their refs-none mark through it).
            for _fi in range(len(_found)):
                if _as_str(_found[_fi][0]) != _fname:
                    continue
                _v = _found[_fi][1]
                _is_param: bool = (isinstance(_v, gimple_ctypes.IdentExpr)
                                   and param_default_is_none(_m, _as_str(_v.name)))
                if not _is_param:
                    continue
                _ckey = _sn_s + '_' + _as_str(_m.name)
                _pvc: str = _as_str(param_value_class(gen, _ckey, _as_str(_v.name)))
                if _pvc == 'refs':
                    return True
    return False


def _pv_bits(cls) -> int:
    if cls == 'refs':
        return _pv_refs()
    if cls == 'scalar':
        return _pv_scalar()
    if cls == 'mixed':
        return _pv_refs() | _pv_scalar()
    if cls == 'unknown':
        return _pv_unknown()
    return 0


def _pv_note(table: dict, callee, pname, bits: int) -> None:
    if bits == 0:
        return
    key = param_value_key(callee, pname)
    table[key] = table.get(key, 0) | bits


def _pv_method_params(fn) -> list:
    """A method's parameter names that a call ARGUMENT binds: not the
    receiver, not a classmethod's `cls`, not a `*args` / `**kwargs`."""
    is_cls = 'classmethod' in (getattr(fn, 'decorators', None) or [])
    out: list = []
    for p in (fn.params or []):
        n = _as_str(p[0])
        if n == 'self' or (is_cls and n == 'cls') or n.startswith('*'):
            continue
        out.append(n)
    return out


def _pv_resolve_callee(gen, call, caller_name, caller_struct, structs, defs):
    """The callee key of one call, or None when it is not resolvable to a
    function of this module. A free function is its bare name, a method
    `<Struct>_<method>`, a constructor call `<Struct>___init__`; receiver
    resolution is the one the method-observation passes use (`self`, a local
    typed `<Struct> *`, a `self.<field>` typed `<Struct> *`, a constructor
    call `Box()` whose callee names the struct)."""
    f = call.func
    if isinstance(f, gimple_ctypes.IdentExpr):
        n = _as_str(f.name)
        if n in structs:
            k = n + '___init__'
            if k in defs:
                return k
            return None
        if n in defs:
            return n
        return None
    if not isinstance(f, gimple_ctypes.MemberExpr):
        return None
    recv = f.obj
    owner = None
    if isinstance(recv, gimple_ctypes.IdentExpr):
        owner = ident_receiver_struct(
            recv.name, caller_struct,
            _pv_var_type(gen, caller_name, recv.name), structs)
    elif isinstance(recv, gimple_ctypes.MemberExpr) \
            and isinstance(recv.obj, gimple_ctypes.IdentExpr) \
            and _as_str(recv.obj.name) == 'self' and caller_struct:
        ft = _as_str((getattr(gen, 'struct_field_types', None) or {}).get(
            _as_str(caller_struct), {}).get(_as_str(recv.member)))
        if ft and gimple_ctypes.TypeLattice.ends_in_star(ft):
            owner = ft[:-2]
    elif isinstance(recv, gimple_ctypes.CallExpr) \
            and isinstance(recv.func, gimple_ctypes.IdentExpr) \
            and _as_str(recv.func.name) in structs:
        # A constructor-call receiver (`Box().lt(x)`): the constructed type
        # is the owner by syntax, no variable type needed.
        owner = _as_str(recv.func.name)
    if not owner or _as_str(owner) not in structs:
        return None
    k = _as_str(owner) + '_' + _as_str(f.member)
    if k in defs:
        return k
    return None


def _pv_is_tagged_literal(node) -> bool:
    """Is this call argument a literal whose value shares its bits with an
    integer — `None` (the 0 word) or `True`/`False` (the 1/0 words)?

    `param_value_class` ignores `None` on purpose (it says nothing about the
    non-None kind), so a parameter that receives one still looks like a plain
    scalar slot. But the CALL SITE must box such an argument or the callee
    cannot tell `None` from 0 / `False` from 0: the same rule
    `callsite_tagged_literal_params` applies to free functions, here applied
    to the method call sites `_pv_resolve_callee` already resolves."""
    if isinstance(node, (gimple_ctypes.NoneLiteral, gimple_ctypes.BoolLiteral)):
        return True
    if isinstance(node, gimple_ctypes.IdentExpr):
        return _as_str(node.name) in ('None', 'True', 'False')
    return False


def _pv_const_int(node, depth) -> int | None:
    """The exact integer `node` evaluates to when it is built only from
    integer literals by `+ - * ** << >> // %` and unary `+`/`-`, else None.

    `* ** <<` go through `comptime_eval.const_int_op`, the same magnitude
    policy (CONST_INT_MAX_BITS) every compile-time fold applies: a value
    past it answers None before it is computed, so a nested power tower
    cannot exhaust memory here (the compiler OOM on `((2**1000)**1000)**1000`
    ...). A shape past the policy is no evidence, never a wrong answer."""
    if node is None or depth > 64:
        return None
    if isinstance(node, gimple_ctypes.IntLiteral):
        return _as_int(node.value)
    if isinstance(node, gimple_ctypes.UnaryOp):
        _op = _as_str(node.op)
        if _op in ('-', '+'):
            _v = _pv_const_int(node.operand, depth + 1)
            if _v is None:
                return None
            return -_v if _op == '-' else _v
        return None
    if isinstance(node, gimple_ctypes.BinaryOp):
        _op = _as_str(node.op)
        _lv = _pv_const_int(node.left, depth + 1)
        if _lv is None:
            return None
        _rv = _pv_const_int(node.right, depth + 1)
        if _rv is None:
            return None
        if _op == '+':
            return _lv + _rv
        if _op == '-':
            return _lv - _rv
        if _op in ('*', '**', '<<'):
            return comptime_eval.const_int_op(_op, _lv, _rv)
        if _op == '>>':
            if _rv < 0 or _rv > 1048576:
                return None
            return _lv >> _rv
        if _op == '//':
            if _rv == 0:
                return None
            return _lv // _rv
        if _op == '%':
            if _rv == 0:
                return None
            return _lv % _rv
        return None
    return None


def _pv_is_bigint_arg(gen, node, caller_key) -> bool:
    """May `node` (a call argument evaluated inside `caller_key`) arrive as
    an unbounded-int 'I' BOX rather than a plain word?

    Two proofs, both may-analysis in the safe direction (over-marking a
    parameter only makes its readers dispatch on the box kind at run time,
    which every one of them already tolerates for a plain word):

      * the argument is an integer CONSTANT outside the int64 range
        (`_pv_const_int`): `-2 ** 100`, a written-out literal, `1 << 70`.
        At the call site it lowers to an 'I' box temp, so the callee's word
        slot holds the box's ADDRESS until a reader asks its kind;
      * the argument FORWARDS a parameter of the caller that is itself
        recorded bigint-receiving (`gen._pv_param_bigint_obs`, the previous
        round's table — see `_pv_collect_bigint`), possibly through a unary
        `+`/`-`, a ternary whose both arms qualify, or one arithmetic step
        (`p * 2`, `p << 1`, `2 ** p`): the box (or the multiplication that
        produces one) reaches the callee unchanged.

    Everything else is silence, exactly as in `value_class_of`: a call
    returning an int (its declared return kind does not say bigint), a local
    aliasing a bigint parameter, and arithmetic whose both operands are
    unproven are residuals this pass does not claim."""
    if node is None:
        return False
    _v = _pv_const_int(node, 0)
    if _v is not None:
        return _v > 9223372036854775807 or _v < -9223372036854775807 - 1
    if isinstance(node, gimple_ctypes.UnaryOp) \
            and _as_str(node.op) in ('-', '+'):
        return _pv_is_bigint_arg(gen, node.operand, caller_key)
    if isinstance(node, gimple_ctypes.TernaryExpr):
        return (_pv_is_bigint_arg(gen, node.then_val, caller_key)
                and _pv_is_bigint_arg(gen, node.else_val, caller_key))
    if isinstance(node, gimple_ctypes.IdentExpr):
        _tbl = _as_dict(getattr(gen, '_pv_param_bigint_obs', None) or {})
        return param_value_key(caller_key,
                               _as_str(node.name)) in _tbl
    if isinstance(node, gimple_ctypes.BinaryOp):
        _op = _as_str(node.op)
        if _op in ('+', '-', '*', '//', '<<', '**', '%'):
            _lb = _pv_is_bigint_arg(gen, node.left, caller_key)
            _rb = _pv_is_bigint_arg(gen, node.right, caller_key)
            if _lb or _rb:
                _lc = _pv_const_int(node.left, 0)
                _rc = _pv_const_int(node.right, 0)
                if _op in ('+', '-', '*'):
                    return True
                if _op == '//':
                    # A may-big dividend stays may-big over any nonzero
                    # divisor; a may-big divisor only shrinks a constant.
                    return _lb
                if _op == '<<':
                    return _lb
                if _op == '**':
                    if _lb:
                        return True
                    return _lc is not None and (_lc >= 2 or _lc <= -2)
                if _op == '%':
                    # The remainder is bounded by the divisor: a may-big
                    # dividend over a small constant divisor stays small.
                    if _lc is not None and _rc is not None:
                        return False
                    if _rb and _lb:
                        return True
                    return (_rc is not None
                            and (_rc > 9223372036854775807
                                 or _rc < -9223372036854775807 - 1)
                            and _lb)
        return False
    return False


def _pv_collect_tagged(gen, bodies: list, structs: dict, defs: dict,
                       pnames: dict) -> dict:
    """The flat `{callee\\x1fparam: 1}` of parameters that receive a `None` or
    bool LITERAL at any call site (see `_pv_is_tagged_literal`).

    An ANNOTATED parameter is skipped: its annotation is the representation
    decision, and a bool-annotated slot is a real `_Bool`, not a word -- boxing
    it turned an annotated `bool` parameter's `False` into the boxed-True path
    (`gimple_bool_annotated_parameter`)."""
    out: dict = {}
    # The None half, kept apart from the bool half: a parameter that receives
    # an explicit `None` at a call site is rule-2 evidence for the FIELD it is
    # stored into (`param_value_class`), while a bool literal is a scalar.
    none_out: dict = {}
    gen._pv_param_none_literal = none_out
    _annot: dict = {}
    for _k in defs:
        _fn = defs[_k]
        _s: set = set()
        for _p in (getattr(_fn, 'params', None) or []):
            if isinstance(_p, (tuple, list)) and len(_p) > 1 and not _ann_absent(_p[1]):
                _s.add(_as_str(_p[0]))
        _annot[_k] = _s
    for entry in bodies:
        caller_name = _as_str(entry[0])
        caller_struct = entry[1]
        calls: list = []
        gen._calls_in_stmts(entry[2], calls)
        for call in calls:
            callee = _pv_resolve_callee(gen, call, caller_name, caller_struct,
                                        structs, defs)
            if callee is None:
                continue
            names = pnames[callee]
            # A statically sized `*` spread is its element nodes (`A.m(*[True])`
            # is `A.m(True)`), so it is evidence like a written-out call; only a
            # runtime spread leaves the call's slots unmappable.
            _cargs = expand_static_star_call_args(call.args)
            spread = False
            for a in _cargs:
                if isinstance(a, gimple_ctypes.UnaryOp) and _as_str(a.op) in ('*', '**'):
                    spread = True
            for kw in (getattr(call, 'kwargs', None) or []):
                if isinstance(kw[1], gimple_ctypes.UnaryOp) and _as_str(kw[1].op) == '**':
                    spread = True
            if spread:
                continue
            _ann = _annot.get(callee) or set()
            for i in range(len(_cargs)):
                if i >= len(names):
                    break
                if names[i] in _ann:
                    continue
                if _pv_is_tagged_literal(_cargs[i]):
                    out[param_value_key(callee, names[i])] = 1
                if is_none_literal_expr(_cargs[i]):
                    none_out[param_value_key(callee, names[i])] = 1
            for kw in (getattr(call, 'kwargs', None) or []):
                kn = _as_str(kw[0])
                if kn in names and kn not in _ann and _pv_is_tagged_literal(kw[1]):
                    out[param_value_key(callee, kn)] = 1
                if kn in names and kn not in _ann and is_none_literal_expr(kw[1]):
                    none_out[param_value_key(callee, kn)] = 1
    return out


def _pv_collect_bigint(gen, bodies: list, structs: dict, defs: dict,
                       pnames: dict) -> dict:
    """The flat `{callee\\x1fparam: 1}` of parameters that receive a BIGINT
    value at some call site (`_pv_is_bigint_arg`): a provably out-of-int64
    integer constant, or a caller parameter already recorded here forwarded
    on. Such an argument arrives as an 'I' box in the parameter's word slot,
    so the callee's body must read the parameter as may-be-box — otherwise
    an ordering comparison compares the box's limb-vector POINTER as an
    integer (`cmp2(-2 ** 100, 5)` answered False by heap address, exit 0,
    while arithmetic through `mojo_mul_word` stayed exact).

    The walk is `_pv_collect_tagged`'s (same callee resolution, same
    annotated-parameter skip — an annotation is the representation
    decision, and the slot is declared from it), repeated to a fixpoint of
    at most three rounds because a forwarded argument is only classified
    from the PREVIOUS round's table, published on `gen._pv_param_bigint_obs`
    between rounds. Evidence only grows, so the table carries forward.

    Residuals, stated rather than hidden: a bigint produced by a CALL
    (`f(g())` where `g` returns a huge int) — the return kind does not
    prove it; a bigint forwarded through a LOCAL alias (`y = a; f(y)`);
    a constant past `_pv_const_int`'s caps; and a cross-module call site
    (the published call-kind table has no bigint kind, so only the
    defining module's own call sites count)."""
    out: dict = {}
    gen._pv_param_bigint_obs = out
    _annot: dict = {}
    for _k in defs:
        _fn = defs[_k]
        _s: set = set()
        for _p in (getattr(_fn, 'params', None) or []):
            if isinstance(_p, (tuple, list)) and len(_p) > 1 and not _ann_absent(_p[1]):
                _s.add(_as_str(_p[0]))
        _annot[_k] = _s
    for _round in range(3):
        _added = False
        for entry in bodies:
            caller_name = _as_str(entry[0])
            caller_struct = entry[1]
            calls: list = []
            gen._calls_in_stmts(entry[2], calls)
            for call in calls:
                callee = _pv_resolve_callee(gen, call, caller_name,
                                            caller_struct, structs, defs)
                if callee is None:
                    continue
                names = pnames[callee]
                spread = False
                for a in call.args:
                    if isinstance(a, gimple_ctypes.UnaryOp) and _as_str(a.op) in ('*', '**'):
                        spread = True
                for kw in (getattr(call, 'kwargs', None) or []):
                    if isinstance(kw[1], gimple_ctypes.UnaryOp) and _as_str(kw[1].op) == '**':
                        spread = True
                if spread:
                    continue
                _ann = _annot.get(callee) or set()
                for i in range(len(call.args)):
                    if i >= len(names):
                        break
                    if names[i] in _ann:
                        continue
                    if _pv_is_bigint_arg(gen, call.args[i], caller_name):
                        _bk = param_value_key(callee, names[i])
                        if _bk not in out:
                            out[_bk] = 1
                            _added = True
                for kw in (getattr(call, 'kwargs', None) or []):
                    kn = _as_str(kw[0])
                    if kn in names and kn not in _ann \
                            and _pv_is_bigint_arg(gen, kw[1], caller_name):
                        _bk = param_value_key(callee, kn)
                        if _bk not in out:
                            out[_bk] = 1
                            _added = True
        gen._pv_param_bigint_obs = out
        if not _added:
            break
    return out


def _pv_collect_round(gen, bodies: list, structs: dict, defs: dict, pnames: dict) -> dict:
    """One pass over every call site, into a fresh table."""
    table: dict = {}
    # callee -> its ANNOTATED parameter names. An annotation is the
    # representation decision, so call-site kinds are not recorded for it (a
    # bool-annotated slot is a real `_Bool`, not the tagged word).
    _ann_cache: dict = {}
    for entry in bodies:
        caller_name = _as_str(entry[0])
        caller_struct = entry[1]
        calls: list = []
        gen._calls_in_stmts(entry[2], calls)
        for call in calls:
            callee = _pv_resolve_callee(gen, call, caller_name, caller_struct, structs, defs)
            if callee is None:
                continue
            fn = defs[callee]
            names = pnames[callee]
            _ann = _ann_cache.get(callee)
            if _ann is None:
                _ann = set()
                for _ap in (getattr(fn, 'params', None) or []):
                    if isinstance(_ap, (tuple, list)) and len(_ap) > 1 and not _ann_absent(_ap[1]):
                        # `object` is no representation decision: it says "any value",
                        # so its call sites decide (the None box for a None argument).
                        if _as_str(_ap[1]).strip() == 'object':
                            continue
                        _ann.add(_as_str(_ap[0]))
                _ann_cache[callee] = _ann
            bound: set = set()
            spread = False
            for a in call.args:
                if isinstance(a, gimple_ctypes.UnaryOp) and _as_str(a.op) in ('*', '**'):
                    spread = True
            for kw in (getattr(call, 'kwargs', None) or []):
                if isinstance(kw[1], gimple_ctypes.UnaryOp) and _as_str(kw[1].op) == '**':
                    spread = True
            if spread:
                # A spread has no one argument per slot: every parameter may
                # receive anything, which is "no informative evidence".
                for n in names:
                    if n not in _ann:
                        _pv_note(table, callee, n, _pv_unknown())
                continue
            for i in range(len(call.args)):
                if i >= len(names):
                    break
                bound.add(names[i])
                if names[i] in _ann:
                    continue
                cls = value_class_of(gen, call.args[i], caller_name, caller_struct, 0)
                _pv_note(table, callee, names[i], _pv_bits(cls))
            for kw in (getattr(call, 'kwargs', None) or []):
                kn = _as_str(kw[0])
                if kn in names:
                    bound.add(kn)
                    if kn in _ann:
                        continue
                    cls = value_class_of(gen, kw[1], caller_name, caller_struct, 0)
                    _pv_note(table, callee, kn, _pv_bits(cls))
            dflts = getattr(fn, 'param_defaults', None) or {}
            for n in names:
                if n in bound or n not in dflts or n in _ann:
                    continue
                cls = value_class_of(gen, dflts[n], '', None, 0)
                _pv_note(table, callee, n, _pv_bits(cls))
    return table


def _pv_local_scalar_names(gen, body, func_key: str = '') -> dict:
    """`{local name: 'int' | 'double' | 'str'}` for every local of `body` that some
    binding PROVES a scalar kind of (`_mixed_scalar_binding_kind`). Only presence
    is ever asked, so which binding is "last" does not matter.

    The visitor is an ordinary closure over `dvt`/`kinds`, the shape every other
    `_walk_func_stmts` caller here uses (`_scalar_mixed_prescan`'s `visit`), not a
    nested def whose captures arrive as DEFAULT arguments (`def f(.., _k=_kinds)`),
    which the compiled compiler does not lower."""
    dvt = _scalar_mixed_prescan(gen, body)[0]
    local_kinds = _provable_local_scalar_kinds(gen, body, dvt, func_key)
    kinds: dict = {}

    def visit(s):
        if isinstance(s, gimple_ctypes.AssignStmt) \
                and isinstance(s.target, gimple_ctypes.IdentExpr):
            kn = _mixed_scalar_binding_kind(gen, s.value, dvt, func_key,
                                            local_kinds)
            if kn is not None:
                kinds[_as_str(s.target.name)] = _as_str(kn)

    _walk_func_stmts(body, visit)
    return kinds


def collect_param_value_obs(gen, all_functions: list, all_structs: list,
                            caller_bodies: list, own_struct_names: list = None) -> None:
    """Fill `gen._param_value_obs` (and the tables `value_class_of` reads):
    for every unannotated parameter of a function, method or constructor of
    this module, the kinds of value its call sites pass (GIR stage 5c).

    `caller_bodies` is `[(caller key, owning struct name or None, body)]`, the
    method-caller list the other cross-call passes walk. The walk repeats (at
    most three rounds) because an argument that is itself a forwarded
    parameter, or a field stored from one, is classified from the PREVIOUS
    round's table; each round starts from an empty table so a stale
    `unknown` from round one cannot outlive the evidence that settles it."""
    structs: dict = {}
    defs: dict = {}
    pnames: dict = {}
    allnames: dict = {}
    # `<callee>` -> (struct, method) for a method's analysis key, None for a
    # free function: the cross-module registry below is keyed by the
    # qualified `<module>.<Class>.<method>` spelling.
    owner_of: dict = {}
    for fn in all_functions:
        if isinstance(fn, gimple_ctypes.FunctionDef):
            k = _as_str(fn.name)
            defs[k] = fn
            owner_of[k] = None
            names: list = []
            for p in (fn.params or []):
                n = _as_str(p[0])
                if not n.startswith('*'):
                    names.append(n)
            pnames[k] = names
    for st in all_structs:
        if not isinstance(st, gimple_ctypes.StructDef):
            continue
        sname = _as_str(st.name)
        structs[sname] = st
        for m in (st.methods or []):
            k = sname + '_' + _as_str(m.name)
            defs[k] = m
            owner_of[k] = (sname, _as_str(m.name))
            pnames[k] = _pv_method_params(m)
    for k in pnames:
        allnames[k] = set(pnames[k])
    gen._pv_structs = structs
    gen._pv_param_names = allnames
    # `<callee>` -> {parameter: declared annotation}. An annotated parameter
    # has no call-site kind (below, `_ann_cache` skips it: the annotation IS
    # the representation decision), but `value_class_of` still needs the kind
    # of a `self.<f> = <param>` store, so `_pv_annotation_class` reads this.
    _pann: dict = {}
    for _k in pnames:
        _d = defs.get(_k)
        if _d is None:
            continue
        _per: dict = {}
        for _p in (getattr(_d, 'params', None) or []):
            if isinstance(_p, (tuple, list)) and len(_p) > 1 \
                    and not _ann_absent(_p[1]):
                _per[_as_str(_p[0])] = _p[1]
        _pann[_k] = _per
    gen._pv_param_ann = _pann
    # Parameters whose declared default is the literal `None`: a
    # `self.<f> = <param>` store can put None INTO the field even though the
    # method body contains no `None` literal (the DECISION's "padded defaults
    # included"). Keyed `<callee>\x1f<param>` like `_param_value_obs`; read by
    # `mixed_field_names`' None bit. Only an UNANNOTATED parameter: an
    # annotated slot keeps its annotation (and its own None spelling).
    _def_none: dict = {}
    for _k in pnames:
        _d = defs.get(_k)
        if _d is None:
            continue
        for _pn in pnames[_k]:
            try:
                _has_ann = any(_as_str(_p[0]) == _as_str(_pn)
                               and len(_p) > 1 and not _ann_absent(_p[1])
                               for _p in (getattr(_d, 'params', None) or []))
            except Exception:
                _has_ann = True
            if _has_ann:
                continue
            try:
                if param_default_is_none(_d, _as_str(_pn)):
                    _def_none[_as_str(_k) + '\x1f' + _as_str(_pn)] = 1
            except Exception:
                pass
    gen._pv_param_default_none = _def_none
    _pv_own: set = set()
    for n in (own_struct_names or []):
        _pv_own.add(_as_str(n))
    gen._pv_own_structs = _pv_own
    gen._pv_mixed_cache = {}
    locs: dict = {}
    for entry in caller_bodies:
        one: dict = {}
        _pv_bind_local_structs(entry[2], structs, one, entry[1],
                               getattr(gen, 'struct_field_types', None))
        locs[_as_str(entry[0])] = one
    gen._pv_local_structs = locs
    # Local name -> scalar binding kind ('int' / 'double' / 'str'), per caller
    # key, from the last PROVABLE binding of each local in the caller's body.
    # `_mixed_scalar_locals` deliberately refuses names bound once (over-counts
    # are the safe answer); this table is the other view -- the name -> kind map
    # that lets a call site passing a plain scalar local (`c.put(x)` where
    # `x = 5`) answer `scalar` instead of going silent.
    lks: dict = {}
    for entry in caller_bodies:
        _ck = _as_str(entry[0])
        if _ck in lks:
            continue
        lks[_ck] = _pv_local_scalar_names(gen, entry[2], _ck)
    gen._pv_local_scalar_kinds = lks
    gen._param_value_obs = {}
    for _round in range(3):
        table = _pv_collect_round(gen, caller_bodies, structs, defs, pnames)
        prev = gen._param_value_obs
        same = len(table) == len(prev)
        if same:
            # Presence test + typed int reads, never `prev.get(key) != table[key]`: a
            # `.get` miss / untyped value compare is a boxed word in the compiled
            # compiler, and the fixed point stopped a round early there (classes_12:
            # the first round's `unknown` bit survived into the final table).
            for key in table:
                if key not in prev:
                    same = False
                    break
                _pa: int = _as_int(prev[key])
                _pb: int = _as_int(table[key])
                if _pa != _pb:
                    same = False
                    break
        gen._param_value_obs = table
        if same:
            break
    # H2: the call-site kinds OTHER modules published for this module's
    # callees (mojo.middle.cross_module, filled by the build's pre-pass). A
    # per-file compile sees only its own calls, so an unannotated parameter
    # that an importer passes a string to would be rule 3 silence here. The
    # local table stays authoritative for a parameter it observed — this only
    # ADDS the published kinds (an OR of the refs/scalar bits), so a
    # contradiction between the two makes the slot `mixed` (an honest
    # "more than one kind") rather than silently picking one side.
    try:
        import mojo.middle.cross_module as _xm
    except Exception:
        _xm = None
    _mod = _as_str(getattr(gen, 'module_name', '') or '')
    if _xm is not None and _mod:
        _pub_tbl = dict(gen._param_value_obs or {})
        _changed = False
        for _k in pnames:
            _own = owner_of.get(_k)
            if _own:
                _qk = _mod + '.' + _as_str(_own[0]) + '.' + _as_str(_own[1])
            else:
                _qk = _mod + '.' + _as_str(_k)
            _pub = _xm.call_kinds(_qk)
            if not _pub:
                continue
            for _i in range(len(pnames[_k])):
                _pn = _as_str(pnames[_k][_i])
                _ks = _pub.get('#%d' % _i) or _pub.get(_pn)
                if not _ks:
                    continue
                _bits = 0
                for _kind in _ks:
                    if _kind == 'p' or _kind == 'w':
                        _bits = _bits | _pv_refs()
                    elif _kind == 'i' or _kind == 'b' or _kind == 'd':
                        _bits = _bits | _pv_scalar()
                if _bits:
                    _pk = param_value_key(_k, _pn)
                    _pub_tbl[_pk] = _as_int(_pub_tbl.get(_pk, 0)) | _bits
                    _changed = True
        if _changed:
            gen._param_value_obs = _pub_tbl
    # The literal-kind half, independent of the refs/scalar classification:
    # a parameter receiving `None` / `True` / `False` at any call site must be
    # the tagged word even when its non-None values are one consistent scalar
    # kind (`push(False)` / `push(None)` beside `push(1)`).
    gen._pv_tagged_param_obs = _pv_collect_tagged(gen, caller_bodies, structs,
                                                 defs, pnames)
    # The bigint half: a parameter some call site passes a provably-big
    # integer constant (or forwards one) receives an 'I' box in its word
    # slot. `param_bigint_names` is its body-side reader; the call site
    # needs no half of its own, because every box-aware reader asks
    # `mojo_is_boxed` at run time and answers a plain word correctly too.
    gen._pv_param_bigint_obs = _pv_collect_bigint(gen, caller_bodies, structs,
                                                  defs, pnames)


def number_global_store(gen, name, gtype: str, vtype: str, v: str) -> tuple:
    """`(ctype, value)` to store into the module variable `name`: a float's box when the
    variable is box-holding (`_box_global_names`)."""
    if (gimple_ctypes.TypeLattice.is_double(vtype) and gimple_ctypes.TypeLattice.is_word(gtype)
            and _as_str(name) in gen._box_global_names):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_double',
                                         [('double', gen._ensure_local('double', v))])
    return vtype, v


def number_field_store(gen, struct_name, member, vtype: str, v: str, node=None) -> tuple:
    """`(ctype, value)` to store into `<struct_name>.<member>`: the box of a float or of None
    when the field holds an int at one time and a float at another, else the value as it is."""
    if node is not None and is_none_literal_node(node) \
            and mixed_field_read(gen, struct_name, member):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_none', [])
    if (gimple_ctypes.TypeLattice.is_float(vtype) or gimple_ctypes.TypeLattice.is_double(vtype)) \
            and _gfs.number_field(gen, _as_str(struct_name), _as_str(member)):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_from_double',
                                         [('double', gen._ensure_local('double', v))])
    return vtype, v


def mixed_field_read(gen, struct_name, member) -> bool:
    """True iff `<struct_name>.<member>` is a MIXED field of a struct defined
    in THIS module (`mixed_field_names`): its slot holds a scalar beside
    `None`, `None` is stored as the shared box, and every read of the field
    answers from the box.

    Only a struct the module itself defines is asked: the decision rests on
    the call sites of the struct's methods, which only the defining module's
    own compile sees, so an imported struct (whose defining module made its
    own decision from its own call sites) is left as it was rather than read
    with a representation its stores may not use."""
    # A dataclass field whose default is None: decided by the class source, so an importer
    # reads it as its definer does.
    if _gfs.dataclass_none_kind(gen, _as_str(struct_name), _as_str(member)) == 'box':
        return True
    if _gfs.number_field(gen, _as_str(struct_name), _as_str(member)):
        return True
    own: set = _as_set(getattr(gen, '_pv_own_structs', None) or set())
    if len(own) == 0 or _as_str(struct_name) not in own:
        return False
    cache = getattr(gen, '_pv_mixed_cache', None)
    if cache is None:
        cache = {}
        gen._pv_mixed_cache = cache
    sn = _as_str(struct_name)
    # One flat dict keyed `<struct>\x1f<field>` (plus the bare struct name as the
    # "already computed" marker): a frozenset VALUE read back out of an untyped
    # dict is a boxed word on the self-hosted path, so `member in cache[sn]` was
    # never true and no `None` store was boxed (`self.s = None` stored the word 0).
    _mc = _as_dict(cache)
    if sn not in _mc:
        _mc[sn] = 1
        _names: list = _as_list(list(mixed_field_names(_as_dict(getattr(gen, '_pv_structs', None) or {})[sn], gen)))
        for _mn in _names:
            _mc[sn + '\x1f' + _as_str(_mn)] = 1
    return (sn + '\x1f' + _as_str(member)) in _mc


def mixed_field_names(struct: object, gen: object = None) -> list:
    """The fields of `struct` that hold a `None` literal AND a scalar across
    the struct's methods (`self.<f> = None` beside `self.<f> = 42`): the
    box-holding kind, because a bare word would read the `None` back as the
    integer 0 (the 2026-11-22 corpus group, GIR stage 5c).

    The decision rule (stage 5c "DECISION"): a slot's `None` follows what the
    slot can hold. A field whose non-`None` stores are all references (a
    constructor call, a string or container literal, a references-only field,
    a `refs` parameter) keeps the NULL word and is NOT mixed. A scalar literal
    or a `scalar` parameter beside the `None` store makes it mixed. A store of
    unproven kind (`unknown`) is silence and does not."""
    # Per field a bitmask (1 = a `none` store, 2 = a `scalar` one), not a set of
    # class names: a set held as a dict VALUE is a boxed word once compiled, and
    # `'none' in ks` / `stores[f].add(...)` on it were not set operations.
    stores: dict = {}
    order: list = []
    sname = _as_str(getattr(struct, 'name', ''))
    for m in getattr(struct, 'methods', []) or []:
        found: list = []
        _self_field_stores(getattr(m, 'body', []), found)
        ckey = sname + '_' + _as_str(getattr(m, 'name', ''))
        for i in range(len(found)):
            fname = _as_str(found[i][0])
            if fname not in stores:
                stores[fname] = 0
                order.append(fname)
            _vc = _as_str(value_class_of(gen, found[i][1], ckey, sname, 0))
            _bit = 0
            if _vc == 'none':
                _bit = 1
            elif _vc == 'scalar':
                _bit = 2
            elif _vc == 'mixed':
                # A store of more than one kind (a scalar beside a reference):
                # the box, even when no `None` store exists. Its reads must
                # dispatch by kind or a `list.append`/`print` of the field
                # stores the box's address as an integer.
                _bit = 4
            # A `= None` default is None evidence too: the DECISION counts a
            # padded default, and `self.<f> = <param>` can put None into the
            # field without any `None` literal in the method body. Without
            # this bit a field whose scalar store lives in one method and
            # whose None arrives only as a sibling method's default
            # (`def __init__(self, s=None): self.s = s` + `set(5)`) stayed
            # non-mixed and the boxed None printed as `0`.
            if (isinstance(found[i][1], gimple_ctypes.IdentExpr)
                    and gen is not None):
                _dn = _as_dict(getattr(gen, '_pv_param_default_none', None) or {})
                if (_as_str(ckey) + '\x1f'
                        + _as_str(found[i][1].name)) in _dn:
                    _bit = _bit | 1
            # A store of a TAGGED parameter (one the call sites box a
            # None/bool literal for) makes the field box-holding too: the
            # field can receive the None box even though no literal `None` is
            # stored here (`Point(x, None)` -> `self.y = y`).
            #
            # A `scalar` store counts as well when the parameter receives an
            # actual `None` LITERAL at a call site -- `Cell(None)` beside
            # `Cell(1)` over `self.value = value` is rule 2 for the FIELD even
            # though the parameter's non-None class is scalar (corpus
            # classes/37_identity_vs_equality). A `refs` store is excluded:
            # its None is the NULL word (rule 1), so boxing the field would
            # break a pointer read.
            if _bit in (0, 2) and isinstance(found[i][1], gimple_ctypes.IdentExpr) \
                    and gen is not None:
                _sn = _as_str(found[i][1].name)
                if _sn in param_none_literal_names(gen, ckey):
                    _bit = 4
                elif _bit == 0 and _sn in param_mixed_field_names(gen, ckey):
                    # The old rule, unchanged for an unproven store: a tagged
                    # parameter's box can reach an otherwise unknown slot.
                    _bit = 4
            stores[fname] = _as_int(stores[fname]) | _bit
    out: list = []
    for fname in order:
        _s = _as_int(stores[fname])
        if (_s & 4) or ((_s & 3) == 3):
            out.append(fname)
    # A LIST (distinct names, in first-store order), not a frozenset: iterating the
    # self-hosted frozenset answered a garbage word (-1) for every element, so a stage2
    # compile of any class with a mixed field died in `fname not in <names>`.
    return out


def collect_mixed_field_param_names(gen, all_structs) -> dict:
    """Record, per callee key, the UNANNOTATED scalar parameters stored into a
    MIXED field of their own struct: `self.<f> = <param>` where `<f>` is in
    `mixed_field_names`.

    Such a parameter needs the tagged word for the reason the field is mixed
    at all: the field's `None` is the shared None box (`mojo_box_none()`), so
    the integer 0 and `None` are only distinguishable if the CALL SITE boxes
    each argument by its kind. Without that, `c.put(None)` reached the callee
    as the bare word 0, `self.<f> = x` stored that 0, and every read — the
    field itself, `{'k': c.f}`, `f'{c.f}'` — answered `0` where CPython answers
    `None` (measured on `/tmp/matrix.py`, `classes/02/04/38`).

    Only a parameter whose call-site values are ALL scalars joins: a
    references-only parameter already spells `None` as NULL, and its values
    are pointers that must keep their own spelling. An ANNOTATED parameter is
    excluded too — `_param_ctype` honours the annotation, so a box in an
    annotated `int` slot would be truncated.

    The answer is one flat dict (`<callee>\\x1f<param>` -> 1), the same shape
    `mixed_field_read` uses for its cache and for the same measured reason: a
    set held as a dict VALUE is a boxed word on the self-hosted path. The
    CALL-SITE half (`gen._param_box_names`) is merged by the caller
    (`module_gen._gmh_record_param_box_names`, which rebuilds that table);
    `param_mixed_field_names` is the BODY-side reader."""
    gen._param_mixed_field_names = {}
    own = _as_set(getattr(gen, '_pv_own_structs', None) or set())
    out: dict = {}
    # A parameter whose call sites pass BOTH a scalar and a reference is the
    # tagged word for the same reason a mixed FIELD is: the body cannot know
    # which it holds, so every read must dispatch on the box's kind and every
    # call site must box what it passes. This is the `'mixed'` value class
    # (`value_class_of`); it is not rule 3's "no evidence" (that is
    # `'unknown'`), it is evidence of more than one kind.
    _pobs = _as_dict(getattr(gen, '_param_value_obs', None) or {})
    for _pk in _pobs:
        if (_as_int(_pobs[_pk]) & _pv_refs()) and (_as_int(_pobs[_pk]) & _pv_scalar()):
            out[_as_str(_pk)] = 1
    _do_fields = len(own) > 0 and len(_pobs) > 0
    for st in all_structs or []:
        if not _do_fields:
            break
        if not isinstance(st, gimple_ctypes.StructDef):
            continue
        sname = _as_str(st.name)
        if sname not in own:
            continue
        # An explicit loop of `_as_str` elements, not `list(<set>)`: the self-hosted
        # `list(set)` kept the set's WORD slots, so `fname not in _mixed` ran
        # `mojo_list_contains_str` over non-pointer words (SIGSEGV in strcmp).
        _mixed: list = []
        for _mf in mixed_field_names(st, gen):
            _mixed.append(_as_str(_mf))
        if len(_mixed) == 0:
            continue
        for m in (st.methods or []):
            ckey = sname + '_' + _as_str(m.name)
            pset: list = []
            for p in (m.params or []):
                pn = _as_str(p[0])
                if pn.startswith('*') or pn == 'self' or pn == 'cls':
                    continue
                if isinstance(p, (tuple, list)) and len(p) > 1 and not _ann_absent(p[1]):
                    continue
                pset.append(pn)
            if len(pset) == 0:
                continue
            found: list = []
            _self_field_stores(getattr(m, 'body', []), found)
            for i in range(len(found)):
                fname = _as_str(found[i][0])
                if fname not in _mixed:
                    continue
                vnode = found[i][1]
                if not isinstance(vnode, gimple_ctypes.IdentExpr):
                    continue
                vn = _as_str(vnode.name)
                if vn not in pset:
                    continue
                if _as_str(param_value_class(gen, ckey, vn)) != 'scalar':
                    continue
                out[ckey + _pv_sep() + vn] = 1
    # Literal-kind evidence from every method call site (`push(None)`,
    # `push(False)`): the argument must be boxed by its kind even when the
    # parameter's non-None values are one scalar kind, or the callee cannot
    # tell None from 0 / False from 0. `_pv_collect_tagged` has the same
    # method-call resolution this pass uses, so the two agree by construction.
    _tagged = _as_dict(getattr(gen, '_pv_tagged_param_obs', None) or {})
    for _tk in _tagged:
        out[_as_str(_tk)] = 1
    gen._param_mixed_field_names = out
    return out


def param_none_literal_names(gen, callee_key) -> set:
    """The parameters of `callee_key` that receive an explicit `None` LITERAL
    at some call site (`_pv_collect_tagged`'s None half, kept apart from the
    bool half so a bool argument does not change a field's representation).

    Read by `mixed_field_names`: `Cell(None)` beside `Cell(1)` over
    `self.value = value` is rule 2 evidence for the FIELD even though the
    parameter's own non-None class is `'scalar'` (that classification
    deliberately ignores `None` arguments)."""
    tbl = _as_dict(getattr(gen, '_pv_param_none_literal', None) or {})
    pre = _as_str(callee_key) + _pv_sep()
    got: set = set()
    for k in tbl:
        _k = _as_str(k)
        if _k.startswith(pre):
            got.add(_k[len(pre):])
    return got


def param_mixed_field_names(gen, callee_key) -> set:
    """The body-side reader of `collect_mixed_field_param_names`: the
    parameters of `callee_key` stored into a mixed field, as a fresh set (the
    stored flat dict is never handed out, so no caller can mutate it)."""
    tbl = _as_dict(getattr(gen, '_param_mixed_field_names', None) or {})
    pre = _as_str(callee_key) + _pv_sep()
    got: set = set()
    for k in tbl:
        _k = _as_str(k)
        if _k.startswith(pre):
            got.add(_k[len(pre):])
    return got


def param_bigint_names(gen, callee_key) -> set:
    """The body-side reader of `_pv_collect_bigint`: the parameters of
    `callee_key` that receive a provably-big integer (an unbounded-int 'I'
    box at run time) at some call site, as a fresh set. `_reset_func` marks
    them may-be-box so an ordering comparison dispatches on the box instead
    of comparing its limb-vector pointer as an integer."""
    tbl = _as_dict(getattr(gen, '_pv_param_bigint_obs', None) or {})
    pre = _as_str(callee_key) + _pv_sep()
    got: set = set()
    for k in tbl:
        _k = _as_str(k)
        if _k.startswith(pre):
            got.add(_k[len(pre):])
    return got


def mixed_box_name(gen, name) -> bool:
    """True iff `name` is a BOX-HOLDING local of this function: declared as the
    `int64_t` box, every store into it a box of its own kind, every read by
    kind. Three sources agree on that representation and this is their one
    answer: a name bound to more than one scalar kind (`mixed_scalar_locals`),
    a name bound to a container beside a scalar (`mixed_value_locals`), and a
    name bound to a tagged generator word beside plain values
    (`tagged_mixed_name`). A PARAMETER whose annotation the body contradicts
    (`boxed_param_names`) is a fourth: its slot is the box for the same
    reason, and the body's stores/reads must use the same representation.
    The store arms, the declaration and the `var` initializer all ask this,
    never the predicates separately."""
    _n = _as_str(name)
    return (_n in mixed_scalar_locals(gen) or _n in mixed_value_locals(gen)
            or _n in boxed_param_names(gen)
            or tagged_mixed_name(gen, _n))


def note_field_slot_kinds(gen, ov, field=None) -> None:
    """Record that the STRUCT FIELD behind the container temp `ov` carries a
    per-slot kinds row (`mojo_list_append_kinded` / `_append_word`).

    The row lives on the runtime list; the compile-time fact has to travel by
    FIELD, because every later read of `self.<field>` lowers to a fresh temp
    whose facts start empty. `_lower_MemberExpr` consults
    `gen._field_slot_kinds` and marks that temp, which is what makes
    `_ls_list` take the `mojo_list_get_boxed` arm instead of the raw int
    accessor (a None/bool box's payload then read as 0). `field` may name
    the `(struct, field)` pair directly, for a store site that reached the
    list through a field spelling (`obj->field`) rather than a member-read
    temp the owners table knows."""
    owners = [field] if field else (
        (getattr(gen, '_struct_field_owners', None) or {}).get(_as_str(ov)))
    if not owners:
        return
    tbl = getattr(gen, '_field_slot_kinds', None)
    if tbl is None:
        tbl = {}
        gen._field_slot_kinds = tbl
    for _pair in owners:
        _sn = _as_str(_pair[0])
        _fn = _as_str(_pair[1])
        _fm = tbl.get(_sn)
        if _fm is None:
            _fm = {}
            tbl[_sn] = _fm
        _fm[_fn] = 1


def fold_kinds_may_mix(gen, dst, src) -> bool:
    """Whether folding `src`'s slots into `dst` can leave a list whose slots
    one static accessor cannot describe.

    The three places one list's slots are folded into another --
    `dst.extend(src)`, a `*src` element of a list/tuple display, and
    `dst + src` -- all end with the runtime describing the result by its
    OWN per-slot kinds row (`mojo_list_extend` copies each slot under the
    kind THAT slot has, `mojo_list_concat` lays the two rows end to end,
    fire_runtime.c), while the codegen side keeps only ONE static element
    type for the result. When the two sides' kinds agree the static
    accessor is exact and the value stays as it is. When they disagree --
    a double folded onto an all-int list, a marked heterogeneous source,
    a string beside ints -- the result must take the read-side mark
    (`gen._word_mark_slot_kinds`) so every later subscript read asks the
    runtime row instead (`_ls_list`'s boxed arm), exactly as a
    heterogeneous literal does. Without the mark
    `xs = [1, 2]; xs.extend([3.5]); print(xs[0])` read the int slot
    through the double accessor (5e-324) while `print(xs)` was already
    correct -- the row was right, the accessor choice was wrong. The
    pinning cases are `extend_float_onto_rowless` / `spread_fresh` /
    `concat_mixed` in `test_container_subscript_static_kinds.py`.

    Three questions, in order:

    * Does either side ALREADY carry per-slot kinds the read side must
      honour -- the `_word_has_slot_kinds` mark (a heterogeneous/None/
      spread-bearing literal, a kinded append, a concat result), or a
      `_struct_slot_kinds` entry that disagrees with itself (a mixed
      `struct.unpack` format, a returned heterogeneous literal)? A
      homogeneous scalar literal answers no here by design: its single
      accessor is exact about its OWN slots, and marking one is what
      sent `u[0]` on a plain `[7, 8]` through the boxed reader
      (`print(u[0]+1)` printed `8.0` -- see `_lower_list_literal`'s
      read-side-marker comment).
    * Do the two sides' recorded element types map to DIFFERENT alphabet
      bytes (`TypeLattice.slot_kind_byte`)? `int` and `int64_t` both map
      to 'i' and describe the same slot kind, so they must not mark each
      other; `double` vs `int64_t`, `char *` vs `int64_t`, a container
      vs a scalar all do. This is the question a homogeneous non-int
      source answers -- `[3.5]` records a runtime row ('d') and NO
      read-side mark, so the first question alone misses it.
    * Is one side's element a PYTHON BOOL and the other's not? A bool
      and an int are the same 0/1 word and `slot_kind_byte` maps both to
      'i', but the row's 'b' byte is the only thing that tells
      `[1, 2, True]` from `[1, 2, 1]` -- the append arm marks every bool
      append for exactly this reason.

    Membership tests before indexed reads, never an untyped `.get()`: a
    `.get` miss on these tables is the shared None box (truthy, non-zero)
    on the self-hosted path.
    """
    _dst = _as_str(dst)
    _src = _as_str(src)
    for _nm in [_dst, _src]:
        if gen._word_has_slot_kinds(_nm) or gen._word_is_runtime_kinded(_nm):
            return True
        if _nm in gen._struct_slot_kinds:
            _sk = gen._struct_slot_kinds[_nm]
            if _sk is _RUNTIME_KINDED_ROW:
                return True
            if len(set(_sk)) > 1:
                return True
    if _dst in gen._elem_types and _src in gen._elem_types:
        _de = gen._elem_types[_dst]
        _se = gen._elem_types[_src]
        if (gimple_ctypes.TypeLattice.slot_kind_byte(_de)
                != gimple_ctypes.TypeLattice.slot_kind_byte(_se)):
            return True
        if (gimple_ctypes.TypeLattice.is_bool(_de)
                != gimple_ctypes.TypeLattice.is_bool(_se)):
            return True
    return False


def body_may_fall_off(body) -> bool:
    """Can execution reach the end of `body` without a `return` / `raise`?

    Python's fall-off-the-end IS `return None`. A function whose other arms
    return a scalar therefore has the `None` half of a rule-2 slot even with
    no explicit `return None` (measured: `only_some` in
    `params/32_implicit_none_return`, `print(only_some(0))` said `0`).

    A conservative syntactic answer: the last statement must be one that
    cannot complete normally. `if` needs every branch terminal (including an
    `else`), `try` needs its body/else and every handler terminal. A loop and
    `match` are treated as able to fall off (a `while True:` is not modelled);
    that can only ADD the epilogue to a function that already returns on every
    real path, where the extra `return` is unreachable."""
    if not body:
        return True
    # `body[len(body) - 1]`, not `body[-1]`: negative indexing of an untyped list is the
    # established self-hosted trap, and it made every body look able to fall off its end
    # (or never) -- `only_some` in params/32 lost its `return None` epilogue.
    s = body[len(body) - 1]
    if isinstance(s, (gimple_ctypes.ReturnStmt, gimple_ctypes.RaiseStmt,
                      gimple_ctypes.ContinueStmt, gimple_ctypes.BreakStmt)):
        return False
    if isinstance(s, gimple_ctypes.IfStmt):
        if not s.else_body:
            return True
        if body_may_fall_off(s.then_body) or body_may_fall_off(s.else_body):
            return True
        _elifs = getattr(s, 'elifs', None) or []
        for _ei in range(len(_elifs)):
            _pair = _elifs[_ei]
            if body_may_fall_off(_pair[1]):
                return True
        return False
    if isinstance(s, gimple_ctypes.TryStmt):
        if s.else_body is not None:
            if body_may_fall_off(s.body) or body_may_fall_off(s.else_body):
                return True
        elif body_may_fall_off(s.body):
            return True
        for h in (getattr(s, 'handlers', None) or ()):
            if body_may_fall_off(getattr(h, 'body', None)):
                return True
        return False
    return True


def call_is_void(gen, node) -> bool:
    """Is this `CallExpr` the call of a function this compile knows returns
    `void` — i.e. Python's implicit `None`?

    A void call used as a VALUE (`r = inv.add(...)`, `print(f())`) is `None`
    in Python, but the lowerer answers the placeholder `int` 0, so the bind
    stored the integer 0 and `print(r)` said `0`. The call site is where the
    answer belongs; it asks the registered return type instead of re-lowering
    (lowering emits statements and would run the call twice). Only a KNOWN
    void callee answers True: an unknown callee keeps the old word."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return False
    # Membership then index, with a typed `str` result and a bool "found" flag:
    # `.get(k)` + `is not None` on the self-hosted path tests the shared None BOX
    # (a non-zero word), so every miss looked like a known callee and a bare
    # `items.append(4)` statement grew a stray `mojo_box_none`.
    _rt: str = ''
    _have: bool = False
    _f = node.func
    _frts = _as_dict(getattr(gen, 'func_return_types', None) or {})
    if isinstance(_f, gimple_ctypes.IdentExpr):
        _nm = _as_str(_f.name)
        if _nm in _frts:
            _rt = _as_str(_frts[_nm])
            _have = True
        else:
            _ks = _as_dict(getattr(gen, '_KNOWN_SIGS', None) or {})
            if _nm in _ks:
                _rt = _as_str(_ks[_nm][0])
                _have = True
    elif isinstance(_f, gimple_ctypes.MemberExpr):
        _ot = ''
        try:
            _ot = _as_str(gen._quick_type(_f.obj))
        except Exception:
            _ot = ''
        _sn = _as_str(gimple_exprtypes._struct_name_of(_ot)) \
            if gimple_ctypes.TypeLattice.ends_in_star(_ot) else ''
        if _sn and _sn in _as_dict(getattr(gen, 'struct_field_types', None) or {}):
            _meth = _as_str(_f.member)
            _key = _sn + '_' + _meth
            if _key in _frts:
                _rt = _as_str(_frts[_key])
                _have = True
            else:
                try:
                    _csym = _as_str(gen._struct_method_csym(_sn, _meth, ''))
                    if _csym in _frts:
                        _rt = _as_str(_frts[_csym])
                        _have = True
                except Exception:
                    _have = False
    return _have and gimple_ctypes.TypeLattice.is_void(_rt)


def is_box_word_expr(gen, el, ev, include_dyn: bool = True) -> bool:
    """Is this lowered `int64_t` value a BOX-HOLDING word, whose kind the
    runtime tag carries rather than the C type?

    Three producers: a mixed-kind LOCAL (`mixed_box_name` — a container beside
    a scalar, or two scalar kinds), a parameter whose annotation the body
    contradicts (`boxed_param_names`, one of the same names), and a value
    already marked as a box/tagged word by its lowering (a call to a
    mixed-return function, a `next()` off a mixed generator, a READ of a mixed
    struct field — stage 5c's `_word_mark_mixed_field`). Storing or appending
    one of these through the int accessor stores the box's own address; the
    word-aware accessor keeps the value.

    `include_dyn=False` is the narrower question a TUPLE literal asks: a
    merely DYNAMIC word (a kind only the runtime knows, e.g. a `uint32` read
    out of a `bitcast` list) is not a box, and appending it through the
    word-aware accessor boxes it — which turned the tuple's slots into boxed
    slots, so `hi, lo = (hilo[1], hilo[0])` destructured BOXES and
    `self._counter[1] += hi` then added a box address (measured: philox.mojo's
    `_incrn`, a GIMPLE type mismatch). A real box (`may_be_box`, `tagged`, a
    mixed-field read, a mixed-kind name) still counts.

    The ONE spelling, shared by the list literal's append, the tuple literal's
    append, the dict store and the arithmetic operand test — a second copy in
    the expression module is what made the tuple literal disagree with the list
    literal about the same element."""
    if gen._word_may_be_box(ev) \
            or gen._word_is_tagged(ev) \
            or (include_dyn and gen._word_is_dyn(ev)):
        return True
    if isinstance(el, gimple_ctypes.IdentExpr):
        _n = _as_str(_as_ident_node(el).name)
        try:
            return mixed_box_name(gen, _n)
        except Exception:
            return False
    return False


def _proven_plain_number(gen, v) -> bool:
    """`v` is a number and nothing else, so it is spelled as one without the
    runtime's kind discrimination: a word proven to be an int (marked, not
    merely unmarked-maybe-box) has no box, container, string or class-handle
    reading to check for, and the decimal IS the answer."""
    return (gen._word_is_int_word(_as_str(v))
            and not gen._word_may_be_box(_as_str(v)))


def class_handle_word(gen, name: str) -> str:
    """The CLASS HANDLE word of a static class `name`: `mojo_class_handle` of
    its `_struct_type_id` tag.

    THE representation of a class value: a registered heap handle, one per tag,
    shared by every lowering that hands the class out (a bare name, an import
    alias, `type(x)`'s answer for an instance, `x.__class__`, a classmethod's
    `cls`). A class word is never a bare integer, so an integer that happens to
    equal a registered tag cannot be read as the class by any word renderer or
    predicate -- the collision the int-equal-to-class-tag printing bug
    described, closed at the representation instead of per call site. The tag
    literal stays visible in the emitted C as the call's argument (the tag is
    still the class table's key and the instances' header word)."""
    _tv = gen._new_val('int64_t',
                       f'(int64_t){gimple_exprtypes._struct_type_id(_as_str(name))}LL')
    return gen._rt_call('int64_t', 'mojo_class_handle', [f"{_tv}"])


def _is_re_match_call(node) -> bool:
    """`x.search(..)` / `.match(..)` / `.fullmatch(..)`. `x` is `re` or a compiled
    pattern, which may be any expression; `box_word_value` also requires the
    result to be a dynamic word, so a typed user method of these names is not one."""
    if not isinstance(node, gimple_ctypes.CallExpr):
        return False
    f = node.func
    if not isinstance(f, gimple_ctypes.MemberExpr):
        return False
    return _as_str(f.member) in ('search', 'match', 'fullmatch')


def box_word_value(gen, value_node, vtype: str, v: str,
                   kind_word: bool = False) -> tuple:
    """The tagged-word spelling of one value, as `(v, vtype)` ready to store
    into an `int64_t` box. Shared by the store into a box-holding NAME
    (`box_mixed_store`) and the argument bound for a box-holding PARAMETER
    (`_box_param_call_args`), so a callee cannot receive a differently-boxed
    value than a local of the same kind would hold.

    A float or str is boxed by its kind (`mojo_box_from_double` /
    `mojo_box_from_str`), a Python bool by `mojo_box_from_bool` so it renders
    True/False, and a literal `None` by `mojo_box_none` so it stays distinct
    from the integer 0 (the two share a bare word otherwise). A plain int is
    boxed with `mojo_box_int`, because the consumers read by kind and a bare
    word would be read as an unboxed integer.

    `kind_word=True` is for a parameter whose body only asks the value's KIND
    (`isinstance(x, int)`, `param_kind_test_names`): there an int must become
    a kind-'v' box even when it is the value 0, because `mojo_box_int` is a
    DE-boxer (it hands a non-box word back unchanged) and the bare 0 is also
    the None/NULL word that every kind test reads as absent. A container is its own word: it
    has no box kind, and the runtime recognises it by its registry membership
    (`mojo_cstr_or_int_str`, `mojo_len_word`, `mojo_truthy_word`). A value
    that already IS a box (a tagged word, or another box-holding name copied
    over) is never re-boxed: `mojo_box_int` on a float box would truncate
    it."""
    if isinstance(value_node, gimple_ctypes.NoneLiteral) \
            or (isinstance(value_node, gimple_ctypes.IdentExpr)
                and gimple_ctypes.TypeLattice.is_none_type(_as_str(value_node.name))):
        return gen._call_expr('int64_t', 'mojo_box_none', []), 'int64_t'
    if vtype in gimple_ctypes._CONTAINER_KIND_TYPES:
        _cw = gen._to_int64(vtype, v)
        # A container-typed CALL RESULT (or any non-literal read) may be the
        # NULL pointer a `return None` of a container-returning callee
        # compiles to. Stored bare into a box-holding local that is the word
        # 0, which `is None` -- answered by the box's kind
        # (`mojo_word_is_none`) -- reports as NOT None: `_vdp = None` then
        # `_vdp = plan(...)` (returning `dict | None`) then
        # `if _vdp is not None: _vdp['helper']` took the subscript on the
        # NULL word. The None this word spells is the shared None box, so a
        # non-literal container store maps NULL to it; a literal can never be
        # NULL and keeps the bare pointer.
        if isinstance(value_node, (gimple_ctypes.ListExpr, gimple_ctypes.DictExpr,
                                   gimple_ctypes.SetExpr, gimple_ctypes.TupleExpr)):
            return _cw, 'int64_t'
        return gen._call_expr('int64_t', 'mojo_box_none_if_null', [('int64_t', _cw)]), 'int64_t'
    if (gimple_ctypes.TypeLattice.is_tstr_template(vtype)
            or gimple_ctypes.TypeLattice.is_tstr_interpolation(vtype)):
        # A Template/Interpolation is a registry-tracked runtime pointer. Its
        # word repr is resolved by registry (`_tstr_word_repr`), so the raw
        # pointer value as an int64_t is the right boxed spelling; a non-literal
        # read maps NULL to the shared None box like any other pointer object.
        _tw = gen._to_int64(vtype, v)
        if isinstance(value_node, gimple_ctypes.TstringLiteral):
            return _tw, 'int64_t'
        return gen._call_expr('int64_t', 'mojo_box_none_if_null', [('int64_t', _tw)]), 'int64_t'
    if gimple_ctypes.TypeLattice.is_double(vtype):
        return gen._call_expr('int64_t', 'mojo_box_from_double', [('double', v)]), 'int64_t'
    if gimple_ctypes.TypeLattice.is_cstr(vtype):
        return gen._call_expr('int64_t', 'mojo_box_from_str', [('char *', v)]), 'int64_t'
    if gimple_ctypes.TypeLattice.is_bytes(vtype):
        return gen._call_expr('int64_t', 'mojo_box_from_bytes', [('void *', v)]), 'int64_t'
    if gimple_ctypes.TypeLattice.is_int_word_or_bool(vtype):
        if gen._word_may_be_box(v) or gen._word_is_tagged(v):
            return v, 'int64_t'
        # An UNANNOTATED local or parameter holds a word of unknown kind
        # (`_cur_untyped_params`: "a container, a string, None or an int"), and
        # may ALREADY be a box a caller made (a forwarded `= None` default, a
        # kind-mixed argument). `mojo_box_int` is a DE-boxer, so on the shared
        # None box it answers the integer 0 — a generator forwarding its own
        # unannotated `dir_fd` into `_isdir(path, dir_fd)`, whose body tests
        # `dir_fd is None`, took the fd branch and read `.st_mode` off a stat
        # HANDLE (globcompiled's recursive `**` walk: `AttributeError:
        # st_mode`). Pass the word through instead: a box keeps its kind, and
        # a plain integer is already the value the callee reads.
        if isinstance(value_node, gimple_ctypes.IdentExpr) \
                and _as_str(value_node.name) in gen._cur_untyped_params:
            return v, 'int64_t'
        # A word of RUNTIME kind (a container-slot read, a recorded dict
        # read) already IS the tagged spelling a literal of the same kind
        # gets above: the boxed accessor answers a double/bool/None slot
        # with its own box and an int/str slot with its bare word. Flattening
        # it with `mojo_box_int` below destroys that kind -- a None box
        # becomes the integer 0, a bool box 0/1, a double box its truncation
        # -- so a tagged-word parameter that identity-tests its argument
        # (`def take_none(x): ... x is None`, a `param_none_test_names`
        # parameter) answered False for `take_none(d["n"])` while the
        # literal and local spellings answered True (measured 2026-12-15:
        # `_t = mojo_dict_subscript_boxed(...); _t2 = mojo_box_int(_t)`).
        # The escape that marks a dict read a runtime-kind word
        # (`_box_escaping_dict_slot_read`) runs before the call-argument
        # boxing, so the dyn mark is present here; the dict-read RECORDS
        # are the same evidence for a path that reaches this function
        # without an escape, and a recorded read's word came from the
        # boxed accessor by construction. A dyn word statically known to
        # be a bool from a BARE source (a bool field, a `bool(...)` call)
        # is the one exception: its word is the bare 0/1, so it still
        # takes the `mojo_box_from_bool` arm below.
        _dsr = getattr(gen, '_dict_slot_reads', None)
        _drsrc = getattr(gen, '_dict_read_src', None)
        if ((_dsr is not None and _as_str(v) in _dsr)
                or (_drsrc is not None and _as_str(v) in _drsrc)
                or (isinstance(value_node, gimple_ctypes.IdentExpr)
                    and ((_dsr is not None
                          and _as_str(value_node.name) in _dsr)
                         or (_drsrc is not None
                             and _as_str(value_node.name) in _drsrc)))):
            return v, 'int64_t'
        # `re.search` and its siblings answer a miss with the bare NULL word.
        # That is a None, not an unknown-kind word, so it must reach a
        # box-holding local as the None box (`m = re.search(..)`, then
        # `m = None` on some path, then `if m is not None`).
        if gen._word_is_dyn(v) and _is_re_match_call(value_node):
            return gen._call_expr('int64_t', 'mojo_box_none_if_null',
                                  [('int64_t', gen._to_int64(vtype, v))]), 'int64_t'
        if gen._word_is_dyn(v) \
                and not gimple_exprtypes.is_python_bool_expr(gen, value_node):
            return v, 'int64_t'
        # A dyn-object READ (a dispatch-getattr result: a Namespace
        # attribute, an erased-receiver field) is the same unknown-kind
        # word: it may already be the shared None box (a dynattr store
        # of None), and `mojo_box_int` on that box answers the integer
        # 0 — the value arrives at the callee as a REAL zero and its
        # `x is None` test takes the value arm (a20n467:
        # `f(args.json_output)` bound the int 0 for None). Pass the
        # word through exactly as the unannotated-parameter arm above:
        # a box keeps its kind, a plain integer is already the value.
        if isinstance(value_node, gimple_ctypes.MemberExpr) \
                and gen._word_is_dyn(v):
            return v, 'int64_t'
        _w = gen._to_int64(vtype, v)
        if gimple_exprtypes.is_python_bool_expr(gen, value_node):
            return gen._call_expr('int64_t', 'mojo_box_from_bool', [('int64_t', _w)]), 'int64_t'
        if kind_word:
            return gen._call_expr('int64_t', 'mojo_box_int_value', [('int64_t', _w)]), 'int64_t'
        return gen._call_expr('int64_t', 'mojo_box_int', [('int64_t', _w)]), 'int64_t'
    return v, vtype


def box_mixed_store(gen, value_node, vtype: str, v: str, name) -> tuple:
    """The store of `v` (C type `vtype`, from `value_node`) into the
    box-holding local `name`, as `(v, vtype)` ready to store into the
    `int64_t` box. Returns the input unchanged for a value that needs no box.

    Only a box-holding local of C type `int64_t` is boxed; anything else
    keeps its own type and the caller's refusal decides it. The per-kind
    dispatch itself is `box_word_value` — the same one a call argument for a
    box-holding parameter goes through."""
    if (not gimple_ctypes.TypeLattice.is_word(gimple_ctypes._var_of(gen, _as_str(name), 'int64_t'))):
        return v, vtype
    return box_word_value(gen, value_node, vtype, v)


def boxed_capture_none_store(gen, name, value_node, vtype: str, v: str) -> tuple:
    """The store of `v` (C type `vtype`) into a HEAP-BOXED ({mut}-captured)
    local, as `(vtype, v)` ready to store into the local's cell.

    A cell whose resolved type is a machine word (`int64_t *`: the local is
    bound to None and to a value the join cannot give one C type, e.g.
    `e: int | None = None` then `nonlocal e; e = 5` in a closure) reads its
    None through `mojo_word_is_none`, which answers True only for the shared
    None box. A bare `0` written for `None` is therefore read back as "not
    None", and `if e is not None:` took the value arm for a None. A literal
    None is stored as `mojo_box_none()` here, the same spelling
    `box_word_value` gives every other box-holding store; every other store
    keeps its lowered value unchanged.
    """
    _cell = (getattr(gen, '_boxed_mut_locals', None) or {}).get(_as_str(name))
    if _cell is None or not gimple_ctypes.TypeLattice.is_word(_cell):
        return vtype, v
    if not (isinstance(value_node, gimple_ctypes.NoneLiteral)
            or (isinstance(value_node, gimple_ctypes.IdentExpr)
                and gimple_ctypes.TypeLattice.is_none_type(_as_str(value_node.name)))):
        return vtype, v
    return 'int64_t', gen._call_expr('int64_t', 'mojo_box_none', [])


def _declare_var(gen, name: str, ctype: str, elem: str | None = None, force: bool = False):
    """Register a C-level declaration for Python local `name`.

    Default (force=False): first-decl-wins — if `name` was already
    declared (e.g. the SAME loop-variable name reused across two
    separate sibling `for` loops with different element types), this
    is a deliberate no-op; later reads keep coercing to the FIRST
    declared type. Load-bearing; do not change.

    force=True is for the one case that needs the OPPOSITE behavior:
    a `for` loop whose target name self-shadows its own iterable
    (`for tail in tail:`) — by the time `_declare_var(var, elem)` runs
    for the loop target, `var` is already registered (as the
    iterable's own type) from BEFORE the loop even started, so the
    default no-op guard would leave the stale type/declaration in
    place. force=True mints a genuinely fresh, non-colliding C
    identifier for `name`, records the rename in `self._c_names` (so
    `_lower_IdentExpr`'s `_c_names.get(name, name)` picks it up for
    every subsequent read/write of `name` in the loop body), and
    overrides `self.var_types[name]`/`self._elem_types[name]` to the
    new, correct type — never touching the OLD declaration (still
    valid C, just no longer reachable under `name`).
    """
    # Chokepoint guard, same as _new_temp/_safe_coerce_emit: `ctype` is C
    # TYPE text, and this backend erases an uninferable `str` to int64_t.
    # The `decls.append(f"  {ctype} {c_name};")` calls below would then
    # write the string's ADDRESS as the type — `47303466400 * _t34;`.
    ctype = gimple_ctypes._elem_name(ctype)
    if force:
        # The shadow counter is `gen._shadow_seq_box`, NOT `temp_counter`.
        # `temp_counter` restarts at 0 in every function's prologue, and every
        # function's `decls` are all emitted into ONE translation unit -- so two
        # functions could mint the same `_shadow7_n` and the second use
        # inherited the first one's declared type. A box rather than a bare int
        # because each imported module is emitted by a throwaway temp_gen; the
        # box is shared by reference (see emit_resolve's temp_gen sharing
        # block), and a bare int would restart in each one.
        #
        # Measured in the self-host closure: `module_gen.py`'s
        # `{_safe_name(n) for n in _imported_names}` is a set-of-str
        # comprehension whose loop variable is `char *`, and it collided with
        # an `int64_t` `_shadow272_n` from another function, so
        # `char * = mojo_set_iter_val_str(...)` would not gimplify. One
        # translation unit needs one counter.
        # `if force:` and NOT `if force and name in gen.var_types:` -- a
        # self-shadowing loop target must ALWAYS get its own C variable,
        # which is what this branch's own docstring above promises. The old
        # `and name in var_types` guard made the behaviour depend on whether
        # a PREVIOUS loop with the same target name had already cleaned up
        # after itself: when it had, this call fell through to the normal
        # path, which reuses `gen._c_names[name]` -- i.e. the earlier loop's
        # C identifier, declared with the earlier loop's element type.
        #
        # Measured: `gen_module_impl` has two self-shadowing loops both named
        # `_n` (`for _n in _n`). One iterates ints and the other
        # `{_safe_name(n) for n in _imported_names}` iterates a set of
        # strings, so the second needs `char *` and the shared variable was
        # declared `int64_t` -- `char * = mojo_set_iter_val_str(...)` then
        # failed to gimplify. Distinct variables per loop, always.
        gen._shadow_seq_box[0] += 1
        # Module-level `re` (imported at the top of this file), NOT a
        # function-local `import re as _re`: the self-hosted lowering routes
        # `re.sub` with a literal pattern through its own regex engine but
        # raises "module 're' is not compiled into this binary" for an aliased
        # local import -- which made every self-shadowing loop target (any
        # input with a second `for x in ...` over the same name) fail with
        # "compile_to_gimple failed".
        safe = re.sub(r'[^a-zA-Z0-9_]', '_', name.strip('`'))
        if safe and safe[0].isdigit():
            safe = '_' + safe
        c_name = f"_shadow{gen._shadow_seq_box[0]}_{safe}"
        gen._c_names[name] = c_name
        gen.decls.append(f"  {ctype} {c_name};")
        _var_put(gen, name, ctype)
        if elem is not None:
            _elem_put(gen, name, elem)
        else:
            gen._elem_types.pop(name, None)
        return
    if name not in gen.var_types:
        # Strip backtick-quoted Mojo identifiers (e.g. `6bit` → _6bit)
        if name.startswith('`') and name.endswith('`') and len(name) > 2:
            inner = name[1:-1]
            if inner and inner[0].isdigit():
                inner = '_' + inner
            c_name = re.sub(r'[^a-zA-Z0-9_]', '_', inner)
            gen._c_names[name] = c_name
            gen.decls.append(f"  {ctype} {c_name};")
            _var_put(gen, name, ctype)
            if elem is not None:
                _elem_put(gen, name, elem)
            return
        # Rename C keywords, macro names, and C library functions to avoid conflicts
        if name in gimple_ctypes._C_PARAM_EXTRA_KEYWORDS or name in gimple_ctypes._C_MACRO_NAMES:
            c_name = f"_kw_{name}"
        elif name in gimple_ctypes._C_KEYWORDS:
            c_name = f"_{name}"
        elif name in gimple_ctypes._C_RESERVED_FUNCS:
            # Local variable shadows a C library function; rename to avoid
            # "invalid call to non-function" when the function is called later
            c_name = f"_var_{name}"
        elif name in (getattr(gen, 'struct_field_types', None) or {}):
            # Local variable shadows a STRUCT TYPE NAME. Distinct from the
            # three cases above, and worse, because it breaks a DECLARATION
            # rather than a call: the struct is emitted as
            # `typedef struct Lit { ... } Lit;` at module scope, and a local
            # `int64_t Lit;` shadows that typedef for the rest of the
            # translation unit, so a later temp declared with that struct's
            # pointer type becomes `Lit * _t32;` -- which no longer parses as a
            # declaration at all. GCC then reports it as an EXPRESSION
            # statement `(*_t32);` and says "'_t32' undeclared", which points
            # at the temp and not at the real cause, the local three lines up.
            #
            # Real: `mojo/middle/offload.py`'s `rewrite_gemm` does
            # `I = gctypes.IdentExpr` / `Lit = gctypes.IntLiteral` as plain
            # locals, and its `isinstance(x, Lit)` checks make the compiler
            # mint a `Lit *` temp, so the self-host closure could not compile
            # its own GPU module. Same class as the `module_gen.py` `_lens`
            # set/dict collision: a name serving two roles in one scope, where
            # the compiled path freezes one meaning and the other breaks.
            #
            # Renaming the LOCAL (not the struct) is the right direction: the
            # struct name is load-bearing across the whole unit -- field
            # accesses, constructor calls, and every other function's
            # `Lit *` temp -- whereas this local is function-scoped and every
            # reference to it already resolves through `_c_names`.
            c_name = f"_var_{name}"
        elif (name in gen.imported_symbols
              and gen.imported_symbols[name].get('return_type', 'int64_t') != 'unknown'):
            # Local variable shadows an imported *function* (not a module import) —
            # rename the local so the extern decl and local variable don't conflict.
            # Module imports have return_type='unknown'; functions default to 'int64_t'.
            c_name = f"_local_{name}"
        else:
            c_name = name
        if c_name != name:
            gen._c_names[name] = c_name
        gen.decls.append(f"  {ctype} {c_name};")
        _var_put(gen, name, ctype)
    if elem is not None:
        _elem_put(gen, name, elem)


def bare_write_targets_global(gen, name: str, require_read: bool = True) -> bool:
    """Whether a bare-name store to `name` lands on THIS module's globals
    struct field.

    True at module scope (`_in_toplevel_gen`), for a name this function
    declared `global` (`_func_declared_globals`), and — when `require_read` is
    True — for a name this function has ALREADY lowered a bare read of as
    this module's global during the current body (`_func_global_reads`, set
    by emit_exprs._lower_IdentExpr when `bare_global_read_plan` wins). That
    last arm keeps the BUG-2026-018 read-then-write interpreter-parity shape
    (`_passed = _passed + 1`): the RHS read resolves to the module global and
    the store must update the same storage. A first-binding write that never
    read the name through the global path (`g = 5` in a function) is NOT
    routed here — Python scoping and fire.py's interpreter both bind a local
    and leave the module global untouched.

    `require_read=False` is the historical implicit-bare arm for `_write_dest`
    (augmented-assignment and other direct-write paths whose lowering does
    not go through `_gen_stmt_AssignStmt`'s routing branch)."""
    if name not in gen._global_var_types:
        return False
    if gen._in_toplevel_gen:
        return True
    if gimple_exprtypes._name_set_has(
            getattr(gen, '_func_declared_globals', None), name):
        return True
    if require_read and not gimple_exprtypes._name_set_has(
            getattr(gen, '_func_global_reads', None), name):
        return False
    return (name not in gen.var_types
            and getattr(gen, '_global_to_module', {}).get(name) in (
                None, (gen.module_name if len(gen.module_name) > 0 else "root")))


def _write_dest(gen, name: str) -> str:
    """Return the C lvalue for a write to variable `name`.
    Inside a closure, captured variables must be written through the env pointer."""
    # BUG-2026-035 (residual D): THE central fw-discard. Every store that
    # resolves its lvalue here — AssignStmt/VarDecl/AugAssign locals, tuple
    # unpacking, for/with targets, out-params, closure-capture stores —
    # invalidates the name's fixed-width provenance, because the store may
    # write ANY value (a bignum box included) into it. The discard is
    # permanent and conservative: the proven re-add sites (the AssignStmt
    # local path, VarDecl, AugAssign) re-assert fw status afterwards ONLY
    # when the stored value is itself fw-evidenced, and a `var` shadow
    # inside a block records its pre-store state in `_fw_block_frames` so
    # `_close_block_scope` can undo it. Missing a store site here would
    # leave a stale fw mark and a native op on a bignum — the silent
    # corruption this table exists to prevent — which is why the hook is at
    # the lvalue chokepoint rather than at each store statement.
    gen._fw_locals.discard(_as_str(name))
    if name in gen._captures and gen._env_param:
        mut_ptr = getattr(gen, '_gimple_mut_ptr', None)
        if mut_ptr and name in mut_ptr:
            # `{mut}`-capture-spec (ClosureInfo.mut_names): the env
            # field is a POINTER to the real outer local, preloaded
            # into `mut_ptr[name]` once at closure entry (see
            # _gen_lifted_closure) -- dereference it so the write
            # lands on the outer local itself, not a private copy.
            return f'*{mut_ptr[name]}'
        return f'{gen._env_param}->{gimple_ctypes._c_field_name(name)}'
    if name in gen._boxed_mut_locals:
        # This function's OWN local is heap-boxed (a pointer variable,
        # `{ctype} * name`) because some nested closure captures it BY
        # REFERENCE -- see _seed_mut_captured_local_types's docstring.
        # Dereference the pointer directly (no need to preload: unlike
        # `_gimple_mut_ptr` above, this name IS already a plain,
        # directly-named local pointer, not behind a struct
        # component_ref, so `*name` is already valid GIMPLE).
        return f'*{gen._cname(name)}'
    # A `global x` declaration inside a nested function, OR a plain
    # top-level statement genuinely AT module scope (no `global` needed
    # there — see _gen_stmt_AssignStmt's identical `_in_toplevel_gen`
    # check, which this mirrors): both need the write routed to the
    # module globals struct field, not a bare (never-declared) local.
    # Missing the `_in_toplevel_gen` half of this meant ANY top-level
    # augmented assignment to a global (`X += (4,)`, no enclosing
    # function at all — real Python code, e.g. the stdlib's own
    # _compat_pickle.py: `PYTHON2_EXCEPTIONS += ("WindowsError",)`)
    # emitted a write to an undeclared bare local ("PYTHON2_EXCEPTIONS
    # undeclared (first use in this function)") instead of the global —
    # a hard compile failure, not just a silently-dropped update.
    if bare_write_targets_global(gen, name, require_read=False):
        # BUG-2026-018 (box.3d/game test_framework): a write to a bare name
        # that is THIS module's own global, from a function that never
        # declared `global name`, must land on the globals struct for the
        # augmented/read-then-write shapes this shared destination serves
        # (`_passed = _passed + 1` in check() wrote a dead temp before the
        # fix; every suite printed 0/0). This mirrors the IdentExpr READ
        # path's exact condition (un-shadowed + owned by this module or
        # unowned), keeping reads and writes on the SAME storage. Plain
        # first-binding assignments do not reach this arm as bare writes —
        # `_gen_stmt_AssignStmt`/`_gen_stmt_MultiAssignStmt` route only a
        # read-then-write or declared/toplevel store to the field, and the
        # local path declares `name` in `var_types` before calling here.
        # `global x` declared in this function — write to the module
        # globals struct, mirroring the AssignStmt write path's routing
        # (otherwise AugAssign `x += 1` on a global emitted a LOCAL
        # write, leaving the global unchanged: "counter undeclared").
        #
        # Always target THIS module's own struct (self._current_module_
        # ctx), never `_global_to_module.get(name)` — that map is a
        # SHARED, whole-transitive-tree, name-keyed "first module to
        # claim this bare name wins" map (see gen_module's Phase 1.7 /
        # "Module-level globals" passes and bugs/hard/CODEGEN_module_
        # globals_cross_contamination_via_imported_stmts.md), so when
        # two genuinely DIFFERENT modules each declare their own
        # same-named top-level global (e.g. every file's own `HERE =
        # ...`), it can point at whichever module happened to be
        # scanned FIRST — not necessarily this one. But a `global name`
        # statement (or a bare top-level statement) unambiguously means
        # "THIS function's/THIS statement's own enclosing module's
        # global" under real Python scoping, regardless of what any
        # OTHER module also happens to call itself — and Mechanism 1's
        # fix (that same doc) already guarantees this module's own
        # struct genuinely has a field for `name` whenever this branch
        # fires, since its globals-struct scan is scoped to this
        # module's own statements only. Mirrors _gen_stmt_AssignStmt's
        # and _gen_stmt_MultiAssignStmt's own `_in_toplevel_gen`
        # branches, which already use this exact same direct-current-
        # module routing for the identical reason.
        safe_module = gimple_ctypes._c_field_name(gen._current_module_ctx or "root")
        # Every write that reaches here (augmented and multi-target assignment,
        # `var` declarations, range-loop targets, ...) bypasses
        # `_note_global_store_types`, so it cannot be vouched for as the one
        # binding `_global_generator_api` recorded: poison it.
        gen._global_generator_api_poisoned.add(global_generator_key(safe_module, name))
        return f"_{safe_module}_globals.{gimple_ctypes._c_field_name(name)}"
    return gen._cname(name)






def _class_ref_captures(gen, func_name: str) -> dict:
    """`{name: pointee ctype}` of the enclosing locals that a class declared
    in `func_name` captures BY REFERENCE.

    Filled by `module_gen._gmi_apply_class_ref_types` (the names come from
    `_gmi_capture_nested_class_enclosing_reads`, the types from the closure
    scan). They are boxed with the same heap-box machinery as a nested
    closure's `{mut}` capture: the class statement installs the BOX pointer,
    so a method sees the variable's CURRENT value, like CPython's cell."""
    _all = getattr(gen, '_class_ref_locals', None)
    if not _all:
        return {}
    _one = _all.get(func_name)
    if not _one:
        return {}
    return _one


def _class_ref_captures_deep(gen, func_name: str) -> dict:
    """`_class_ref_captures` for `func_name` AND every lifted closure nested
    in it, transitively.

    A class declared in a nested `def` boxes the enclosing local in the
    outer function and forwards the box through the closure env, so the
    owner is not the function whose `class` statement installs it. Ownership
    of that box is therefore a question about the owner's DESCENDANTS, not
    just about classes written directly in its own body. `_all_closures` is
    the parent -> {name: ClosureInfo} map the closure scan already built;
    walking it (rather than testing name prefixes, which a function name can
    forge) names exactly the descendants whose lifted functions were
    emitted from this one."""
    names = dict(_class_ref_captures(gen, func_name))
    _all = getattr(gen, '_all_closures', None)
    if not _all:
        return names
    _stack: list = [func_name]
    _seen: set = set()
    while _stack:
        _f = _as_str(_stack.pop())
        if _f in _seen:
            continue
        _seen.add(_f)
        _children = _all.get(_f)
        if not _children:
            continue
        for _k in sorted(list(_children)):
            _ln = _as_str(getattr(_children[_k], 'lifted_name', ''))
            if _ln == '' or _ln in _seen:
                continue
            _stack.append(_ln)
            _more = _class_ref_captures(gen, _ln)
            for _n in sorted(_more):
                if _n not in names:
                    names[_n] = _more[_n]
    return names


def _plan_mut_captured_params(gen, node, func_name: str):
    """Record which PARAMETERS of `func_name` a nested closure captures
    BY REFERENCE, and mint the C identifier each one is declared under.

    Runs BEFORE the parameter list is turned into a C signature, which is
    the entire reason it is separate from `_seed_mut_captured_local_types`:
    a by-reference capture needs a heap BOX, and a box is a pointer local
    that has to carry the SOURCE-LEVEL name (`_boxed_mut_locals` keys
    every later read/write/dereference off that name, and the closure
    seeding stores `_cname(name)` into the env field). A parameter is
    already declared under that name, so the incoming parameter has to be
    declared under a different C identifier and the box local seeded from
    it in the prologue.

    Without this, a mut-captured parameter kept its plain scalar
    declaration (`_seed_mut_captured_local_types` skips any name already
    in `var_types`, and a parameter always is) while the closure it feeds
    declares a POINTER env field -- so the seeding stored an `int64_t`
    into an `int64_t *` field: a hard `-Wint-conversion` error. Real
    repro: `Tools/wasm/wasi/__main__.py`'s
    `def subdir(working_dir, *, clean_ok=False)`, whose doubly-nested
    `wrapper` declares `nonlocal working_dir`.

    Only PLAIN parameters qualify. A `*args`/`**kwargs` parameter is
    already a pointer in its own right, and boxing one would change the
    function's ABI for no gain (its captured type is the container, and a
    `MojoList *`/`MojoDict *` box holds it correctly without one)."""
    for _ci in sorted(getattr(gen, '_all_closures', {}).get(func_name, {}).values(), key=lambda _x: (_as_str(getattr(_x, 'lifted_name', '')), _as_str(getattr(getattr(_x, 'inner_def', None), 'name', '')))):
        _cap_types = gimple_ctypes.captures_dict(_ci.captures)
        for _mn in _ci.mut_names:
            if _mn not in _cap_types or _mn in gen._mut_boxed_param_c:
                continue
            for _pn, _pt in (node.params or []):
                if _pn != _mn or _pn.startswith('*'):
                    continue
                gen._mut_boxed_param_c[_mn] = f"_mutbox_{gen._param_safe_name(_mn)}"
                break
    # A class declared in this function captures enclosing names by reference
    # too (`_class_ref_captures`). Match on the BARE parameter name, because a
    # `*args`/`**kwargs` parameter is stored as `*name` in `node.params` while
    # the capture name is bare; this is a class attribute, not a closure env
    # field, so the box is a real pointer and the varargs ABI box is the right
    # one (the closure rule above skips them for a different reason).
    _ref_names = _class_ref_captures(gen, func_name)
    for _crn in sorted(_ref_names):
        if _crn in gen._mut_boxed_param_c:
            continue
        for _pn, _pt in (node.params or []):
            if _as_str(_pn).lstrip('*') != _crn:
                continue
            gen._mut_boxed_param_c[_crn] = f"_mutbox_{gen._param_safe_name(_crn)}"
            break


def _seed_mut_captured_local_types(gen, func_name: str):
    """For every local of `func_name` that some nested closure captures
    BY REFERENCE (ClosureInfo.mut_names), declare it as a heap-boxed
    POINTER (`self._boxed_mut_locals[name] = pointee_ctype`) instead of
    an ordinary scalar, and register the pointer-typed declaration now,
    before that local's own VarDecl statement is compiled (`_declare_
    var` is a no-op for a name already in `var_types` -- the same
    "declared by an earlier pass" mechanism `_inferred_var_types`
    already relies on, see `_enclosing_scope_with_locals`'s docstring).

    Boxing (not just taking `&local` of an ordinary stack scalar, this
    method's first design) is required, not a style choice: `-fgimple`
    rejects a stack local's address being taken ANYWHERE in the
    function if that same local is also cast-assigned or directly
    `return`ed elsewhere in the SAME function -- confirmed via a
    hand-reduced repro ("non-register as LHS of unary operation" /
    "invalid operand in return statement") after this by-reference-
    capture feature's own stdlib-dylib regression check hit it for
    real on `std/memory/span.mojo`'s `Span.count` (`var count = 0`,
    later `return count` in the SAME function that also captures
    `count` by reference into a nested `do_count` closure -- exactly
    this shape). A never-address-taken pointer local sidesteps the
    restriction entirely: ordinary GIMPLE rules apply to the pointer
    variable itself, and only its separately-allocated pointee is
    dereferenced.

    `_gen_stmt_VarDecl`/`_lower_IdentExpr`/`_write_dest`/`_type_of`
    each consult `self._boxed_mut_locals` to malloc the box at
    declaration time and route every later read/write through a
    dereference instead of a bare identifier.

    A mut-captured PARAMETER takes the same treatment, with two
    differences forced by it already having a declaration: the
    declaration is emitted directly (`_declare_var` is a no-op for a
    name `var_types` already holds) and OVERWRITES the parameter's
    recorded `var_types` entry with the pointer ctype, because that
    entry is what `_type_of`'s own boxed-local branch exists to
    correct. See `_plan_mut_captured_params`."""
    for ci in sorted(getattr(gen, '_all_closures', {}).get(func_name, {}).values(), key=lambda _x: (_as_str(getattr(_x, 'lifted_name', '')), _as_str(getattr(getattr(_x, 'inner_def', None), 'name', '')))):
        cap_types = gimple_ctypes.captures_dict(ci.captures)
        # SORTED, and load-bearing. `ci.mut_names` is a frozenset, so
        # iterating it directly emitted the boxed-pointer declarations in
        # Python string-hash order -- which changes with PYTHONHASHSEED,
        # i.e. between processes on the same machine and the same source.
        # Measured on stdlib test/runtime/test_locks.mojo: seeds 0/1/2/4/6/
        # 7/10/12 emit `int64_t * _;` before `int64_t * rawCounter;` and
        # seeds 3/5/8/9/11 emit them the other way round -- two byte-
        # different .ci files for one module, stable only within a process.
        # That is a reproducibility bug with teeth: it makes every
        # "generated C is byte-identical" claim seed-dependent unless the
        # seed was pinned, and bootstrap's stage1 == stage2 == stage3
        # comparison is exactly the check it can silently defeat. Same
        # reason as the sorted() in _emit_mut_local_box_allocs below.
        for mn in sorted(ci.mut_names):
            if mn not in cap_types:
                continue
            if mn in gen._mut_boxed_param_c:
                ctype = cap_types[mn]
                gen._boxed_mut_locals[mn] = ctype
                gen.decls.append(f"  {ctype} * {gen._cname(mn)};")
                _var_put(gen, mn, f"{ctype} *")
                continue
            if mn not in gen.var_types:
                ctype = cap_types[mn]
                gen._boxed_mut_locals[mn] = ctype
                # _declare_var (not a bare var_types assignment): must
                # actually EMIT the C declaration here too, since this
                # runs before the local's own VarDecl statement is
                # compiled -- `_declare_var` is a no-op (by design) for
                # a name already in `var_types`, so if we only set the
                # dict entry without also declaring it, nothing would
                # ever emit the real C declaration at all (a real
                # "'name' undeclared" gcc error, hit and fixed during
                # this feature's own verification).
                gen._declare_var(mn, f"{ctype} *")
    # The class-declared-here by-reference captures (`_class_ref_captures`):
    # same box treatment. The C type came from the closure scan's typing of
    # the enclosing scope, and a parameter among them was given a second C
    # name by `_plan_mut_captured_params`, exactly as above.
    _ref_types = _class_ref_captures(gen, func_name)
    for _crn in sorted(_ref_types):
        ctype = _as_str(_ref_types[_crn])
        if (gimple_ctypes.TypeLattice.is_no_type(ctype) or gimple_ctypes.TypeLattice.is_void(ctype) or gimple_ctypes.TypeLattice.is_none_type(ctype) or gimple_ctypes.TypeLattice.is_unsolved(ctype)):
            ctype = 'int64_t'
        if _crn in gen._mut_boxed_param_c:
            gen._boxed_mut_locals[_crn] = ctype
            gen.decls.append(f"  {ctype} * {gen._cname(_crn)};")
            _var_put(gen, _crn, f"{ctype} *")
            continue
        if _crn not in gen.var_types:
            gen._boxed_mut_locals[_crn] = ctype
            gen._declare_var(_crn, f"{ctype} *")


def _emit_mutable_default_prologue(gen, fn) -> None:
    """Give every parameter whose declared default is a MUTABLE container
    LITERAL (`def push(item, bucket=[])`) its one shared instance, at the top
    of the callee's own body.

    Python evaluates a default expression ONCE, at `def` time, so every call
    that omits the parameter appends to the SAME container: params/06's
    `push(1); push(2)` answers 1 then 2, and three bare calls give 1, 2, 3.
    The call sites cannot own that instance — there is one per call site, not
    one per definition — and they already pad the omitted argument with a
    typed NULL (`_default_expr_to_pair`), which is exactly the sentinel this
    prologue claims: a NULL container parameter means "the caller omitted it".
    The callee then substitutes the shared instance
    (`mojo_default_container`, whose `slot` is the function-scope static
    declared here, so it is per-DEFINITION and initialised exactly once).

    A TUPLE default is skipped: it is immutable, so rebuilding it per call is
    the same value and needs no shared storage. An explicitly passed `None`
    also arrives as NULL and takes the default — the one residual this
    representation has, and the same one every container-parameter NULL
    already carries.

    Called from the PLAIN-function prologue only. A struct METHOD's body is
    `__GIMPLE`-tagged and the strict dialect rejects `&<static>`, so a method's
    mutable default keeps its previous behaviour (an omitted argument arrives
    NULL) until that path gets a module-scope holder.
    """
    _dflts = getattr(fn, 'param_defaults', None) or {}
    if not _dflts:
        return
    for _p in (getattr(fn, 'params', None) or []):
        if not isinstance(_p, (tuple, list)) or len(_p) < 1:
            continue
        _pn = _as_str(_p[0])
        if _pn.startswith('*'):
            continue
        _dv = _dflts.get(_pn)
        if isinstance(_dv, gimple_ctypes.ListExpr):
            _kind = 0
        elif isinstance(_dv, gimple_ctypes.DictExpr):
            _kind = 1
        elif isinstance(_dv, gimple_ctypes.SetExpr):
            _kind = 2
        else:
            continue
        _ct = _as_str(gimple_ctypes._var_of(gen, _pn))
        if not (gimple_ctypes.TypeLattice.is_list(_ct)
                or gimple_ctypes.TypeLattice.is_dict(_ct)
                or gimple_ctypes.TypeLattice.is_set(_ct)):
            continue
        try:
            _fsym = _as_str(gen._func_csym(_as_str(getattr(fn, 'name', 'f'))))
        except Exception:
            _fsym = _as_str(getattr(fn, 'name', 'f'))
        _holder = (f"_mdef_{gimple_codegen._safe_name(_fsym)}"
                   f"_{gimple_codegen._safe_name(_pn)}")
        gen.decls.append(f'  static int64_t {_holder};')
        _cn = gen._cname(_pn)
        # ONLY when the caller omitted the argument (the call site pads a
        # missing container default with a typed NULL). An explicitly passed
        # container must be used as-is: without this branch every call shared
        # the one instance and params/06's `push(3, [])` answered 3.
        _zero = gen._new_temp('int64_t')
        gen._cast_into(_zero, 'int64_t', '0')
        _miss = gen._new_temp('_Bool')
        gen._binop_into(f"{_miss}", f"{_cn}", '==', f"{_zero}")
        _bb_def = gen._new_bb()
        _bb_done = gen._new_bb()
        gen._cond_goto(f"{_miss}", _bb_def, _bb_done)
        gen._emit_label(_bb_def)
        _v = gen._call_expr('void *', 'mojo_default_container',
                            [('int64_t *', f'&{_holder}'),
                             ('int64_t', str(_kind))])
        _ip = gen._cast('int64_t', _v)
        gen._cast_into(_cn, _ct, _ip)
        gen._emit_label(_bb_done)


def _emit_mut_local_box_allocs(gen, fn=None):
    """Allocate the heap box for every heap-boxed mutable local (see
    _seed_mut_captured_local_types) ONCE, in the function's prologue.

    History: the box used to be allocated by _gen_stmt_VarDecl at the
    local's `var x = ...` statement, which silently assumed the first
    binding of any `{mut}`-captured local is always a Mojo-style VarDecl.
    Real Python source (the compiler's other first-class input -- e.g.
    Tools/cases_generator/analyzer.py's `nonlocal next_opcode` closure,
    whose first binding is a PLAIN `next_opcode = 1` AssignStmt) never
    goes through _gen_stmt_VarDecl at all, so the box was never
    allocated while every read/write still dereferenced the pointer --
    a write through an uninitialized pointer local (observed as a NULL
    or garbage-address segfault mid-function). Allocating unconditionally
    here also fixes two latent identity hazards of the per-statement
    scheme: a VarDecl re-executed by its enclosing loop re-malloc'd a
    fresh box each iteration (the nested closure's env kept pointing at
    the stale one, so nonlocal updates after rebinding silently split
    into two cells), and a first binding lexically inside one branch but
    executed via another path left the box unallocated on that path.
    Prologue allocation gives the box exactly-once, call-scoped
    semantics -- matching Python's own per-call cell model. Must run
    AFTER _seed_mut_captured_local_types (which emitted the `{ctype} *
    name` declarations) and BEFORE any body statement; both plain-
    function and struct-method generation call it immediately after
    seeding for exactly that reason. The malloc/cast two-step mirrors
    the env-struct allocator's pattern (`-fgimple` rejects a direct
    `name = ({ctype} *) malloc (...)` single statement, and needs a
    literal byte count rather than `sizeof(scalar)` -- see
    _SCALAR_CTYPE_SIZE's docstring).

    `fn` is the FunctionDef whose prologue this is. When every closure built
    in it provably dies with the call (`_no_closure_escapes`), each box is
    also freed at the function's exits: its lifetime is the call's, not the
    closure's, once nothing built here can outlive the call. Each box is
    registered exactly the way `register_nested_env_free` registers an env --
    a plain malloc block, a `mojo_cleanup_push_ptr` thunk for the unwind, and
    a bare `free` at `emit_return_frees`/`emit_fallthrough_frees`. Fail-closed:
    an unprovable function keeps its boxes, which is today's leak."""
    if not gen._boxed_mut_locals:
        return
    owned = fn is not None and _no_closure_escapes(fn)
    # A box that a CLASS captures must NOT be freed at this function's exit
    # even when no closure escapes: the class's instances keep the box
    # pointer, and the class object/instance can outlive the call. This is
    # the same bounded leak the coroutine capture boxes accept (a real
    # lifetime-tracked free is future work, not correctness of the value).
    _class_ref_here = _class_ref_captures_deep(
        gen, getattr(gen, 'current_func_name', '') or '')
    for mn in sorted(gen._boxed_mut_locals):
        ctype = gen._boxed_mut_locals[mn]
        cname = gen._cname(mn)
        vp = gen._rt_call('void *', 'malloc', [f"{gen._scalar_ctype_size(ctype, 8)}"])
        build.assign(gen, f'{cname}', f'({ctype} *) {vp}')
        if owned and mn not in _class_ref_here:
            gen._owned_box_names.add(mn)
            gen._rt_void('mojo_cleanup_push_ptr', [f"{cname}"])
        _box_param_c = gen._mut_boxed_param_c.get(mn)
        if _box_param_c:
            # A mut-captured PARAMETER: the box is fresh, so copy the
            # incoming value in through a register temp. `-fgimple`
            # rejects a cast expression's result being stored directly
            # through an INDIRECT_REF (see the identical treatment in
            # `_rewrite_assign_stmt`'s `is_deref` case), and the temp is
            # needed for the plain-pointer case too so the store is a
            # bare `*name = tmp;` with no embedded cast.
            pv = gen._new_val(ctype, _box_param_c)
            build.assign(gen, f'*{cname}', f'{pv}')


def _new_jbp_temp(gen) -> str:
    gen.temp_counter += 1
    name = f"_jbp{gen.temp_counter}"
    gen.decls.append(f"  jmp_buf *{name};")
    return name






def _convert_container_kind(gen, dst_type: str, src_type: str, value: str):
    """Convert a container of one RUNTIME kind into another, or None.

    `MojoDict *` / `MojoList *` / `MojoSet *` / `MojoBytes *` are four
    distinct runtime structs (DESIGN.html R2), so no cast converts between
    them — only a real call does. Exactly two conversions exist in this
    runtime and both are exact rather than approximate, which is what makes
    them safe to apply implicitly at a call site whose parameter type was
    INFERRED and therefore may simply be wrong:

    | from      | to       | call                  | why it is exact                       |
    |-----------|----------|-----------------------|---------------------------------------|
    | `MojoSet *`  | `MojoList *` | `mojo_set_to_list` | iterating a set yields its elements in insertion order, which is the order `mojo_set_to_list` returns them in |
    | `MojoDict *` | `MojoList *` | `mojo_dict_keys`   | iterating a dict yields its KEYS, and `mojo_dict_keys` is exactly the key list |

    The reverse directions, and anything involving `MojoBytes *`, have no
    builder in this runtime and return None; the caller decides what to do
    with that (today: the pre-existing raw cast — see its comment there for
    the two measured closure sites that make refusing it a regression).

    Returning None rather than a cast is the load-bearing half. A set
    converted to a list is a *value* the callee can consume correctly;
    conversely a list silently presented as a set would corrupt every
    subsequent `mojo_set_*` call on it, which is a strictly worse outcome
    than the disagreement that produced the call.

    Element-type metadata is carried across the conversion so a later
    `for x in <arg>` inside the callee binds its loop variable with the
    right accessor: a dict's keys are always `char *`, and a set's element
    type is the source's own tracked element type when there is one."""
    _KIND = gimple_ctypes._CONTAINER_KIND_TYPES
    if dst_type not in _KIND or src_type not in _KIND or src_type == dst_type:
        return None
    if gimple_ctypes.TypeLattice.is_list(dst_type) and gimple_ctypes.TypeLattice.is_set(src_type):
        res = gen._call_expr('MojoList *', 'mojo_set_to_list', [('MojoSet *', value)])
        # A set whose adds DISAGREE on the element kind has no single C
        # element type; `mojo_set_to_list` records each slot's kind on the
        # list instead, and marking it here is what makes the consumers that
        # can read per slot (the key builder of a keyed sort, a computed
        # subscript) ask the runtime rather than trust one accessor. Setting
        # `_elem_types` as well would hand them the LAST kind added, which is
        # how a mixed set's elements all read as their string pointer
        # (`containers/26_set_add_discard`).
        if gen._word_has_slot_kinds(value):
            gen._word_mark_slot_kinds(res)
            return res
        _e = gen._elem_of(value)
        if _e:
            _elem_put(gen, res, _e)
        return res
    if gimple_ctypes.TypeLattice.is_list(dst_type) and gimple_ctypes.TypeLattice.is_dict(src_type):
        res = gen._call_expr('MojoList *', 'mojo_dict_keys', [('MojoDict *', value)])
        _elem_put(gen, res, 'char *')
        return res
    return None


def _coerce_to_type(gen, src_type: str, dst_type: str, value: str) -> str:
    """
    Generic type coercion routine: converts value from src_type to dst_type.
    Returns the properly cast value (may emit temp assignments as needed).

    Uses existing _safe_coerce_emit logic via temp variable assignment.
    Works for ANY type pair without function-name awareness.
    Scales to 1M functions - ONE routine, not 1M special cases.
    """
    # C-type chokepoint, like `_new_temp`: a caller may hold the element
    # type as a `Type` (stage 4), and a declaration or cast written from the
    # object would be its address.
    src_type = gimple_ctypes._elem_name(src_type)
    dst_type = gimple_ctypes._elem_name(dst_type)
    if src_type == dst_type:
        return value

    # Use _safe_coerce_emit to handle the coercion via a temp
    result = gen._new_temp(dst_type)
    gen._safe_coerce_emit(src_type, dst_type, value, result)
    return result


def _generator_to_list(gen, value: str) -> str:
    """R7 addition to the `_materialize_as_list` chokepoint: drain a
    `MojoGenerator *` into a fresh `MojoList *`, so every consumer that
    wants a list view of "any iterable" (`sum()`/`any()`/`all()`/
    `max()`/`min()`/`sorted()`/...) accepts a generator expression or a
    generator call exactly as it accepts a list.

    Real Python's `sum(x for x in xs)` consumes the generator lazily and
    abandons it once exhausted; this is the same computation, materialized.
    The resume/value/destroy driving is the SAME convention
    `_compr_generator_loop` and `_gen_for_generator_iter` use (see that
    function's docstring), driven off the four-symbol per-generator API
    recorded in `_generator_var_api` when the generator value was built —
    so no new ABI and no per-call-site symbol knowledge is needed.

    Each value is appended with the accessor matching the generator's own
    declared `value_ctype`, so a string-valued generator really appends
    `char *` values rather than boxing the pointer bits as integers.
    """
    _iv = _as_str(value)
    api = gen._generator_var_api.get(_iv)
    if api is None:
        # No known API for this handle: refuse rather than cast a
        # MojoGenerator* to MojoList* and read a list header out of a
        # coroutine object (the unchecked-coercion crash this branch
        # replaces).
        raise RuntimeError(
            f"cannot materialize a generator as a list: no known generator "
            f"API for {_iv!r} (pass the generator through a variable, or "
            f"consume it with a for loop)")
    base = api['base']
    vct = api.get('value_ctype') or 'int64_t'
    res = gen._new_temp('MojoList *')
    gen._rt_into(res, 'mojo_list_new', [])
    bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    more = gen._rt_call('_Bool', f"{base}_resume", [_iv])
    gen._cond_goto(more, bb_body, bb_after)
    gen._emit_label(bb_body)
    val = gen._rt_call(vct, f"{base}_value", [_iv])
    if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(vct):
        # a TAGGED-word generator: each value is appended under the kind it
        # carries (a float box as a double, a bool box as a bool, a string as a
        # string), so the list renders and iterates right.
        gen._void_call('mojo_list_append_word',
                       [('MojoList *', res), ('int64_t', val)])
        mark_runtime_kinded_container(gen, res)
    elif (gimple_ctypes.TypeLattice.is_str(vct) or gimple_ctypes.TypeLattice.is_cstr(vct)):
        # Same rule as the double arm: the slot's kind travels with the value
        # (`_literal_needs_kinds`' argument one level up), so a generic repr
        # or a word sum reads a string slot as a string.
        gen._void_call('mojo_list_append_str_kinded',
                       [('MojoList *', res), ('const char *', val)])
        _elem_put(gen, res, 'char *')
    elif gimple_ctypes.TypeLattice.is_double(vct):
        # Record the slot kind as well as the bits: a plain
        # `mojo_list_append_double` leaves the list with NO kinds row, and
        # `sum()` of the materialized list then has no way to know the slots
        # are doubles — `mojo_sum_double` with no row converts each slot's
        # IEEE bits NUMERICALLY (`sum(0.5 for _ in range(4))` printed
        # 1.84e19, funcs/23). The static `_elem_put` below is not enough:
        # the runtime helper is the reader.
        gen._void_call('mojo_list_append_double_kinded',
                       [('MojoList *', res), ('double', val), ('char', "'i'")])
        _elem_put(gen, res, 'double')
    else:
        boxed = gen._new_val('int64_t', gen._to_int64(vct, val))
        gen._void_call('mojo_list_append_int',
                       [('MojoList *', res), ('int64_t', boxed)])
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    # Ownership: a freshly constructed generator handed to us (a direct
    # call — `sum(f())` / `list(f())` / `any(x for x in f())`) has no other
    # reference, so destroy it after the drain, exactly as
    # _gen_for_generator_iter does for `for x in f():`. Before this, every
    # unnamed temporary drained here leaked its whole coroutine until
    # process exit (the analyzer hang). A named local, a module global or a
    # parameter is marked False/absent in _generator_value_owned and keeps
    # the old leave-alive behaviour: `sum(g)` must leave `g` a valid,
    # exhausted generator — `sum(g); sum(g)` prints the total and then 0,
    # exactly like CPython, and destroying it here made that second pass a
    # real use-after-free.
    if gen._generator_value_owned.get(_iv):
        gen._rt_void(f"{base}_destroy", [_iv])
    return res


def _materialize_as_list(gen, src_type: str, value: str) -> str:
    """DESIGN.html R1: the shared "give me a MojoList* view of this value"
    decision, for an operation that accepts any iterable (Python's
    all()/any(), enumerate(), str.join()/bytes.join()/shlex.join(), ...)
    but whose runtime primitive only operates on a MojoList*.

    A dict materializes its KEYS (real Python semantics — iterating a dict
    yields keys); a set materializes via mojo_set_to_list, which walks the
    SAME insertion order as a plain `for x in s:` loop (mojo_set_order_
    indices) — mojo_set_sorted would silently give a set consumed here a
    DIFFERENT observable order than one consumed by an ordinary loop, for
    no ordering guarantee gained (real Python's set order is unspecified
    either way, so there is no correctness reason to sort). Anything else
    goes through the ordinary R2 chokepoint unchanged.

    This exact "materialize dict-keys/set-sorted/else-coerce" shape was
    independently duplicated 5 times (all()/any(), enumerate(),
    str.join(), bytes.join(), shlex.join()) during the same 2026-09-13 R3
    cast-migration pass that introduced each of them one at a time — that
    consolidation is the R1 follow-up DESIGN.html calls for.

    A `MojoGenerator *` (a generator call, including every compiled
    generator expression — see `fire_compiler.desugar_genexps`) is drained
    into a list by `_generator_to_list` below, so `sum(x for x in xs)` and
    friends work: before that case existed, such a value fell through to
    the generic coercion below and a coroutine object was read as a list
    header (a hard crash).

    DESIGN.html R5 (added same day as a direct follow-on of the R1
    consolidation above): when `src_type` is a genuinely opaque/boxed
    handle (int64_t/void*/other pointer — the real kind isn't statically
    known), guard with the runtime kind registries
    (`mojo_is_registered_dict`/`_set`) instead of blindly assuming list —
    the exact gap CODEGEN_all_any_dict_set_miscompile documented
    (that doc is gone, closed by this change).
    Fixing it here, once, closes it for all 5 call sites at once."""
    src_type = gimple_ctypes._elem_name(src_type)
    # An in-TU iterator-factory wrapper (`z = enumerate(x)` / `take(x, n)` /
    # ... after the lift — a LAZY `_Enumerate_... *` / `_TakeIterator_... *`
    # struct, not a container) is CONSUMED into the list its `__next__`
    # would yield. This is the shared "give me a MojoList view" chokepoint, so
    # the arm belongs here once: `list(z)` and `print(z)` each had their own
    # copy of this probe, and every OTHER consumer walked the struct pointer
    # as whatever the word looked like — `sorted(enumerate([5, 1]),
    # key=lambda p: p[1])` reached the generic runtime-kind dispatch below,
    # matched none of the three registries, and raised CPython's
    # "object is not iterable" (containers/30's last line). The wrapper
    # pointer may also arrive as a boxed word with its real type only in
    # `_actual_types` (a module-global read-back), so resolve that first.
    _wct = None
    if (isinstance(src_type, str)
            and gimple_ctypes.TypeLattice.ends_in_star(src_type)
            and src_type[:-2] in getattr(gen, '_intu_prereg_structs', ())):
        _wct = src_type
    else:
        _wact = gen._get_actual_type(src_type, value)
        if (isinstance(_wact, str)
                and gimple_ctypes.TypeLattice.ends_in_star(_wact)
                and _wact[:-2] in getattr(gen, '_intu_prereg_structs', ())):
            _wct = _wact
            value = gen._cast(_wact, value)
    if _wct is not None and gen._struct_defines_method(_wct[:-2], '__next__'):
        return gen._materialize_in_tu_wrapper(_wct[:-2], value)
    if gimple_ctypes.TypeLattice.is_list(src_type):
        return value
    if gimple_ctypes.TypeLattice.is_dict(src_type):
        _dk = gen._call_expr('MojoList *', 'mojo_dict_keys', [('MojoDict *', value)])
        # The list holds key OBJECTS, so it is typed by the dict's KEY DOMAIN
        # — the one helper `d.keys()` and `sorted(d)` already use — not
        # `char *` unconditionally. The unconditional claim ordered an
        # integer key list as strings: `max({1: 10, 2: 20})` answered 1 (the
        # string compare of two small ints is 0, so the extreme never moved)
        # and a pointer-window key was dereferenced by that compare. A
        # proven str domain keeps `char *`; anything less certain is
        # `int64_t` plus the slot-kinds mark, because `mojo_dict_keys`
        # records the per-slot kinds row the kind-aware readers consult.
        _ke, _kk = _dict_key_list_elem(gen, value)
        _elem_put(gen, _dk, _ke)
        if _kk:
            gen._word_mark_slot_kinds(_dk)
        return _dk
    if gimple_ctypes.TypeLattice.is_set(src_type):
        _sl = gen._call_expr('MojoList *', 'mojo_set_to_list', [('MojoSet *', value)])
        # A set whose adds DISAGREE on the element kind is described per slot
        # by the row `mojo_set_to_list` writes; marking the result tells the
        # consumers that can read per slot to ask the runtime, and the
        # uniform type below must NOT be set for it (it is the LAST kind
        # added, and trusting it read an int 0 as a NULL string).
        if gen._word_has_slot_kinds(value):
            gen._word_mark_slot_kinds(_sl)
            return _sl
        # Carry the set's element type onto the list, exactly as the dict
        # branch just above does for its keys. `set.to_list` only reboxes;
        # without this the list is untyped and every later consumer reads
        # it with the int accessor — `for i, c in enumerate(sorted(
        # set(text)))` bound `c` as int64_t and then passed those raw
        # pointer bits to `stoi[c] = i`, which gimple rejects ("invalid
        # argument to gimple call": mojo_dict_set_int takes char *).
        _se = gen._elem_of(value)
        if _se and not gimple_ctypes.TypeLattice.is_word(_se):
            _elem_put(gen, _sl, _se)
        return _sl
    if gimple_ctypes.TypeLattice.is_generator(src_type):
        return _generator_to_list(gen, value)
    if gimple_ctypes.TypeLattice.is_bytes(src_type):
        # A bytes operand iterates its BYTES as ints 0-255 (CPython), so its
        # materialized view is a fresh MojoList of int slots, one per byte,
        # read with the same element source `for x in b:` uses
        # (emit_loops._gen_for_bytes: a mojo_bytes_len/mojo_bytes_get index
        # loop). Before this arm, a statically-typed bytes value fell into
        # the generic pointer branch below: boxed to int64, all three
        # registry probes missed (a MojoBytes * is registered in none of
        # them), and `mojo_iter_boxed_list` classified the live allocation
        # as a STRING — mojo_boxed_is_str accepts any unregistered heap
        # pointer — and read the struct's own fields as a char string:
        # read the struct's own fields as a char string: `list(b"cd")`
        # answered five ascending pointer-sized words and exited 0 — the gap
        # CODEGEN_list_of_bytes_reads_the_struct_slots documented (that doc
        # is gone, closed by this change). `tuple(x)` reaches this arm too
        # (it builds an ordinary list and marks it a tuple afterwards), so it
        # is fixed by the same branch.
        res = gen._new_temp('MojoList *')
        gen._rt_into(res, 'mojo_list_new', [])
        len_t = gen._rt_call('int64_t', 'mojo_bytes_len', [value])
        idx = gen._new_temp('int64_t')
        gen._cast_into(idx, 'int64_t', '0')
        bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx, len_t, bb_cond, bb_body, '', bb_after, False)
        byte = gen._rt_call('int64_t', 'mojo_bytes_get', [value, idx])
        gen._void_call('mojo_list_append_int',
                       [('MojoList *', res), ('int64_t', byte)])
        # The increment is written INSIDE the body on purpose (same reason
        # as the enumerate lowering in emit_calls): `_new_val` emits the
        # declaration at the current point, so calling it before the loop
        # would compute `idx + 1` once, re-assign that same value every
        # iteration, and the loop would never terminate.
        gen._loop_tail(idx, bb_cond, '', bb_after, False)
        # Bytes elements are always ints — record it so a consumer that
        # asks (enumerate's pair slot, set.update, star-unpack, ...) reads
        # the slots with the int accessor.
        _elem_put(gen, res, 'int64_t')
        return res
    if gimple_ctypes.TypeLattice.is_cstr(src_type):
        # A string iterates as 1-char strings (CPython). Build a MojoList of
        # char* slots, one per character. Record the element type so consumers
        # that ask (enumerate's pair slot, comprehension element, star-unpack,
        # ...) read the slots with the str accessor rather than as raw ints.
        # The bound and the element read are CODEPOINT units, the same shape
        # emit_loops' `_gen_for_cstr` uses: `mojo_strlen` is a byte count and
        # `mojo_char_at_str` a byte accessor, so on any multi-byte character
        # (`é`, or the NUL's C0 80 pair) this loop ran one iteration per byte
        # and split the character into garbage bytes (GIR self-host worklist
        # part 5). `mojo_char_at_str_cp` also returns the immortal-table
        # 1-char string, so the elements keep that invariant too.
        res = gen._new_temp('MojoList *')
        gen._rt_into(res, 'mojo_list_new', [])
        len_t = gen._rt_call('int64_t', 'mojo_str_codepoint_len', [value])
        idx = gen._new_temp('int64_t')
        gen._cast_into(idx, 'int64_t', '0')
        bb_cond = gen._new_bb(); bb_body = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx, len_t, bb_cond, bb_body, '', bb_after, False)
        ch = gen._rt_call('char *', 'mojo_char_at_str_cp', [value, idx])
        gen._void_call('mojo_list_append_str',
                       [('MojoList *', res), ('char *', ch)])
        gen._loop_tail(idx, bb_cond, '', bb_after, False)
        _elem_put(gen, res, 'char *')
        return res
    if gimple_ctypes.TypeLattice.is_int_word_or_voidp(src_type) or gimple_ctypes.TypeLattice.ends_in_star(src_type):
        it64 = gen._to_int64(src_type, value)
        result = gen._new_temp('MojoList *')
        bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
        bb_set = gen._new_bb(); bb_not_set = gen._new_bb()
        bb_list = gen._new_bb(); bb_none = gen._new_bb()
        bb_after = gen._new_bb()
        isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', it64)])
        gen._cond_goto(isd, bb_dict, bb_not_dict)
        gen._emit_label(bb_dict)
        _dp = gen._coerce_to_type('int64_t', 'MojoDict *', it64)
        _dk = gen._call_expr('MojoList *', 'mojo_dict_keys', [('MojoDict *', _dp)])
        gen._copy(result, _dk)
        # Per-slot runtime typing comes from `mojo_dict_keys` itself, which
        # records each key under its OWN kind byte ('i' for an integer key,
        # 'p' for text, 'l' for a tuple, ...) — that row is the truth here,
        # where the compile-time domain of a boxed dict is unknowable. This
        # arm used to stamp a uniform 'p' over it ("dict keys are all
        # char*"), so every runtime consumer that derives its ordering from
        # the row — `mojo_min`/`mojo_max` over `min(d)`/`max(d)`, the sorted
        # fallback — compared integer keys as string pointers: `max` never
        # moved off the first key and a pointer-window key SIGSEGV'd in the
        # compare. The _maybe_kinds_vals marker below tells loop/accessor
        # readers to ask the runtime rather than trust one compile-time
        # element type (the merged temp also carries set/list/box branches).
        gen._word_mark_slot_kinds(result)
        # NO `gen._elem_types[result]` here, and that is load-bearing rather
        # than an omission. This arm merges FOUR different containers into one
        # temp, and the element type is a property of WHICH ONE, so a record
        # made for the dict branch is a lie for the other three: recording
        # `char *` (dict keys are strings) retyped the loop variable of every
        # non-dict consumer, so `a, b = <a boxed int tuple>` read its two
        # slots with `mojo_list_get_str` and `yield a + b` printed the decimal
        # of the first slot's own pointer — the generator suite's
        # `generator_pops_heterogeneous_tagged_stack` and
        # `generator_pops_stack_two_level_tuple_unpack` both went from `7/99/3`
        # to `4382923312/99/4382923328` on that one line. The
        # `src_type == 'MojoDict *'` arm above can record the key domain's
        # element type because there is exactly one arm. An element type that
        # is only knowable per runtime branch needs a per-slot runtime read
        # (`mojo_list_get_boxed`), which is the open half —
        # CODEGEN_materialized_container_has_no_element_type
        # (list of a boxed dict reads key addresses instead of strings).
        gen._goto(bb_after)
        gen._emit_label(bb_not_dict)
        iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', it64)])
        gen._cond_goto(iss, bb_set, bb_not_set)
        gen._emit_label(bb_set)
        _sp = gen._coerce_to_type('int64_t', 'MojoSet *', it64)
        _sl = gen._call_expr('MojoList *', 'mojo_set_to_list', [('MojoSet *', _sp)])
        gen._copy(result, _sl)
        gen._word_mark_slot_kinds(str(result))
        gen._goto(bb_after)
        gen._emit_label(bb_not_set)
        # The unguarded `(MojoList *)value` this replaces walked `value->len`
        # off whatever address it was handed, and an address that is not a
        # list is not something to walk: a plain int, a bool, a float's bit
        # pattern, a struct type-tag, a function pointer, a `mojo_box_t` box
        # (whose first word is a MAGIC, not a `data` pointer — reading it as a
        # MojoList reads the magic as `data` and `bits` as `len`). So ask the
        # registry instead of casting, which is the same fail-closed rule the
        # dict and set arms above already follow.
        isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', it64)])
        gen._cond_goto(isl, bb_list, bb_none)
        gen._emit_label(bb_list)
        _lp = gen._coerce_to_type('int64_t', 'MojoList *', it64)
        gen._copy(result, _lp)
        gen._word_mark_slot_kinds(str(result))
        gen._goto(bb_after)
        gen._emit_label(bb_none)
        # NOT a container at all: a plain int, a bool, a float's bit pattern, a
        # struct type-tag, a function pointer — every shape that reaches an
        # iterable-typed slot in this dynamic model. Neither walking it (the
        # SIGSEGV this arm exists to stop: `list(12345678)`, `all(<a small
        # int>)` and `','.join(<a struct tag>)` all died) nor an empty list
        # (the silent wrong answer that replaced the crash — `list(5)`
        # printed `[]`, so a loop body never ran and nothing said so, exit 0)
        # is an answer. The runtime decides, and it has two: a boxed STRING
        # is iterable in Python and becomes its characters, everything else
        # raises `TypeError` the way this runtime already reports every other
        # bad receiver. Both halves and the reason CPython's type name is
        # absent are in `mojo_iter_boxed_list`'s definition.
        _ne = gen._call_expr('MojoList *', 'mojo_iter_boxed_list',
                             [('int64_t', it64)])
        gen._copy(result, _ne)
        gen._word_mark_slot_kinds(str(result))
        gen._emit_label(bb_after)
        return result
    return gen._coerce_to_type(src_type, 'MojoList *', value)



def _quick_container_elem(gen, node) -> str | None:
    """Syntactic container ELEMENT type of a value expression, or None when
    it can't be statically determined. Identifier elements resolve through
    the current function's local container-element map (var_types is empty
    during Pass 2c); call elements resolve through _return_elem_types so
    the fixpoint propagates callee elem types to their callers."""
    if isinstance(node, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr, gimple_ctypes.SetExpr)):
        return gen._prepass_list_elem(node.elements)
    if isinstance(node, gimple_ctypes.Comprehension):
        # `[(it, it + "!") for it in items]`: a row that is itself a container
        # makes this a list of containers, `MojoList *`, exactly as
        # `_prepass_list_elem` answers for the same rows written as a literal.
        if isinstance(node.element, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
            return 'MojoList *'
        # `[f(x) for _, x in it]` — element type is the mapped expression's
        # container-elem (or scalar-leaf) type.
        return gen._quick_container_elem(node.element)
    if isinstance(node, gimple_ctypes.MemberExpr):
        # `return self.data` — a list FIELD's element type, from the
        # cross-method contract `_field_elem_types` records whenever the
        # field is assigned a container literal (or appended to). Without
        # this arm a method returning one of its own float-list fields
        # inferred no return element type, so every call site typed the
        # result's elements by the unknown-element default — and a
        # comprehension binding them (`[a + gi * v for a, v in zip(gx,
        # self.w.row(i))]`) declared `v` as a MojoList* and emitted
        # `MojoList * * double`, a hard gcc error.
        #
        # Membership-then-index reads on typed locals, never `.get(k, {}).get(m)`
        # on untyped words: compiled, the `.get()` chain missed for a method's
        # own list field (`return self.history`), the call result then carried
        # no element type, and `print(c.reset())` took the generic
        # `_mojo_repr_list` (and kept the whole repr cluster alive) where the
        # Python-driven compile routes the int list to `mojo_repr_list_ints`
        # (classes_09/11/12/25/28 first hunk).
        _pst_raw = getattr(gen, '_prepass_struct', None)
        _pst: str = _as_str(_pst_raw) if _pst_raw else ''
        _sft: dict = _as_dict(gen.struct_field_types)
        _mem: str = _as_str(node.member)
        if _pst != '' and _pst in _sft:
            _sfields: dict = _as_dict(_sft[_pst])
            if _mem in _sfields:
                _ft = _sfields[_mem]
                if (gimple_ctypes.TypeLattice.is_set(_ft) or gimple_ctypes.TypeLattice.is_list(_ft)):
                    _fet: dict = _as_dict(gen._field_elem_types)
                    if _pst in _fet:
                        _fem: dict = _as_dict(_fet[_pst])
                        if _mem in _fem:
                            return _as_str(_fem[_mem])
        return None
    if isinstance(node, gimple_ctypes.SubscriptExpr):
        # `return self.data[a:b]` — a list SLICE is a fresh list of the
        # SAME elements, so it carries the sliced list's element type.
        # A str slice is itself a str, not a container, so it answers
        # None rather than a char* element type.
        if isinstance(getattr(node, 'index', None), gimple_ctypes.SliceExpr):
            _ot = gen._quick_type(node.obj) if hasattr(gen, '_quick_type') else None
            if gimple_ctypes.TypeLattice.is_cstr(_ot):
                return None
            return gen._quick_container_elem(node.obj)
        return None
    if isinstance(node, gimple_ctypes.TernaryExpr):
        a = gen._quick_container_elem(getattr(node, 'if_true', None) or getattr(node, 'body', None))
        b = gen._quick_container_elem(getattr(node, 'if_false', None) or getattr(node, 'orelse', None))
        if a and b:
            return gimple_ctypes.TypeLattice.join_all([a, b])
        return a or b
    if isinstance(node, gimple_ctypes.IdentExpr):
        return gen._prepass_local_elems.get(node.name)
    if isinstance(node, gimple_ctypes.CallExpr):
        key = gen._prepass_callee_key(node)
        if key is not None:
            e = gen._return_elem_types.get(key)
            if e is not None:
                return e
        # Known SCALAR-returning leaf helpers (exported by gimple_ctypes,
        # outside every closure's function set): their contribution to a
        # container literal is their scalar return type itself.
        callee = getattr(node.func, 'name', None) or (
            getattr(node.func, 'attr', None) if isinstance(node.func, gimple_ctypes.MemberExpr) else None)
        if callee in ('_mojo_type', '_c_escape', '_safe_name'):
            return 'char *'
    return None




def _fstring_sub_exprs(gen, node) -> list:
    """Parse an f-string StringLiteral's `{expr}` interpolations into AST
    expression nodes, best-effort.

    F-string interpolation sub-expressions are raw source text kept
    inside the StringLiteral's own `.value` (only parsed lazily, at
    actual codegen time, by _lower_StringLiteral) — they are NOT real
    AST nodes reachable from the top-level parse tree. That made a call
    embedded directly inside an interpolation (e.g. f"{g('a','b')}",
    with no intermediate variable) invisible to _collect_calls and thus
    to Pass 1.3d's cross-call scalar contract below: only the
    `y = g(...)` shape, a genuine AssignStmt.value CallExpr, was ever
    observed. See CODEGEN_untyped_param_string_direct_fstring_call.
    Mirrors _lower_StringLiteral's own fresh-parse-from-text handling of
    these so both paths agree on what a call site looks like."""
    val, is_fstring = gen._decode_str_literal_text(node.value, gimple_ctypes._str_literal_interp_flag(node))
    if not is_fstring:
        return []
    out = []
    for kind, text, _spec, _conv in gen._parse_fstring_parts(val):
        if kind != 'expr':
            continue
        try:
            # Module-level `Parser`/`py_tokenize` (see _lower_StringLiteral's
            # matching fix): a function-scoped `from fire_compiler import
            # ... as _P` is unresolvable in the self-hosted compiler.
            expr_node = Parser(py_tokenize(text))._parse_expr(0)
            expr_node = gimple_ctypes.ast_rewriter.rewrite_node(expr_node)
            out.append(expr_node)
        except Exception:
            pass  # same "can't be lowered" tolerance as _lower_StringLiteral
    return out




def _nested_pair_spec(gen, rav: str) -> list:
    """The `[first, second]` pair spec recorded in `gen._nested_elem_types[rav]`
    (what `enumerate(x)` / `zip(a, b)` results carry), or `[]` when `rav` has no
    entry or its entry is a plain element ctype string.

    The table is declared `dict[str, str]` yet holds a pair LIST for those
    results, so it is read through `_as_dict`'s untyped-value view: the value
    stays a raw word. The previous `object` local bound to `None` beside that
    read was a tagged word in the compiled compiler, and the str-typed read
    was boxed as a STRING on the way in, so `isinstance(nested, list)` was
    False and every list of pairs printed through `_mojo_repr_list`
    (containers/30, funcs/37)."""
    _tbl: dict = _as_dict(gen._nested_elem_types)
    if rav in _tbl:
        _v = _tbl[rav]
        if isinstance(_v, list):
            return _as_list(_v)
    return []


def _nested_elem_text(gen, rav: str) -> str:
    """`gen._nested_elem_types[rav]` when it is a plain ctype string, else ''
    (an absent entry, or a pair spec -- see `_nested_pair_spec`)."""
    _tbl: dict = _as_dict(gen._nested_elem_types)
    if rav in _tbl:
        _v = _tbl[rav]
        if isinstance(_v, str):
            return _as_str(_v)
    return ''


def _list_repr_fn(gen, rav: str) -> str:
    _lrf_res: str = _list_repr_fn_pick(gen, rav)
    return _lrf_res


def _list_repr_fn_pick(gen, rav: str) -> str:
    """Choose the list-repr runtime helper for a `MojoList *` value.

    MojoList stores every element as a raw int64_t slot with no
    per-element type tag, and the generic codegen-emitted `_mojo_repr_list`
    reads each slot back via mojo_list_get_int. A list of doubles then
    mis-reprs (or, when a bit pattern happens to look like a plausible heap
    address, crashes inside `_mojo_generic_elem_repr` /
    `mojo_read_type_tag_safe`). When this codegen already knows the element
    type is double (self._elem_types, e.g. from a `[3.5, 2.5]` literal),
    route to the double-aware runtime helper instead. Unknown/mixed element
    types keep the generic repr — never regress the int/str/nested cases.

    Same reasoning applies to a genuinely homogeneous int64_t element
    list (e.g. `[a for a in range(n)]`, `[i for i, _ in pair_gen(n)]`):
    the generic `_mojo_repr_list` -> `_mojo_generic_elem_repr` pair
    treats any slot holding the raw value 0 as the `None` sentinel
    (load-bearing for genuinely dynamic/heterogeneous lists, where a
    boxed 0 really can mean a null), which silently misprints a real
    int element of 0 as `None` for a list statically known to hold
    only plain ints — found via a real repro (`[a for a, _ in
    pair_gen(4)]` where pair_gen yields (0, 0), (1, 10), ...: printed
    `[None, 1, 2, 3]` instead of `[0, 1, 2, 3]`). Route to
    mojo_repr_list_ints (mirrors mojo_repr_list_doubles's structure,
    no None-sentinel check) whenever the element type is known to be
    int64_t.

    PRECEDENCE: a value whose slot kinds this compile RECORDED
    (`gen._word_has_slot_kinds`) answers `mojo_repr_list_kinds` before every
    static branch below. Those branches read `_elem_types` /
    `_nested_elem_types`, which are GUESSES taken when a literal was built;
    a mutated list outgrows the guess — `nums = [1, 2]; nums += [3];
    nums.append([]); print(nums)` still has `_elem_types['nums'] ==
    'MojoList *'` and `_nested_elem_types['nums'] == 'int64_t'` from the
    literal, so the nested-intlists branch claimed it and the appended []
    printed its address. `mojo_repr_list_kinds` reads the recorded per-slot
    kinds (the value's own row when the static table has no pattern) and
    falls back to the int accessor for a slot the kinds string does not
    cover, so it is exact for every list whose kinds are known. The static
    branches stay for values that carry no kinds at all.
    """
    # The recorded per-slot kinds describe the list as it is NOW; a literal's
    # nested-element guess describes only its first, unmutated shape. This is
    # first, before any `_elem_types`/`_nested_elem_types` read.
    #
    # ...BUT only when this compile also knows the element TYPE. A
    # `d.items()` / `zip` / `enumerate` result carries the slot-kinds MARK --
    # the pair's value kind rides on each PAIR's own row, for the for-loop's
    # tuple unpack -- while the list ITSELF has no element type and no runtime
    # row: `mojo_dict_items` / `mojo_zip` append their pairs with
    # `mojo_list_append_int`, which records none. Routing that mark to
    # `mojo_repr_list_kinds` read every pair slot through the int fallback and
    # printed the pair ADDRESSES (`list(zip(names, ages))` ->
    # `[4376671104, ...]`, containers/19, /31, funcs/37, min/ptr_print). With
    # no element type the value falls through to the generic `_mojo_repr_list`,
    # which delegates to the kinds walker when a row EXISTS and otherwise
    # renders each pair through its pair branch. A mutated literal
    # (`nums.append([])`, element type 'MojoList *') keeps the mark winning --
    # that is the case this precedence rule was added for (fe4c23239), and
    # `_elem_stored` answers None (not the `_elem_of` 'int64_t' default) for an
    # untyped source, so the two cases separate on the element type alone.
    # Truthiness, not `is not None`: self-hosted, the None answer is the erased word 0.
    if gen._word_has_slot_kinds(rav) and gimple_ctypes._elem_stored(gen, rav):
        return 'mojo_repr_list_kinds'
    # A list drained from a tagged-word generator carries its own per-slot kinds.
    if (gen._word_is_runtime_kinded(rav)
            or gen._struct_slot_kinds.get(rav) is _RUNTIME_KINDED_ROW):
        return 'mojo_repr_list_kinds'
    # A list of 2-element PAIR lists (what `enumerate(x)` and `zip(a, b)`
    # build): the generic repr reads each inner slot through the
    # None-sentinel heuristic, so the index 0 of the first pair printed as
    # `None` instead of `0`. Route to the pair-aware helpers, choosing the
    # one for the SECOND slot's statically known type (a double and an int
    # are indistinguishable in the raw slot).
    #
    # Presence test then indexed read, never `.get(rav)`: an untyped `.get()`
    # miss in the compiled compiler is the truthy None box, which this
    # decision would go on to treat as a recorded value.
    # `nested: object`: `_nested_elem_types` is declared `dict[str, str]` yet holds a
    # `[first, second]` pair list for enumerate/zip results, so a local inferred from
    # the read was a `str` and `isinstance(nested, list)` was statically False in the
    # compiled compiler (the pairs printed through `_mojo_repr_list`).
    nested: list = _nested_pair_spec(gen, rav)
    if len(nested) == 2 and gimple_ctypes.TypeLattice.is_word(_as_str(nested[0])):
        if gimple_ctypes.TypeLattice.is_double(_as_str(nested[1])):
            return 'mojo_repr_list_pairs_d'
        if (gimple_ctypes.TypeLattice.is_str(_as_str(nested[1])) or gimple_ctypes.TypeLattice.is_cstr(_as_str(nested[1]))):
            return 'mojo_repr_list_pairs_s'
        # A bytes second slot (`list(enumerate([b'a', b'b']))`): the generic
        # pair helper has no bytes arm, so its int fallback read the
        # `MojoBytes *` word and printed the pointer's decimal ADDRESS.
        # `mojo_repr_list_pairs_b` reads slot 1 through the bytes renderer.
        # The zip value form needs no arm of its own: the elab zip path
        # records a per-pair kinds row, which the pair helpers' kinds branch
        # already answers (measured 2026-12-16: `list(zip([b'a'], [b'b']))`
        # was exact before and after this branch).
        if gimple_ctypes.TypeLattice.is_bytes(_as_str(nested[1])):
            return 'mojo_repr_list_pairs_b'
        return 'mojo_repr_list_pairs'
    # A list of int-holding LISTS (a nested list literal): the inner 0 of
    # `[[0, 7], [1, 8]]` printed as `None` through the generic repr's
    # sentinel heuristic. The nested entry here is the inner list's ELEMENT
    # type (a bare 'int64_t'), not a per-slot pair spec, so it is a
    # different shape from the enumerate/zip pairs handled above.
    if gimple_ctypes.TypeLattice.is_list(gimple_ctypes._elem_stored(gen, rav)) and gimple_ctypes.TypeLattice.is_word(_nested_elem_text(gen, rav)):
        return 'mojo_repr_list_intlists'
    # A list of inner lists/tuples whose slots are NOT all one kind —
    # `[(1.5, 2)]`, `[('a', 0, 1) for i in range(2)]` — goes before the
    # branches below for the same reason `mojo_repr_list_kinds` does: the one
    # container-wide ctype says nothing about what is inside, and the uniform
    # helpers read every inner slot through a single accessor. So an int 0 in a
    # non-first slot printed as `None` and a double printed its raw IEEE-754
    # bits (or faulted in mojo_read_type_tag_safe when those bits looked like a
    # heap address). `_tuple_slot_types` records the pattern per inner slot, so
    # hand it to the one helper that reads each inner slot by its own kind.
    if gimple_ctypes.TypeLattice.is_list(gimple_ctypes._elem_stored(gen, rav)) and _tuple_slot_kind_bytes(gen, rav):
        return 'mojo_repr_list_slotkinds'
    # A `struct.unpack` result whose format MIXES kinds goes FIRST, before the
    # uniform branches below: its one container ctype is the degraded
    # 'int64_t' _struct_elem_ctype returns for any non-uniform format, so the
    # int helper would claim it and print a float slot's raw IEEE-754 bits
    # and a bytes slot's pointer as a decimal address. The per-slot kinds are
    # statically known from the format, so hand them to the kinds-aware helper
    # instead. UNIFORM formats are not routed here — `_struct_slot_kind_bytes`
    # answers None for them, and their uniform helper is already exact.
    if _struct_slot_kind_bytes(gen, rav) is not None:
        return 'mojo_repr_list_kinds'
    et = gimple_ctypes._elem_stored(gen, rav)
    if gimple_ctypes.TypeLattice.is_double(et):
        return 'mojo_repr_list_doubles'
    if gimple_ctypes.TypeLattice.is_word(et):
        return 'mojo_repr_list_ints'
    if gimple_ctypes.TypeLattice.is_bool(et):
        # `[True, False]` -- the generic path both formats a bool slot as
        # "1"/"0" (mojo_repr_int, not mojo_repr_bool) AND treats its False
        # (0) slot as the None sentinel, printing `[1, None]`. Mirrors the
        # int64_t/double routing just above.
        return 'mojo_repr_list_bools'
    if gimple_ctypes.TypeLattice.is_bytes(et):
        return 'mojo_repr_list_bytes'
    return '_mojo_repr_list'


# The one-byte-per-slot spelling of a VALUE's per-slot kinds, interned as a
# string-pool constant, or None when the value has no known kinds or its kinds
# are all the same (see _list_repr_fn's last branch). The bytes are from the
# fixed `mojo_list_set_kinds` alphabet, so the pooled string needs no C
# escaping. 'str' -> 'p' is the `char *` slot, which only a heterogeneous list
# LITERAL records (a `struct.unpack` format has no such code) and which
# reaches here either from the literal itself or across a `return`
# (`gen._return_value_slot_kinds`).
_STRUCT_KIND_BYTE = {'int': 'i', 'double': 'd', 'bytes': 's', 'str': 'p', 'none': 'n'}

# A dict's VALUE ctype -> `gen._struct_slot_kinds`' long-form spelling, so a
# value whose slot ctype the codegen knows statically can be described in that
# table rather than only in the `_tuple_slot_types` ctype table (which means
# "a list of inner lists" and routes to the nested-list repr). Used for
# `for v in d.items():` with ONE target — the loop variable holds the pair, so
# its two slot ctypes are (the key, the dict's value type) and the kinds-aware
# `mojo_repr_list_kinds` is what renders it; without this the pair printed as
 # its own heap address (bugs/CODEGEN_dict_items_pair_valued_loop_var_prints_
# as_pointer.md). A container ctype has no letter in that alphabet yet and
# folds to 'int' here, exactly as `_list_literal_slot_kinds` documents for a
# nested slot: a raw word IS the right read for a boxed pointer.
_STRUCT_KIND_LONG = {'char *': 'str', 'MojoStr *': 'str',
                     'double': 'double', 'float': 'double', '__fp16': 'double',
                     'MojoBytes *': 'bytes', 'bytes': 'bytes',
                     'int': 'int', 'int64_t': 'int', '_Bool': 'int', '': 'int'}


def _gmi_slot_kind_long(ctype):
    """`gen._struct_slot_kinds`' long-form spelling of one slot's C type — see
    `_STRUCT_KIND_LONG`. One definition, because the alphabet is the runtime's
    (`mojo_list_set_kinds`) and a second spelling of it is how the two walkers
    would come to disagree about the same value."""
    return _STRUCT_KIND_LONG.get(_as_str(ctype), 'int')

# The same alphabet for a list of inner lists/tuples that share one per-slot
# pattern — `[(1.5, 2)]`, `[('a', 0, 1) for i in range(2)]`. Keyed on the CTYPE
# `_tuple_slot_types` records, so it accepts every spelling that map does
# ('int64_t'/'int'/'char' all mean the int accessor) rather than only the three
# a `struct` format string can produce.
_TUPLE_SLOT_KIND_BYTE = {'int': 'i', 'int64_t': 'i', 'char': 'i', '_Bool': 'i',
                         'double': 'd', 'char *': 'p', 'MojoStr *': 'p',
                         'MojoBytes *': 's', 'MojoList *': 'l',
                         'MojoDict *': 'l', 'MojoSet *': 'l'}


# The `_struct_slot_kinds` row of a list whose slot kinds are only known at RUN
# time (a list drained from a tagged-word generator): the list carries its own
# per-slot kinds string (`mojo_list_append_word`), so the repr reads THAT
# (`mojo_repr_list_kinds` handed the value's own row) instead of a static kinds
# string. Two distinct entries, so every `len(set(kinds)) > 1` "this list is
# mixed" test classifies it as mixed. Recognised by IDENTITY, not by a `list`
# subclass: a subclass instance read through a `dict[str, list]` value is its
# struct, not a list, and the self-hosted compiler crashed unpacking one.
_RUNTIME_KINDED_ROW: list = ['int', 'str']


def mark_runtime_kinded_container(gen, t: str) -> None:
    """Record that the container word `t` carries its own per-slot kinds row
    (filled at run time by `mojo_list_append_word`). The ONE writer of the
    runtime-kinded tag: it sets the `_struct_slot_kinds` row AND both WordFacts
    marks (`FLAG_SLOT_KINDS`, `FLAG_RUNTIME_KINDED`) on the same value.

    `_list_repr_fn` reads the `FLAG_RUNTIME_KINDED` mark as well as the row.
    Every list/tuple/set/dict element append that stores a runtime-kinded
    word goes through here so the two forms cannot drift apart."""
    gen._struct_slot_kinds[t] = _RUNTIME_KINDED_ROW
    gen._word_mark_slot_kinds(t)
    gen._word_mark_runtime_kinded(t)


def _struct_slot_kind_bytes(gen, rav: str) -> str | None:
    # A runtime-kinded row has no static table: the value's own row carries
    # the kinds (see the args builder). The flag is asked first because the
    # compiled row is the sentinel 0, which `not kinds` below would also take,
    # but only by accident of the falsy value.
    if gen._word_is_runtime_kinded(rav):
        return None
    kinds = gen._struct_slot_kinds.get(rav)
    if not kinds or len(set(kinds)) == 1:
        return None
    if kinds is _RUNTIME_KINDED_ROW:
        return None          # no static table: the value's own row (see the args builder)
    return ''.join(_STRUCT_KIND_BYTE[k] for k in kinds)


def _tuple_slot_kind_bytes(gen, rav: str) -> str | None:
    """The per-slot kind string for a list of inner lists/tuples that all share
    one pattern, or None when it has no recorded per-slot types or the pattern
    is uniform (uniform is the `mojo_repr_list_intlists` / `mojo_repr_list_doubles`
    / `mojo_repr_list_kinds` cases, which take one accessor for the whole list
    and must not be shadowed by this one).

    An unrecognised slot ctype returns None rather than guessing an 'i': the
    generic walker it falls back to can still be wrong, but it fails by
    printing a pointer decimal, whereas claiming 'i' would hand a struct pointer
    to an int accessor and call it exact.
    """
    slots = gen._elem_tuple_slots.get(rav)
    if not slots:
        return None
    out = []
    for ct in slots:
        b = _TUPLE_SLOT_KIND_BYTE.get(_as_str(ct))
        if b is None:
            return None
        out.append(b)
    kinds = ''.join(out)
    if len(set(kinds)) == 1:
        return None
    return kinds


def _list_repr_call(gen, key: str, lst: str | None = None) -> tuple[str, list]:
    """The `_list_repr_fn` call for a `MojoList *` value: (function, arguments).

    All the uniform helpers take the list alone. `mojo_repr_list_kinds`
    additionally needs the slot-kind string, and the kinds live under the
    ORIGINAL value's name while the call may have to pass a coerced copy of
    it (a boxed `int64_t` handle, or a `void *`), which is what `key` and
    `lst` are for. Pairing the choice with its argument list in one function
    is what keeps them from disagreeing — a helper picked in one place and an
    argument list built in another is exactly how a one-parameter function
    ends up being called with two arguments.
    """
    fn = gen._list_repr_fn(key)
    val = lst if lst is not None else key
    args = [('MojoList *', val)]
    if fn == 'mojo_repr_list_kinds':
        kinds = _struct_slot_kind_bytes(gen, key)
        if kinds is not None:
            args.append(('const char *', gen._intern_string(kinds)))
        else:
            # No static table: the kinds are the value's own row, which is
            # what `mojo_repr_list_kinds` reads when handed NULL.
            args.append(('const char *', gen._rt_call('const char *', 'mojo_list_get_kinds', [f"{val}"])))
    elif fn == 'mojo_repr_list_slotkinds':
        args.append(('const char *', gen._intern_string(_tuple_slot_kind_bytes(gen, key))))
    return fn, args


def _tuple_struct_field_items(gen, ctype) -> list | None:
    """The ordered `(field_name, field_ctype)` slots of a synthesized
    by-value `MojoTuple_*` struct, or None when `ctype` is not one.

    A tuple struct returned BY VALUE from a struct method (zip's spliced
    `__next__`, measured 2026-12-16) is not a pointer: its value lives in a
    struct temp whose fields are the tuple slots `_0`..`_N-1` registered in
    `struct_field_types`. Require the complete contiguous `_<i>` shape so a
    struct that merely starts with the prefix is never mistaken for a tuple."""
    if not isinstance(ctype, str) or not ctype.startswith('MojoTuple_'):
        return None
    if gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return None
    _ftypes = (gen.struct_field_types or {}).get(ctype)
    if not _ftypes:
        return None
    _names = list(_ftypes.keys())
    if any(not isinstance(_n, str) or not _n.startswith('_')
           or not _n[1:].isdigit() for _n in _names):
        return None
    _items = sorted(_ftypes.items(), key=lambda kv: int(kv[0][1:]))
    if [int(_n[1:]) for _n, _ in _items] != list(range(len(_items))):
        return None
    return _items


def _tuple_struct_to_pair(gen, tup: str, ret_type: str) -> str:
    """Materialize the by-value synthesized tuple struct value `tup` (of
    type `ret_type`) into the runtime marked pair-list representation
    (`mojo_zip`'s own idiom: fresh list, each field appended under its own
    kind, the tuple mark) and return the list temp's C name.

    This is the ONE conversion from a by-value tuple struct to the
    list-backed pair every generic repr/subscript/iteration path already
    understands, shared by the `print(zip(...))` materializer, the
    struct-iter loop and `next(<wrapper>)`."""
    _pair = gen._new_temp('MojoList *')
    gen._rt_into(_pair, 'mojo_list_new', [])
    for _f, _ft in (_tuple_struct_field_items(gen, ret_type) or []):
        # Append each field under ITS OWN kind: the raw `(int64_t)` word
        # append truncated a double field to its integer part
        # (`list(zip([0.5, 1.5]))` printed 0/1) and left a str/bytes field
        # indistinguishable from an int address. The kinded appenders store
        # the double's bits / the pointer under a per-slot kinds row -- the
        # same representation `mojo_zip1_kinds` builds for the variable form
        # -- so the repr reads each slot by its true kind at any arity. Int
        # and container-pointer fields keep the raw word append (the pointer
        # survives it unchanged).
        _kb = gimple_ctypes.TypeLattice.slot_kind_byte(_ft)
        if gimple_ctypes.TypeLattice.is_bool(_ft):
            # A `_Bool` tuple field is the shared 0/1 word; the kinded bool
            # append records 'b' so the pair renders True/False instead of
            # 1/0 (the literal-elab half of
            # CODEGEN_zip_bool_none_element_kind, matching what
            # mojo_zip1_kinds/mojo_zip2_kinds do for static bools).
            gen._void_call('mojo_list_append_kinded_bool', [
                ('MojoList *', _pair),
                ('int64_t', f'(int64_t){tup}.{_f}')])
        elif _kb == 'd':
            gen._void_call('mojo_list_append_double_kinded', [
                ('MojoList *', _pair),
                ('double', f'(double){tup}.{_f}'), ('char', "'i'")])
        elif _kb == 'p':
            gen._void_call('mojo_list_append_str_kinded', [
                ('MojoList *', _pair),
                ('const char *', f'{tup}.{_f}')])
        elif _kb == 's':
            gen._void_call('mojo_list_append_kinded_bytes', [
                ('MojoList *', _pair),
                ('int64_t', f'(int64_t)(intptr_t){tup}.{_f}')])
        else:
            gen._void_call('mojo_list_append_int', [
                ('MojoList *', _pair),
                ('int64_t', f'(int64_t){tup}.{_f}')])
    gen._void_call('mojo_mark_as_tuple', [('MojoList *', _pair)])
    return _pair


def _materialize_in_tu_wrapper(gen, csn: str, w: str) -> str:
    """Consume an in-TU iterator-factory wrapper local (`_Enumerate_... *`
    / `_TakeIterator_... *` / ... — the lifted `enumerate`/`take`/`drop`/
    ... bindings, whose mangled name is in `gen._intu_prereg_structs`)
    into a plain `MojoList *` of the element words its `__next__` would
    yield, and return the list's temp name.

    The in-TU `__next__` raises by `mojo_exc_type_set(StopIteration);
    mojo_raise()` (a longjmp) on exhaustion (measured ladder C: the
    `_ListIterOwned___next__` tail), so the consumer must hold a setjmp
    frame across the call — the exact frame idiom the raise-exhaustion
    for-loop in emit_loops._gen_for_struct_iter emits (measured byte-for-
    byte in the take ladder C): push once, `setjmp`, the longjmp returns
    to the `!= 0` arm, `mojo_exc_pop()` + tag check, `mojo_raise()` for
    anything that is not StopIteration, and the body loops back to itself
    so the single frame stays live across every iteration.

    The element word is appended raw (`mojo_list_append_int`) exactly as
    that same ladder C's for-loop consumption does, except a scalar `_Bool`
    `__next__` result, which takes the kinded bool append and records the
    materialized list's element type as `_Bool` so it renders True/False
    instead of 0/1. An `_Enumerate`
    wrapper's element is a boxed tuple-PAIR list pointer word, so its
    list gets the same repr tracking `_lower_builtin_enumerate_value`
    sets on the pair list it builds (`_elem_types` = 'MojoList *' +
    `_nested_elem_types` = ['int64_t', elem]) — that is what routes the
    print to the pair-aware `mojo_repr_list_pairs` (measured baseline C:
    `mojo_repr_list_pairs (z)` for the old materialized pair list). A
    wrapper whose `__next__` answers a BY-VALUE `MojoTuple_...` struct
    (the part-4 struct-tuple zip — measured 2026-10-22, gimplerunner
    `print(zip([0, 1], [2, 3]))`: the spliced zip body's `var res:
    Self.Element` is a real pass-by-value struct) gets each element
    materialized as a runtime marked pair list instead (the same
    representation `mojo_zip` builds), because a by-value struct cannot
    be the argument of the word append. The
    materialization CONSUMES the iterator — that is the print contract
    (and `len()` deliberately does NOT route through here; it reads the
    non-consuming `bounds()` upper instead, see _lower_builtin_len).
    """
    out = gen._new_temp('MojoList *')
    gen._rt_into(out, 'mojo_list_new', [])
    bb_push = gen._new_bb(); bb_body = gen._new_bb()
    bb_exc = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_push)
    gen._emit_label(bb_push)
    fsave = gen._new_val('int64_t', '_mojo_exc_top')
    fpush = gen._binop('int64_t', f'{fsave}', '+', '(int64_t)1')
    build.assign(gen, f'_mojo_exc_top', f'{fpush}')
    ftop = gen._new_val('int64_t', '_mojo_exc_top')
    gen._void_call('mojo_cleanup_checkpoint_save', [])
    fret = gen._rt_call('int64_t', 'setjmp', [f"_mojo_exc_stack[{ftop}]"])
    fnz = gen._cmp(fret, '!=', '0')
    gen._cond_goto(fnz, bb_exc, bb_body)
    gen._emit_label(bb_body)
    nxsym = gen._struct_method_csym(csn, '__next__', '')
    _ret = gen.func_return_types.get(nxsym, 'int64_t')
    _pair_by_value = False
    if _tuple_struct_field_items(gen, _ret) is not None:
        # A BY-VALUE tuple element (measured 2026-10-22, gimplerunner
        # `print(zip([0, 1], [2, 3]))`): the part-4 struct-tuple `__next__`
        # — the spliced zip body's `var res: Self.Element` — answers the real
        # pass-by-value `MojoTuple_...` struct, not a word. The word append
        # above cannot take it (gcc: `incompatible types ... from
        # 'MojoTuple_...'`). Each element is materialized as a RUNTIME pair
        # list in `mojo_zip`'s own idiom (`_tuple_struct_to_pair`) — fresh
        # list, each field appended under its kind, the tuple mark — so the
        # generic repr's pair walker recognizes it (the same marked-pair
        # representation the old `mojo_zip` lowering printed through).
        tup = gen._rt_call(_ret, f"{nxsym}", [w])
        _pair_by_value = True
        _pair = _tuple_struct_to_pair(gen, tup, _ret)
        gen._void_call('mojo_list_append_int', [
            ('MojoList *', out), ('int64_t', f'(int64_t)(intptr_t){_pair}')])
    elif isinstance(_ret, str) and _ret.startswith('MojoTuple_'):
        e64 = gen._rt_call('int64_t', f"{nxsym}", [w])
        gen._void_call('mojo_list_append_int', [
            ('MojoList *', out), ('int64_t', e64)])
    else:
        # Both scalar forms read the same raw word; a `_Bool` `__next__`
        # result must be appended under the bool kind or the materialized
        # list loses the bool spelling and prints `[0, 1]` (see the list's
        # own element type recorded below).
        e64 = gen._rt_call('int64_t', f"{nxsym}", [w])
        if isinstance(_ret, str) and gimple_ctypes.TypeLattice.is_bool(_ret):
            gen._void_call('mojo_list_append_kinded_bool', [
                ('MojoList *', out), ('int64_t', e64)])
        else:
            gen._void_call('mojo_list_append_int', [('MojoList *', out), ('int64_t', e64)])
    gen._goto(bb_body)
    bb_reraise = gen._new_bb()
    gen._emit_label(bb_exc)
    gen._void_call('mojo_exc_pop', [])
    tag = gen._rt_call('int64_t', 'mojo_exc_type_get', [])
    # The StopIteration id goes through `_new_val` so it lands in an
    # `int64_t` temp with the explicit cast: a cast literal directly in
    # the comparison is not a valid raw-GIMPLE operand (measured
    # 2026-10-21 part 4 integration), and the single-branch if-goto form
    # is rejected outright ("expected else statement").
    iss = gen._cmp(tag, '==', gen._new_val("int64_t", str(gen._exc_type_id("StopIteration"))))
    gen._cond_goto(iss, bb_after, bb_reraise)
    gen._emit_label(bb_reraise)
    gen._void_call('mojo_raise', [])
    gen._emit_label(bb_after)
    if csn.startswith('_Enumerate'):
        _elem_put(gen, out, 'MojoList *')
        gen._nested_elem_types[out] = ['int64_t', 'int64_t']
    elif _pair_by_value:
        # The by-value-tuple element is a runtime pair list (above): the
        # same pair tracking the `_Enumerate` branch sets, with the pair's
        # own per-slot element types from the tuple struct's field map.
        _elem_put(gen, out, 'MojoList *')
        # Record the ACTUAL field types at ANY arity: defaulting non-2
        # arities to a 2-slot spec routed a 1-input zip to the pair repr
        # (which reads slots 0 and 1 unconditionally, printing `(0, 0)`
        # for `(0,)`) and truncated a 3-input zip's print. `_list_repr_fn`'s
        # pair branch is len==2-gated, so a 1- or 3+-slot spec falls
        # through to the generic walker, which reads each marked pair by
        # its own length (and, now, its per-slot kinds row).
        gen._nested_elem_types[out] = list(
            (gen.struct_field_types.get(_ret) or {}).values())
    elif isinstance(_ret, str) and gimple_ctypes.TypeLattice.is_bool(_ret):
        _elem_put(gen, out, '_Bool')
    else:
        _elem_put(gen, out, 'int64_t')
    return out


def _struct_union_str(gen, word: str) -> str:
    """`char *` for `str()`/`print()` of a STRUCT-UNION word: the ONE spelling
    of "render this word as str()", shared by `_stringify_value` and
    `_gen_print` so the two cannot disagree.

    The value is `valueinfo.FLAG_STRUCT_UNION`: a RAW struct pointer of one of
    several unrelated struct types on the arms that return one, and the SHARED
    NONE BOX on the arm that returns `None` (`funcs_shared.returns_struct_union`
    plus `emit_stmts`' boxed `None` arm). Which arm a given word is, is a
    runtime fact, so the two renderers are chosen at run time:

    - a BOX by its kind (`mojo_repr_boxed`, str() semantics: an unquoted str,
      `None`, a float's spelling) -- the same helper every other boxed word is
      printed through;
    - anything else through this compile's own type-tag dispatch
      (`_mojo_dispatch_str`, the str() twin of `_mojo_dispatch_repr_owned`:
      NULL is "None", and a struct arm answers through THAT struct's `__str__`
      when it defines one, else its reflected field dump). That call is also what keeps the
      repr cluster in the module (module_gen's `_repr_cluster_reachable`): a
      word no other site renders statically would otherwise withdraw the
      helpers this very call needs.

    Both arms allocate: `mojo_repr_boxed` and `_mojo_dispatch_repr_owned` are
    in `_OWNED_REPR_FNS`, so the select's result is marked fresh for the
    consumer that frees it. `_gen_print`'s Optional-niche arm emits the same
    three-block select by hand; this is the shared form of it.

    Without the box arm the None value went through the raw pointer cast and
    printed `<object at 0x...>`: measured on `r = node(kind)` where `node`
    returns `Pos(1)` / `Tok('t')` / `None`, whose `str(r)` printed the struct
    pointer's decimal on the struct arms and nothing usable on the None one
    (`test_struct_union_with_a_none_arm_bound_locally_matches_cpython`).
    """
    _boxed = gen._call_expr('int', 'mojo_is_boxed', [('int64_t', word)])
    _vp = gen._cast('void *', word)
    _sv = gen._select_val(
        'char *', 'int', _boxed,
        lambda: gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', word)]),
        lambda: gen._call_expr('char *', '_mojo_dispatch_str',
                               [('void *', _vp)]))
    gen._note_fresh_result(_sv)
    return _sv


def _stringify_value(gen, et: str, ev: str, enode=None) -> str:
    """Convert an already-lowered (type, value) pair into a `char *` per
    Python `str()` semantics. Shared by f-string interpolation, `%`
    string-formatting's `%s` conversion and the `str()` builtin — all three
    need "stringify this typed value" and previously only f-strings had it
    inline.

    `enode` is the operand's AST node when the caller has it, and is the only
    way to tell a bool from the int 0/1 it shares a slot with: a bool's
    lowered C type is a plain `int` here, so `'%s' % (b,)`, `f'{b}'` and
    `str(b)` all printed `1` for a `b = True` at module scope while the same
    value inside a `def` (where the name's inferred type IS `_Bool`) printed
    `True`. See `is_python_bool_expr`."""
    # `str(None)` / `f'{None}'` / `'%s' % None` is "None", not the decimal of
    # the integer word the literal lowers to.
    if enode is not None and gen._is_none_literal(enode):
        return gen._new_val('char *', gen._intern_string('None'))
    # A FUNCTION-VALUE word (a `def`, a lambda, or a builtin name used as a
    # value: `str(int)`, `'%s' % (int,)`, `f'{int}'`): the same spelling
    # `print` gives it, `<function NAME at 0x...>` or `<class 'NAME'>` for a
    # builtin type handle. Without this arm the word fell through to the
    # char* / int arms and printed the function's own code bytes as text.
    _ev_name = gen._func_value_names.get(_as_str(ev))
    if _ev_name is not None:
        return gen._call_expr('char *', 'mojo_func_value_repr',
                              [('void *', ev),
                               ('char *', gen._new_val('char *', gen._intern_string(_ev_name)))])
    # A PEP 750 Template / Interpolation is not a word this dispatch knows:
    # casting the pointer to int64_t printed its address. Its `str()` is the
    # runtime `Template(...)` / `Interpolation(...)` repr, the same spelling
    # `myinterpreter.MojoTemplate.__str__` gives, so `print(t)`, `str(t)` and
    # an f-string `f'{t}'` all agree with `fire.py run`.
    if gimple_ctypes.TypeLattice.is_tstr_template(et):
        return gen._call_expr('char *', 'mojo_template_repr',
                              [('MojoTStrTemplate *', ev)])
    if gimple_ctypes.TypeLattice.is_tstr_interpolation(et):
        return gen._call_expr('char *', 'mojo_interpolation_repr',
                              [('MojoTStrInterpolation *', ev)])
    if gimple_ctypes.TypeLattice.is_cstr(et):
        return ev
    # A value this codegen KNOWS is a Python bool, decided BEFORE the
    # mixed-value/container arms below: `def configure(*, verbose=False)`
    # makes `verbose` a box-holding word (`param_default_none_names`), so its
    # print was routed to the runtime container dispatch and answered the
    # integer 0 (params/30). A BOX is rendered by its kind, not by casting the
    # box's address to int — that answered True for a boxed False — and a
    # plain word by the bool spelling.
    if enode is not None and (gimple_ctypes.TypeLattice.is_int_word(et)
                              or gimple_ctypes.TypeLattice.is_bool(et)) \
            and gimple_exprtypes.is_python_bool_expr(gen, enode):
        if gen._word_may_be_box(_as_str(ev)):
            return gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', ev)])
        return gen._call_expr('char *', 'mojo_bool_to_str',
                              [('int', gen._cast('int', ev))])
    # A REFS-ONLY word (stage 5c rule 1): its bare 0 IS None, so `str()` /
    # `f'{x}'` / `'%s' % x` must spell it None like `print` does.
    if gimple_ctypes.TypeLattice.is_int_word(et) and gen._word_is_refs_none(ev):
        return gen._call_expr('char *', 'mojo_word_str_or_none', [('int64_t', ev)])
    # A container/scalar name (`mixed_value_locals`) is a box-holding word
    # whose kind changes with each store: the static `_actual_types` retyping
    # below would read the bare int of the LAST store through the container
    # recorded by an EARLIER one. Ask the runtime by kind, as `print` does.
    if enode is not None and gimple_ctypes.TypeLattice.is_int_word(et) \
            and isinstance(enode, gimple_ctypes.IdentExpr) \
            and _as_str(enode.name) in mixed_value_locals(gen):
        return _repr_boxed_container(gen, ev)
    # A `d[k]` read whose value type was unknown at compile time: the read's
    # word IS the value (a kind-1/3/4 slot answers with its own box, an
    # int/str slot with its bare word), so stringify THE WORD by its runtime
    # kind (`mojo_repr_boxed` is str() semantics for every kind: a bool box
    # spells True/False, None box None, a double box its float, a str slot its
    # own UNquoted text, a bytes slot the b'...' repr, a container its repr,
    # any other word its decimal). This used to RE-READ the slot through
    # (dict, key): the re-read answers the slot's CURRENT value, so a mutation
    # between the read and the stringification changed the answer — measured
    # 2026-12-14 (reference-compiled vs CPython): `x = d["f"]; d["f"] = True;
    # str(x)` printed True for the stored False, `f"{s}"` printed the post-
    # mutation text, `str(i)`/`repr(i)` printed the post-mutation int. The
    # word carries the kind itself, so the re-read is gone (the same principle
    # as `_box_escaping_dict_slot_read`'s fix); the record is still the gate
    # that says this word came from a `d[k]` read.
    _dsr = getattr(gen, '_dict_slot_reads', {})
    _dsr_hit = _dsr.get(ev)
    if _dsr_hit is None and enode is not None and isinstance(enode, gimple_ctypes.IdentExpr):
        _dsr_hit = _dsr.get(_as_str(enode.name))
    if gimple_ctypes.TypeLattice.is_int_word(et) and _dsr_hit is not None:
        return gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', _as_str(ev))])
    # A boxed char* (a string pointer stored in an int64_t var, e.g. a
    # tuple-loop var read via get_str and boxed) — stringify as the string
    # it points to, not its decimal address. Without this, f-strings /
    # %s of such a value emitted `static char * <address> = "<address>"`.
    if gimple_ctypes.TypeLattice.is_int_word(et) and gimple_ctypes.TypeLattice.is_cstr(gen._get_actual_type(et, ev)):
        return gen._cast('char *', ev)
    # A slot read at a non-constant index may be a float BOX: `str(t[i])` and `f'{t[i]}'` render it as `mojo_repr_boxed`
    # does, the same as print (print(t[i]) already did; str() printed the box's integer word, 1 for 1.5).
    if gimple_ctypes.TypeLattice.is_int_word(et) and gen._word_may_be_box(_as_str(ev)):
        return gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', _as_str(ev))])   # the raw word: _to_int64 would box it
    # A boxed container (a call result whose static type is int64_t/void*
    # but whose real value, per _get_actual_type, is a container) — same
    # re-typing `print`'s dispatch already does before falling to its own
    # container branches (emit_infra.py's print-args loop). Without this,
    # f"{struct.unpack(...)}" / str(a_call_result()) fell straight to the
    # generic `mojo_str` branch below and read the container's header bytes
    # as a C string (“`f"{a_list}"` and `str(a_list)` print the container's raw header bytes”).
    et, ev = retype_boxed_container(gen, et, ev)
    if gimple_ctypes.TypeLattice.is_list(et) or gimple_ctypes.TypeLattice.is_set(et):
        # A plain container value (a literal, or a local whose static type
        # is already known) reaches here directly, same value the `print`
        # dispatch already knows how to repr — reuse its helper choice
        # rather than falling through to the generic `mojo_str` branch
        # below, which reads the container's raw header bytes as text.
        if gimple_ctypes.TypeLattice.is_list(et):
            fn, fn_args = gen._list_repr_call(ev)
        else:
            fn, fn_args = '_mojo_repr_set', [('MojoSet *', ev)]
        return gen._call_expr('char *', fn, fn_args)
    if gimple_ctypes.TypeLattice.is_dict(et):
        return gen._call_expr('char *', '_mojo_repr_dict', [('MojoDict *', ev)])
    if gimple_ctypes.TypeLattice.is_bytes(et):
        # Python str(b) / f"{b}" both give the b'...' repr text (no decode).
        return gen._call_expr('char *', 'mojo_bytes_repr', [('MojoBytes *', ev)])
    if gimple_ctypes.TypeLattice.is_memoryview(et):
        return gen._call_expr('char *', 'mojo_memoryview_repr', [('MojoMemoryView *', ev)])
    if gimple_ctypes.TypeLattice.is_bool(et):
        # Python str(True)/str(False) → "True"/"False", not the "1"/"0"
        # the int path below would produce.
        #
        # ...unless the slot holds a BOX: `def f(p, *, recursive=False)` is a
        # tagged parameter (an omitted argument arrives as `mojo_box_from_bool`),
        # and `(int)<box>` is the box's ADDRESS, so `str(recursive)` answered
        # True for a boxed False. `mojo_repr_boxed` spells any box by its kind,
        # which is the same answer for the bool it holds.
        if gen._word_may_be_box(_as_str(ev)):
            return gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', ev)])
        return gen._call_expr('char *', 'mojo_bool_to_str', [('int', ev)])
    if (gimple_ctypes.TypeLattice.is_word(et) or gimple_ctypes.TypeLattice.is_c_int(et) or gimple_ctypes.TypeLattice.is_i8(et) or gimple_ctypes.TypeLattice.is_i16(et) or gimple_ctypes.TypeLattice.is_i32(et) or gimple_ctypes.TypeLattice.is_u8(et) or gimple_ctypes.TypeLattice.is_u16(et) or gimple_ctypes.TypeLattice.is_u32(et) or gimple_ctypes.TypeLattice.is_uword(et)):
        nv = gen._to_int64(et, ev)
        # A STRUCT-UNION word (see `_struct_union_str`): a raw struct pointer or
        # the shared None box, neither of which `mojo_str_word_fresh` can spell
        # (it prints a pointer's decimal). Before the generic int-word arm,
        # which would do exactly that.
        if (gimple_ctypes.TypeLattice.is_int_word(et)
                and gen._word_is_struct_union(_as_str(ev))):
            return _struct_union_str(gen, nv)
        # A word that may be a box, a tagged dict-slot value, a string pointer
        # held in an int64_t, or a plain integer: str() via the runtime's
        # discriminator so kinds survive. For a plain integer it is the same
        # decimal string.
        # A proven number that cannot be a box is spelled as one: the decimal
        # IS the answer, with no kind to discriminate.
        if gimple_ctypes.TypeLattice.is_int_word(et) \
                and not _proven_plain_number(gen, ev):
            # The result is a FRESH copy the caller owns (`mojo_str_word_fresh`
            # releases the conversion's own transient/borrowed result itself),
            # so it is registered as fresh: a consumer that reads it once
            # (`len`, `+`, an f-string cat) frees it, where before the
            # conversion was never freed. A consumer that stores the pointer
            # claims nothing and the value is simply not freed, as before.
            _sv = gen._call_expr('char *', 'mojo_str_word_fresh', [('int64_t', nv)])
            gen._note_fresh_result(_sv)
            return _sv
        return gen._call_expr('char *', 'mojo_str_from_int', [('int64_t', nv)])
    if (gimple_ctypes.TypeLattice.is_fp16(et) or gimple_ctypes.TypeLattice.is_double(et) or gimple_ctypes.TypeLattice.is_c_float(et)):
        fv = ev if gimple_ctypes.TypeLattice.is_double(et) else gen._cast('double', ev)
        return gen._call_expr('char *', 'mojo_repr_float', [('double', fv)])
    if gimple_ctypes.TypeLattice.ends_in_star(et) and not gimple_ctypes.TypeLattice.is_voidp(et):
        # A struct value: consult the receiver's OWN dunder, `__str__`
        # first and `__repr__` second, which is CPython's order for
        # `str(x)` and is what makes `str(p)` stop printing the bare type
        # name the generated field dump produces for an empty field list.
        # This arm did not exist at all, so `str(obj)` and `"%s" % obj` —
        # a SECOND, entirely separate route from the `repr()` one — ran the
        # generated field dump, with the user's `__str__` compiled, exported
        # and never called from anywhere. Same shape as the `repr()` half
        # (bugs/CODEGEN_user_defined_dunder_repr_not_consulted_by_str_and_
        # container_spellings.md), one spelling over.
        #
        # The lookup is `user_dunder_repr_call`, SHARED with `_repr_value`
        # so the two routes cannot drift apart. No dunder → for a struct
        # this compile registered a FIELD TABLE for, CPython's `str(x)`
        # falls back to `repr(x)`, so dispatch to the same generated repr
        # the `repr()` route dispatches to (`_mojo_dispatch_repr`). The old
        # `mojo_str` fallback read the pointer's raw header bytes as a C
        # string — the `escaping_calls:` row of
        # Tools/cases_generator/analyzer.py's `Properties.dump` (an
        # f-string over an `EscapingCall` value) came out as garbage
        # instead of `EscapingCall(stmt=..., call=..., kills=None)`. A
        # struct type this compile never registered (a runtime pointer
        # such as `MojoBoundMethod *`) keeps the historical `mojo_str`
        # spelling below: it has no field table, no dispatch case, and
        # the shared `mojo_repr_obj` placeholder its `repr()` route gets
        # is spelled by the route that owns that decision.
        _rsn = et[:-2].strip()
        if _rsn:
            _rcall = struct_repr_owned_call(gen, _rsn, et, ev,
                                            ('__str__', '__repr__'))
            if _rcall is not None:
                return _rcall
            if _rsn in gen.struct_field_types:
                _vp = gen._cast('void *', ev)
                return gen._call_expr('char *', '_mojo_dispatch_repr',
                                      [('void *', _vp)])
    return gen._call_expr('char *', 'mojo_str', [(et, ev)])


def _apply_fstring_spec(gen, part_val: str, spec: str) -> str:
    """Apply a format-spec mini-language subset (fill/align/width and
    zero-padding, e.g. `{x:04d}`) to an already-stringified f-string
    value, mirroring myinterpreter._apply_fstring_format_spec so the
    compiled path and interpreter agree. Emits a runtime helper call.
    """
    # "0" prefix -> zero-pad right-aligned to the width
    fill = ' '
    align = None
    i = 0
    if len(spec) >= 2 and (spec[1] == '<' or spec[1] == '>' or spec[1] == '^'):
        fill = spec[0]
        align = spec[1]
        i = 2
    elif len(spec) >= 1 and (spec[0] == '<' or spec[0] == '>' or spec[0] == '^'):
        align = spec[0]
        i = 1
    elif len(spec) >= 1 and spec[0] == '0':
        fill = '0'
        align = '>'
        i = 1
    width_digits = ''
    while i < len(spec) and spec[i] >= '0' and spec[i] <= '9':
        width_digits += spec[i]
        i += 1
    if not width_digits:
        return part_val
    # Emit a runtime call that pads part_val to the width using the fill
    # char and alignment. Use a small inline approach: call mojo_str_rjust/
    # mojo_str_ljust/center if available, else fall back to a runtime
    # helper. Check for the runtime padding helpers:
    width = int(width_digits)
    if align == '<':
        return gen._call_expr('char *', 'mojo_str_ljust',
                               [('char *', part_val), ('int64_t', str(width)), ('char *', f'"{fill}"')])
    if align == '^':
        return gen._call_expr('char *', 'mojo_str_center',
                               [('char *', part_val), ('int64_t', str(width)), ('char *', f'"{fill}"')])
    # '>' (right-align) and '0' (zero-pad right) both rjust
    return gen._call_expr('char *', 'mojo_str_rjust',
                           [('char *', part_val), ('int64_t', str(width)), ('char *', f'"{fill}"')])


def _subst_in_value(gen, v, mapping: dict) -> int:
    # One-element holder: the result is a list, a tuple, a node, or `v` itself, which no
    # single C type holds; reading it back from the holder makes the return an untyped word.
    _h = [v]
    if isinstance(v, list):
        _h[0] = [gen._subst_in_value(x, mapping) for x in v]
    elif isinstance(v, tuple):
        _h[0] = tuple(gen._subst_in_value(x, mapping) for x in v)
    elif gimple_ctypes.dataclasses.is_dataclass(v) and not isinstance(v, type):
        _h[0] = gen._subst_idents(v, mapping)
    return _h[0]




def _known_field_elem_type(gen, member: str) -> str | None:
    """Element C type of `member` when it is a container field whose element
    type is recorded identically by every struct that has one — the
    `_known_field_type` treatment ONE LEVEL DOWN, for a boxed receiver whose
    own struct isn't statically known.

    Without this a boxed `node.methods` resolved to `MojoList *` (via
    `_known_field_type`) but with NO element type, so `for m in node.methods:`
    fell to `_gen_for_iter`'s runtime dict-or-list dispatch — whose dict arm
    binds the loop variable to a `char *` KEY while the list arm binds a real
    element, giving one variable two incompatible declared types."""
    _ets: list = []
    for _sn in gen._field_elem_types:
        _fm: dict = gen._field_elem_types[_sn]
        if member in _fm:
            _v = _fm[member]
            if _v not in _ets:
                _ets.append(_v)
    if len(_ets) == 1:
        return _ets[0]
    return None


def _known_field_nested_elem_type(gen, member: str) -> str | None:
    """`_known_field_elem_type` for the inner tuple SLOT type of a
    list-of-tuples field (see `_field_nested_elem_types`)."""
    _ets: list = []
    for _sn in gen._field_nested_elem_types:
        _fm: dict = gen._field_nested_elem_types[_sn]
        if member in _fm:
            _v = _fm[member]
            if _v not in _ets:
                _ets.append(_v)
    if len(_ets) == 1:
        return _ets[0]
    return None




def _try_lower_slice_region_eq(gen, slice_node, other_node, negate: bool):
    """`slice_node == other_node` (or `!=` if negate) where slice_node is
    a plain `s[a:b]` SliceExpr with no step - lowers to a direct
    mojo_cstr_region_eq call with no intermediate slice allocation, if
    the slice's source and the other operand are both plain `char *`.
    Returns None (do nothing, let the caller fall through to the generic
    lowering) if the shapes don't match closely enough to be safe."""
    ot, ov = gen.lower_expr(slice_node.obj)
    if not gimple_ctypes.TypeLattice.is_cstr(ot):
        return None
    oth_t, oth_v = gen.lower_expr(other_node)
    if not gimple_ctypes.TypeLattice.is_cstr(oth_t):
        return None
    if slice_node.start:
        _st, sv = gen.lower_expr(slice_node.start)
        start_v = gen._to_int64(_st, sv)
    else:
        start_v = '0'
    if slice_node.stop:
        _et, ev = gen.lower_expr(slice_node.stop)
        stop_v = gen._to_int64(_et, ev)
    else:
        stop_v = 'MOJO_SLICE_STOP_OMITTED'
    eq_t = gen._call_expr('int', 'mojo_cstr_region_eq',
                            [('char *', ov), ('int64_t', start_v), ('int64_t', stop_v), ('char *', oth_v)])
    t = gen._new_temp('_Bool')
    cmp = '== 0' if negate else '!= 0'
    build.assign(gen, f'{t}', f'{eq_t} {cmp}')
    return '_Bool', t


def _sprintf_n(gen, c_spec: str, arg_vals: list) -> str:
    """sprintf `len(arg_vals)` values through a heap buffer into `char *`,
    using a compile-time-known C format spec. Same malloc+sprintf shape
    print() already uses for its non-string/list/dict operands (see
    the print()-builtin lowering) -- factored out here since %-formatting
    needs it once per spec rather than once per call.

    More than one value because a spec may carry a `*`-width and/or a
    `.*`-precision, each of which consumes an operand of its own BEFORE the
    value (`'%0*X' % (4, 255)`). C spells that dynamic width with its own
    `*`, so the Python spec text passes through unchanged and only the
    argument list grows -- see `_format_percent_spec`."""
    buf = gen._new_temp('char *')
    vp = gen._new_temp('void *')
    fmt_t = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(c_spec)))
    gen._rt_into(vp, 'malloc', ['256'])
    build.assign(gen, f'{buf}', f'(char *) {vp}')
    # Explicit accumulation, not `', '.join(arg_vals)`: the args arrive as a
    # list built in a loop, and this file's rule for a list built that way is
    # to iterate it plainly (see `_lower_percent_format`'s `parts` comment for
    # the same reasoning at more length).
    arg_text = ''
    for _a in arg_vals:
        arg_text = arg_text + ', ' + _a
    gen._rt_void('sprintf', [buf, f"{fmt_t}{arg_text}"])
    return buf


def _sprintf_one(gen, c_spec: str, arg_val: str) -> str:
    """`_sprintf_n` for the single-value case, which is every spec without a
    `*`-width/`.*`-precision. Kept as its own name because that is what every
    caller outside %-formatting asks for, and because its one-value argument
    list is what makes its emitted line byte-identical to the pre-`_sprintf_n`
    form."""
    return _sprintf_n(gen, c_spec, [arg_val])


def _to_c_int_arg(gen, ctype: str, val: str) -> str:
    """A %-format width/precision operand as a plain C `int` lvalue.

    C reads a `*` width out of the varargs as an `int`, and this codebase's
    integers are `int64_t` everywhere, so the operand has to be narrowed
    explicitly rather than passed as-is: on a varargs boundary that is not
    merely untidy, it is the classic UB that prints a 4-digit width as
    3850227328. Emitted through a temp (never a bare cast expression) because
    every call-argument position in this emitter wants an lvalue."""
    nv = _to_int64(gen, ctype, val)
    t = gen._new_temp('int')
    build.assign(gen, f'{t}', f'(int) {nv}')
    return t


def struct_truth_dunder(gen, ctype: str) -> bool:
    """Whether `ctype` is a user-class instance whose class defines `__bool__`
    or `__len__` — i.e. whether its truthiness is a METHOD, not pointer
    non-nullness. Emits nothing; the callers that need the value ask
    `struct_instance_truthiness`."""
    if not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return False
    sn = gimple_exprtypes._struct_name_of(ctype)
    if not sn or sn not in gen.struct_field_types:
        return False
    import mojo.backend_gimple.emit_calls as _ggc
    return (_ggc._struct_defines_method(gen, sn, '__bool__')
            or _ggc._struct_defines_method(gen, sn, '__len__'))


def struct_instance_truthiness(gen, sn: str, ctype: str, val: str):
    """`if obj:` / `bool(obj)` / `not obj` for a USER-CLASS instance, or None.

    Python's rule is `__bool__`, then `__len__ != 0`, then "always true"; this
    codegen implemented only the last one, as POINTER NON-NULLNESS, which is
    true for every live instance. Measured (classes/33): `if empty:` on an
    object whose `__bool__` is False took the then-arm, `bool(empty)` printed
    the integer `1`, and `Flag(False) or "fallback"` selected the object.

    `sn` is the receiver's struct name; a class without either dunder answers
    None so the caller keeps the pointer test, which is right for such a
    class (and is all a plain C struct pointer can mean)."""
    import mojo.backend_gimple.emit_calls as _ggc
    for _dn in ('__bool__', '__len__'):
        if not _ggc._struct_defines_method(gen, sn, _dn):
            continue
        _sym = gen._struct_method_csym(sn, _dn, '')
        if not _sym:
            continue
        if _sym not in gen.func_return_types:
            # The signature table is keyed by the OVERLOAD-MANGLED symbol; a
            # dunder whose declaration took a suffix would otherwise be
            # called with an undeclared return type. Nothing to call then.
            continue
        _ret = gen.func_return_types[_sym]
        if (gimple_ctypes.TypeLattice.ends_in_star(_ret)
                and not gimple_ctypes.TypeLattice.is_cstr(_ret)):
            # A `__bool__` that answers a STRUCT — Mojo's own
            # `Bool.__bool__(self) -> Bool` (std/builtin/bool.mojo) — has no
            # scalar truth value to convert, and asking its truthiness again
            # is an infinite regress at COMPILE time (measured: that module
            # died with "maximum recursion depth exceeded"). The caller's
            # pointer test is what this type got before the dunder arm
            # existed, so skipping the dunder keeps its behaviour exactly.
            continue
        _call = gen._call_expr(_ret, _sym, [(ctype, val)])
        if _dn == '__len__':
            # `__len__` answers a COUNT; its truthiness is `!= 0`.
            _n = gen._new_temp('int64_t')
            _z = gen._new_temp('int64_t')
            _b = gen._new_temp('_Bool')
            gen._copy(_n, _call)
            gen._cast_into(_z, 'int64_t', '0')
            gen._binop_into(_b, _n, '!=', _z)
            return _b
        return gen._ensure_bool_cond(_ret, _call)
    return None


def _to_int64(gen, ctype: str, val: str) -> str:
    """Cast val to int64_t; emits to a temp so the result is always an lvalue."""
    # A value read out of a heterogeneous container at an index that is not a
    # compile-time constant may be a BOX (see mojo_list_get_boxed) — a heap
    # cell, because a float has no int64_t spelling. Every int64_t consumer
    # reaches its value through here, so this is the one place the box has to
    # come apart; `mojo_box_int` is Python's own truncation of the float it
    # holds, and returns the input unchanged when it is not a box. Printing
    # does NOT come through here (it asks `mojo_repr_boxed`, which resolves
    # both cases in one call and must see the box itself).
    if gen._word_may_be_box(val):
        t = gen._new_temp('int64_t')
        gen._rt_into(t, 'mojo_box_int', [val])
        return t
    if gimple_ctypes.TypeLattice.is_word(ctype):
        # GIMPLE: can't redundantly cast global int64_t to int64_t; just load
        return gen._ensure_local('int64_t', val)
    t = gen._new_temp('int64_t')
    if gimple_ctypes.TypeLattice.ends_in_star(ctype):
        # Pointer → int64_t requires void* intermediate in GIMPLE
        val_local = gen._ensure_local(ctype, val)
        vp = gen._cast('void *', val_local)
        gen._cast_into(t, 'int64_t', vp)
    else:
        # Non-pointer, non-int64_t: load global then cast
        val_local = gen._ensure_local(ctype, val)
        gen._cast_into(t, 'int64_t', val_local)
    return t





def _erasure_free_context(gen) -> bool:
    """True when the lowered argument C types in the function being emitted are
    the source's own types, so an exact-C-type overload choice is safe.

    A body still emitted with a symbolic/erased type parameter is not: inside a
    generic struct or function a parameter's C type can be erased to a word (e.g.
    `Scalar[dtype].cast[.uint32]()` lowers to int64_t), so the choice would be a
    guess. An enclosing generic that has been substituted to concrete types is a
    concrete specialisation, and its argument C types are real."""
    if getattr(gen, '_is_elaborated_instantiation', False):
        return True
    _cur = getattr(gen, '_current_func_node', None)
    if _cur is not None and getattr(_cur, 'comptime_params', None):
        _intu_f = getattr(gen, '_intu_func_args', None) or {}
        _fname = getattr(_cur, 'name', None)
        _concrete = False
        for (_base, _args), _mangled in _intu_f.items():
            if _mangled == _fname or _base == _fname:
                if _args and all(gimple_exprtypes._is_concrete_type_arg(a) for a in _args):
                    _concrete = True
                break
        if not _concrete:
            return False
    _sname = getattr(gen, '_current_struct_name', None) or ''
    if _sname:
        _intu_s = getattr(gen, '_intu_struct_args', None) or {}
        for (_base, _args), _mangled in _intu_s.items():
            if _mangled == _sname:
                return bool(_args) and all(
                    gimple_exprtypes._is_concrete_type_arg(a) for a in _args)
        for _st in getattr(gen, '_current_module_stmts', None) or []:
            if (type(_st).__name__ == 'StructDef' and str(_st.name) == _sname
                    and getattr(_st, 'bracket_params', None)):
                return False
    return True

def _arg_reads_type_dependent_field(gen, args) -> bool:
    """True when an argument, anywhere in its tree, reads `self.<field>` of the struct whose
    method is being emitted and that field's annotation names a type parameter or `Self.`."""
    sname = getattr(gen, '_current_struct_name', None)
    tparams = getattr(gen, '_current_struct_type_params', None)
    if not sname or not tparams:
        return False
    ann = getattr(gen, '_field_annotations', None) or {}
    dep_names = {str(t) for t in tparams}
    seen = set()

    def walk(n) -> bool:
        if id(n) in seen:
            return False
        seen.add(id(n))
        if isinstance(n, gimple_ctypes.MemberExpr) and isinstance(n.obj, gimple_ctypes.IdentExpr) \
                and n.obj.name == 'self':
            text = str(ann.get(f'{sname}.{n.member}', ''))
            if text and ('Self.' in text or any(re.search(rf'\b{re.escape(t)}\b', text)
                                                 for t in dep_names)):
                return True
        if isinstance(n, (list, tuple)):
            return any(walk(x) for x in n)
        d = getattr(n, '__dict__', None)
        if d is None:
            return False
        return any(walk(v) for v in d.values() if v is not None)

    return any(walk(a) for a in args)


def _is_overloaded_home(gen, name, source) -> bool:
    """True when the module that defines NAME declares it more than once (an overload set)."""
    src = gen._generic_source_text(source)
    return bool(src) and len(gimple_ctypes.source_decl_ends(src, ['fn', 'def'], name, '([')) > 1


def _elaborate_overload_call(gen, node: gimple_ctypes.CallExpr):
    """Resolve and elaborate an overloaded imported call (slice 4): lower the
    args, pick the matching overload by their C types, and emit the call to the
    signature-mangled concrete symbol."""
    g = node.func.name
    source = gen._imported_overloads.get(g)
    if not source:
        return None
    # Keyword-only calls (e.g. std.memory.memcpy(dest=.., src=.., count=..))
    # were previously invisible here: only node.args was lowered, so a
    # kwargs-only call always resolved with an EMPTY arg-type list, which
    # overload resolution below either fails to disambiguate or matches
    # against a wrong/empty-param candidate — either way, the argument
    # values themselves were silently dropped, emitting a call the real
    # signature can never accept (confirmed root cause of a spurious
    # `memcpy();` — zero args — that broke a cold-CAS-cache stdlib build
    # investigated 2026-07-15). Real call sites overwhelmingly write
    # kwargs in the callee's own declaration order, so appending them
    # after any positional args is the same best-effort convention used
    # elsewhere in this file (_lower_call's general kwarg padding).
    arg_pairs = [gen.lower_expr(a) for a in node.args]
    for _kn, _kexpr in (getattr(node, 'kwargs', None) or []):
        arg_pairs.append(gen.lower_expr(_kexpr))
    # A call whose arity matches exactly ONE plain overload is that overload: no
    # type choice is needed, so its home symbol is called rather than a private copy
    # elaborated under the mangled name nothing else defines (stdlib `bit.mask`'s
    # `splat(Bool)` reached from `codepoint.mojo`). Several arity matches keep the
    # elaboration below.
    import mojo.backend_gimple.emit_calls as _ec_el
    # The home symbol is called only for a `std` module: the stdlib dylib is on every
    # link line, so its definition is there. A local sibling's home symbol is defined in
    # no object on the link line, so a sibling keeps the elaborated copy, which links.
    _home_mod = _ec_el._imported_overload_home_module(gen, g) or ''
    # A relative import (`from ._macos import f`) inside the stdlib names a stdlib module
    # too: the importing file is what says so when the module name does not.
    _in_std = '/stdlib/std/' in (getattr(gen, '_current_filename', None) or '')
    _std_home = (_home_mod == 'std' or _home_mod.startswith('std.')
                 or (_home_mod.startswith('.') and _in_std))
    _home_sym = (_ec_el._imported_overload_call_symbol(gen, g, node, None)
                 if _std_home else None)
    if _home_sym is None and _std_home and _erasure_free_context(gen):
        # Several arity matches: choose by the lowered argument types, but only
        # when the enclosing generic (if any) has been substituted to concrete
        # types so those types are real. A body still emitted with a symbolic/
        # erased type parameter (e.g. `Scalar[dtype].cast[.uint32]()` lowered to
        # int64_t) keeps the refusal, because the choice would be a guess.
        _home_sym = _ec_el._imported_overload_call_symbol(
            gen, g, node, [_ct for _ct, _ in arg_pairs])
    if _home_sym is not None:
        _hret = gen.func_return_types.get(_home_sym, 'int64_t')
        return _hret, gen._call_expr(_hret, _home_sym, arg_pairs)
    # The overload symbol is qualified by the defining module (the same composition
    # `_func_csym` uses) BEFORE the object is built, so the object exports the name
    # the call site uses.
    _q = _as_str(getattr(gen, '_func_qualifier', lambda _n: '')(g))
    # An overloaded call whose ARGUMENT reads a field typed by the struct's type parameters
    # (`self._mprime.cast[.uint32]()`, field `Scalar[Self.uint_type]`) inside a generic template
    # body: that field is the erased word here, so the overload the elaborator would pick is a
    # guess, and the copy it names is never emitted (an undefined `mulhi__...Int64` in the dylib).
    # The body is refused, and its caller falls back to the prototype-only form, the same path as
    # any other unlowerable body. Calls whose arguments are concrete (`max(self.capacity() * 2,
    # min_capacity)`) keep their choice. Raised OUTSIDE the try below, whose `except` would turn
    # the refusal into a silent None.
    if _arg_reads_type_dependent_field(gen, node.args or []) and _is_overloaded_home(gen, g, source):
        raise RuntimeError(
            f'cannot compile module: overloaded call {g}() reads a type-parameter-dependent field '
            f'in a generic struct body; the overload is not decidable here')
    try:
        module_src = gen._generic_source_text(source)
        import elaborate
        info = elaborate.Elaborator(arch=gen._target_arch).elaborate_overload_call(
            module_src, g, [ct for ct, _ in arg_pairs], qualifier=_q)
    except Exception:
        gimple_ctypes._debug_note('overload elaboration failed')
        info = None
    if not info:
        return None
    import mojo.backend_gimple.emit_resolve as _er_oc
    _arg_mojo_types = [_er_oc._proven_arg_mojo_type(gen, _a, _ct)
                       for _a, (_ct, _v) in zip(node.args, arg_pairs)]
    return gen._emit_generic_instantiation(info, arg_pairs,
                                           arg_mojo_types=_arg_mojo_types)


def _emit_inline_asm(gen, asm_template, constraints: str, has_side_effect, result_type: str,
                     lower_args, missing_comment: str):
    """The one lowering of a GCC inline-asm statement. Both front ends reach it:
    `std.sys` `inlined_assembly[...]` (emit_calls) and the `pop.inline_asm` MLIR
    op (here). `lower_args()` returns the operand C expressions; it is called
    only once a template exists, so a missing template lowers no arguments.

    Returns (type, value): the output temp for a non-void asm, else ('void', '')."""
    if asm_template is None:
        build.comment(gen, missing_comment)
        if not gimple_ctypes.TypeLattice.is_void(result_type):
            dummy = gen._new_temp(result_type)
            build.assign(gen, dummy, '(int64_t)0', '  /* dummy return from inline asm */')
            return result_type, dummy
        return 'void', ''

    arg_vals = lower_args()

    # Parse constraints: split by comma, first is output if starts with =
    constraint_parts = [c.strip() for c in constraints.split(',')] if constraints else []
    output_constraints = [c for c in constraint_parts if c.startswith('=')]
    input_constraints = [c for c in constraint_parts if not c.startswith('=')]
    is_void = gimple_ctypes.TypeLattice.is_void(result_type)

    # Convert $N to %N for GCC (outputs first, then inputs)
    num_outputs = len(output_constraints) if output_constraints else (0 if is_void else 1)
    gcc_asm = asm_template
    for i in range(num_outputs + len(arg_vals)):
        gcc_asm = gcc_asm.replace(f'${i}', f'%{i}')

    out_var = None
    outputs = []
    if not is_void:
        out_var = gen._new_temp(result_type)
        # Keep the "=" prefix for GCC output constraint
        outputs.append(AsmOperand(output_constraints[0] if output_constraints else '=r', out_var))
    inputs = [AsmOperand(input_constraints[i] if i < len(input_constraints) else 'r', val)
              for i, val in enumerate(arg_vals)]
    ins = build.asm_stmt(gen, gcc_asm, outputs, inputs, bool(has_side_effect))
    gimple_ctypes._debug_note(f'_emit_inline_asm: emitted: {ins.asm.show()}')
    if out_var:
        return result_type, out_var
    return 'void', ''


_MLIR_NOT_LITERAL = object()


def _mlir_literal(expr):
    """The Python value of a literal `__mlir_op` attribute, or `_MLIR_NOT_LITERAL`.

    The forms an attribute list uses for an inline-asm op: a string
    (`assembly="..."`, `constraints="..."`), a bool (`hasSideEffects=False.__mlir_i1__()`),
    `None` (`_type=None`), and a type name (`_type=Int64`, an identifier)."""
    if isinstance(expr, gimple_ctypes.StringLiteral):
        return expr.value
    if isinstance(expr, gimple_ctypes.NoneLiteral):
        return None
    if isinstance(expr, gimple_ctypes.IdentExpr):
        return expr.name
    if isinstance(expr, gimple_ctypes.BoolLiteral):
        return expr.value
    if (isinstance(expr, gimple_ctypes.CallExpr) and not expr.args
            and isinstance(expr.func, gimple_ctypes.MemberExpr)
            and expr.func.member == '__mlir_i1__'
            and isinstance(expr.func.obj, gimple_ctypes.BoolLiteral)):
        return expr.func.obj.value
    return _MLIR_NOT_LITERAL


def _lower_inline_asm(gen, node: gimple_ctypes.CallExpr, arg_vals: list[str], op_attrs: dict):
    """Lower __mlir_op.`pop.inline_asm` to GCC inline assembly.

    The attribute list the stdlib's inlined_assembly writes:
      __mlir_op.`pop.inline_asm`[
          _type=result_type,            # a type name, or None for void
          assembly="asm template with $0, $1 for operands",
          constraints="LLVM-style constraint string",
          hasSideEffects=bool,
          isStackAligned=bool,
      ](loaded_pack)

    `op_attrs` holds each attribute whose value is a literal (`_mlir_literal`).
    A missing or non-literal `assembly=` is an error, not an empty template: an
    empty template is valid asm, so it would silently drop the statement. A
    non-literal `hasSideEffects=` is treated as True (volatile), the safe side.
    """
    if not isinstance(op_attrs.get('assembly'), str):
        raise RuntimeError(
            'pop.inline_asm: `assembly=` must be a string literal; a missing or '
            'computed template would be dropped silently')
    asm_template = op_attrs['assembly']
    constraints = op_attrs.get('constraints', '')
    if not isinstance(constraints, str):
        raise RuntimeError('pop.inline_asm: `constraints=` must be a string literal')
    has_side_effect = op_attrs.get('hasSideEffects', True)
    if not isinstance(has_side_effect, bool):
        has_side_effect = True

    # `_type=None` is void; `_type=Int64` names the result; with no `_type` the
    # node's annotation decides, as before.
    result_type = 'void'
    if '_type' in op_attrs:
        type_val = op_attrs['_type']
        if isinstance(type_val, str):
            result_type = gen._resolve_type(type_val)
    elif hasattr(node, 'type_ann') and node.type_ann:
        result_type = gen._resolve_type(node.type_ann)

    gimple_ctypes._debug_note(f'_lower_inline_asm: asm_template={asm_template!r}, constraints={constraints!r}, has_side_effect={has_side_effect}, result_type={result_type}')

    return _emit_inline_asm(gen, asm_template, constraints, has_side_effect, result_type,
                            lambda: arg_vals, '/* inline_asm: no asm template found */')


def _maybe_lower_mlir_op(gen, node: gimple_ctypes.CallExpr):
    """Lower a ``__mlir_op.\\`dialect.op\\`[attrs](args)`` call via mlir.py.

    The callee is either a ``MemberExpr`` on ``__mlir_op`` (no attr params) or
    a ``SubscriptExpr`` wrapping that member (the ``[...]`` attribute params).
    Returns ``(ctype, val)`` if handled, else ``None`` so normal dispatch runs.
    """
    gimple_ctypes._debug_note(f'_maybe_lower_mlir_op: called at line {node.line}')
    func = node.func
    attr_members: list[str] = []
    named_attrs: dict[str, object] = {}   # param name → literal value (when an __mlir_attr)
    op_attrs: dict[str, object] = {}      # param name → literal value, any literal form
    if isinstance(func, gimple_ctypes.SubscriptExpr):
        for _name, _val in (getattr(func, 'attrs', None) or []):
            if _name:
                _lit = _mlir_literal(_val)
                if _lit is not _MLIR_NOT_LITERAL:
                    op_attrs[_name] = _lit
        # Collect the op's [name=value] params. __mlir_attr literals feed both
        # index.cmp's predicate (flat list) and struct GEP's index= (by name).
        for _name, _val in (getattr(func, 'attrs', None) or []):
            if isinstance(_val, gimple_ctypes.MemberExpr) and isinstance(_val.obj, gimple_ctypes.IdentExpr) \
                    and _val.obj.name == '__mlir_attr':
                attr_members.append(_val.member)
                if _name:
                    kind, v = gimple_ctypes.mlir.parse_attr(_val.member)
                    if gimple_ctypes.mlir.is_int_or_simd_attr(kind):
                        named_attrs[_name] = v
        func = func.obj
    if not (isinstance(func, gimple_ctypes.MemberExpr) and isinstance(func.obj, gimple_ctypes.IdentExpr)
            and func.obj.name == '__mlir_op'):
        return None

    arg_pairs = [gen.lower_expr(a) for a in node.args]

    # Memory / lvalue ops (load / store / offset) need typed, statement-aware
    # emission; mlir.py classifies, we emit with operand types + ptr helpers.
    mem = gimple_ctypes.mlir.mem_op_kind(func.member)
    if mem is not None:
        return gen._lower_mlir_mem(mem, arg_pairs)

    # Struct / aggregate GEP (extract / gep / aget): read the index= field of a
    # known struct. Falls through to the deferred stub when the layout or index
    # isn't statically resolvable.
    sk = gimple_ctypes.mlir.struct_op_kind(func.member)
    if sk is not None:
        res = gen._lower_mlir_struct(sk, named_attrs.get('index'), arg_pairs)
        if res is not None:
            return res
        op = gimple_ctypes.mlir.unwrap(func.member)
        t = gen._new_temp('int64_t')
        build.assign(gen, f'{t}', f'(int64_t)0', f'  /* mlir __mlir_op.{op}: deferred: unresolved struct index/layout */')
        return 'int64_t', t

    # Index arg_pairs[i][1] directly rather than tuple-unpacking a for-
    # clause target (`for (_, v) in arg_pairs`) — the established boxing
    # bug (a 2-tuple unpack re-boxes an element to int64_t even if it
    # started as char*/a pointer).
    arg_vals = [_ap[1] for _ap in arg_pairs]
    arg_types = [_ap[0] for _ap in arg_pairs]
    op_name = gimple_ctypes.mlir.unwrap(func.member)

    # Handle pop.inline_asm specially - emit GCC inline assembly
    if op_name == 'pop.inline_asm':
        return _lower_inline_asm(gen, node, arg_vals, op_attrs)

    # GIMPLE type discipline (bool.mojo gate regression, bugs/gate-stdlib-
    # syntax.md): a checked (__GIMPLE) body is rejected by gcc the moment a
    # variable's declared type differs from the type of the expression it is
    # assigned — `int64_t _t4 = _t2 & _t3;` with _Bool operands — and a
    # binary op whose operand types differ has no form in GIMPLE at all.
    # lower_op used to report a blanket 'int64_t' result over the operands'
    # real type; every UNCHECKED context compiled the lie, and it sat until
    # the tag's position was pinned (bugs/CODEGEN_gimple_tag_ignored_on_
    # pointer_return.md) and the body was actually checked —
    # std/builtin/bool.mojo's __and__/__or__/__xor__. Now: join the op's
    # value operands to one type, materialize each differing operand into it
    # through a one-level cast (the only cast GIMPLE allows on an assignment
    # RHS), and tell lower_op the type it reports.
    slots = None
    if op_name in gimple_ctypes.mlir.BINARY_OPS or op_name in gimple_ctypes.mlir.MINMAX_OPS \
            or op_name in gimple_ctypes.mlir.CMP_OPS:
        slots = [0, 1]
    elif op_name in gimple_ctypes.mlir.TERNARY_OPS:
        slots = gimple_ctypes.mlir.TERNARY_SLOTS.get(op_name)
    elif op_name in gimple_ctypes.mlir.UNARY_OPS:
        slots = [0]
    hint = None
    vals = arg_vals
    if slots:
        _complete = True
        for _t in arg_types:
            if not _t or gimple_ctypes.TypeLattice.is_pointer(_t):
                _complete = False
        if _complete:
            hint = gimple_ctypes.TypeLattice.join_all([arg_types[i] for i in slots])
            if gimple_ctypes.TypeLattice.is_c_int(hint):
                # join's internal _Bool+int marker: the word this runtime emits
                hint = 'int64_t'
            vals = list(arg_vals)
            for i in range(len(vals)):
                _target = hint
                if op_name == 'pop.select' and i == 0:
                    _target = '_Bool'   # a GIMPLE ternary's condition is a _Bool
                if arg_types[i] != _target:
                    _vt = gen._new_temp(_target)
                    gen._cast_into(_vt, _target, f"{vals[i]}")
                    vals[i] = _vt
    res = gimple_ctypes.mlir.lower_op(func.member, vals, attr_members, result_hint=hint)
    if res is None:
        # Operands already evaluated; yield 0 so surrounding code still compiles.
        # Distinguish "deferred by design" (GPU/coro/atomics/…) from "not met yet".
        op = gimple_ctypes.mlir.unwrap(func.member)
        reason = gimple_ctypes.mlir.deferral_reason(func.member)
        note = f"deferred: {reason}" if reason else "not modeled"
        t = gen._new_temp('int64_t')
        build.assign(gen, f'{t}', f'(int64_t)0', f'  /* mlir __mlir_op.{op}: {note} */')
        return 'int64_t', t
    ctype, expr, prelude = res
    # Substitute each prelude temp into expr as it is emitted, so the
    # statement order is the placeholder order.
    for _i, (_pc, _pe) in enumerate(prelude):
        expr = expr.replace('{t%d}' % _i, gen._new_val(_pc, _pe))
    t = gen._new_val(ctype, expr)
    return ctype, t


def _compr_range_loop(gen, node, gen0, res: str, res_type: str):
    # `_compr_bind_target` (not a bare `_declare_var(..., force=...)`): the
    # bind/restore PAIR is what makes the shadow last exactly as long as the
    # comprehension. Every arm that only passed `force=` left the shadowed C
    # variable reachable under the source name for the REST OF THE FUNCTION,
    # so the comprehension's last element is what every later read of that
    # name saw -- `x = 5; out = [x for x in range(n)]; return x` answered 3
    # where CPython answers 5.
    saved_target = _compr_bind_target(gen, _as_str(gen0.target), 'int64_t')
    args = gen0.iterable.args
    dynamic_step = False
    if len(args) == 1:
        # Explicitly-typed int64_t TEMPS, not bare '0'/'1' string
        # literals -- see the increment-temp comment further down for
        # the exact failure mode this class of bug produces. A bare
        # '0'/'1' defaults to C `int` under strict -fgimple (which has
        # no implicit int->int64_t widening across statements), so
        # `{target} = 0;` (target declared int64_t two lines above)
        # and the increment `{target} + 1` both produced "non-trivial
        # conversion in 'integer_cst'"/"type mismatch in binary
        # expression" for EVERY 1-arg/2-arg range()-based comprehension
        # (`[i * 4 for i in range(n)]`) -- not just the increment-temp
        # DECLARATION shape the prior fix (see below) addressed. Using
        # `self._new_val(...)` (a real pre-materialized temp, matching
        # this same function's own `one64 = self._new_val('int64_t',
        # "(int64_t)1")` pattern a few lines down) rather than simply
        # inlining the `(int64_t)` cast as a string is required too --
        # strict GIMPLE rejects a cast expression appearing directly as
        # an operand of a binary op ("expected expression before '('
        # token"); the cast must be its own prior assignment, with only
        # the resulting bare temp name used in the binary expression.
        # Found via Tools/cases_generator/cwriter.py's `CWriter.
        # __init__`: `self.indents = [i * 4 for i in range(indent + 1)]`.
# `1LL`/`0LL`, not `(int64_t)1`/`(int64_t)0`: a C-style cast is not a
# legal gimple OPERAND, so `idx + (int64_t)1` is a hard gimplification
# error ("expected expression before '(' token") that takes out the whole
# self-host closure. The `LL` suffix is the tree's existing idiom for a
# width-correct int64_t literal and needs no cast.
        start_v = gen._new_val('int64_t', '0LL')
        step_v = gen._new_val('int64_t', '1LL')
        cond_op = '<'
        _stop_t, stop_v = gen.lower_expr(args[0])
        if not gimple_ctypes.TypeLattice.is_word(_stop_t):
            # Same reasoning as start_v below: a bare int-typed bound
            # compared against the int64_t-declared loop target gives
            # "mismatching comparison operand types" under strict
            # -fgimple (GCC does NOT apply usual arithmetic conversions
            # across a GIMPLE comparison statement) — test_deque.py's
            # `list(range(50, 150))` ctor lowering.
            stop_v = gen._cast('int64_t', stop_v)
        elif gen._word_may_be_box(stop_v):
            # A boxed bound (`range(action.nargs)` with nargs a kind-'i'
            # box from a `=0` int store) compared raw walks box-address
            # counts (the _format_args infinite append loop, a20n427).
            # `_to_int64` unboxes by kind (an 'I' box passes through).
            stop_v = gen._to_int64(_stop_t, stop_v)
    elif len(args) == 2:
        start_t, start_v = gen.lower_expr(args[0])
        _stop_t, stop_v  = gen.lower_expr(args[1])
        if not gimple_ctypes.TypeLattice.is_word(_stop_t):
            stop_v = gen._cast('int64_t', stop_v)
        elif gen._word_may_be_box(stop_v):
            stop_v = gen._to_int64(_stop_t, stop_v)
        # `start_v` (unlike `stop_v`, only ever used in a comparison,
        # which undergoes GIMPLE's usual arithmetic conversion) feeds a
        # DIRECT `{target} = {start_v};` assignment below into an
        # int64_t-declared target -- the exact same bare-literal-into-
        # int64_t shape the 1-arg branch's comment above documents
        # ("non-trivial conversion in 'integer_cst'"), but that fix was
        # only ever applied to the 1-arg branch's own hardcoded
        # `(int64_t)0`, not here. A literal/`int`-typed 2-arg start
        # (`range(0, len(cl))`) hit the identical GCC error this branch
        # was never covered for. Materialize as a real int64_t temp,
        # mirroring `one64`/the 1-arg branch's own `start_v` construction.
        if not gimple_ctypes.TypeLattice.is_word(start_t):
            start_v = gen._cast('int64_t', start_v)
        elif gen._word_may_be_box(start_v):
            start_v = gen._to_int64(start_t, start_v)
# `1LL`/`0LL`, not `(int64_t)1`/`(int64_t)0`: a C-style cast is not a
# legal gimple OPERAND, so `idx + (int64_t)1` is a hard gimplification
# error ("expected expression before '(' token") that takes out the whole
# self-host closure. The `LL` suffix is the tree's existing idiom for a
# width-correct int64_t literal and needs no cast.
        step_v = gen._new_val('int64_t', '1LL')
        cond_op = '<'
    elif len(args) == 3:
        start_t, start_v = gen.lower_expr(args[0])
        _stop_t, stop_v  = gen.lower_expr(args[1])
        if not gimple_ctypes.TypeLattice.is_word(_stop_t):
            stop_v = gen._cast('int64_t', stop_v)
        elif gen._word_may_be_box(stop_v):
            stop_v = gen._to_int64(_stop_t, stop_v)
        se = args[2]
        if isinstance(se, gimple_ctypes.IntLiteral) and se.value < 0:
            cond_op = '>'
        elif isinstance(se, gimple_ctypes.UnaryOp) and se.op == '-':
            cond_op = '>'
        elif isinstance(se, gimple_ctypes.IntLiteral):
            cond_op = '<'
        else:
            cond_op = '<'; dynamic_step = True
        step_t, step_v = gen.lower_expr(se)
        # Same bare-literal-into-int64_t gap as the 2-arg branch above,
        # for BOTH `start_v` (direct `{target} = {start_v};` assignment)
        # and `step_v` (direct `{target} + {step_v}` addition feeding
        # another int64_t-typed temp below, `st`) -- a 3-arg
        # `range(0, len(cl), 2)` (turtle.py's `TurtleScreenBase.
        # _pointlist`: `[(cl[i], -cl[i+1]) for i in range(0, len(cl),
        # 2)]`) hit both: "non-trivial conversion in 'integer_cst'" on
        # `i = 0;` and "type mismatch in binary expression" on the
        # increment. `dynamic_step`'s own comparisons (`{t_sp} = {step_v}
        # > 0;`) are fine uncast, same reasoning as `stop_v` above.
        if not gimple_ctypes.TypeLattice.is_word(start_t):
            start_v = gen._cast('int64_t', start_v)
        elif gen._word_may_be_box(start_v):
            start_v = gen._to_int64(start_t, start_v)
        if not gimple_ctypes.TypeLattice.is_word(step_t):
            step_v = gen._cast('int64_t', step_v)
        elif gen._word_may_be_box(step_v):
            step_v = gen._to_int64(step_t, step_v)
    else:
        # A `range()` of more than three arguments lowers nothing. Nothing
        # downstream consumed the bind above, so undo it (a no-op for the
        # common free-name case, which is the only one that allocates) and
        # leave the enclosing function exactly as we found it.
        _restore_binding(gen, _as_str(gen0.target), saved_target)
        return

    # Every emitted reference below must go through _cname: _declare_var
    # renames targets colliding with C reserved identifiers (`index` is a
    # POSIX function, so `_declare_var('index')` declares `_var_index` and
    # records the mapping in _c_names) — emitting the raw Python name made
    # the loop write an UNDECLARED `index` while body reads (which resolve
    # through _c_names) read the declared-but-never-assigned `_var_index`
    # (GCC: "lvalue required as left operand of assignment"; real repro:
    # Tools/scripts/summarize_stats.py's `{...: v for (index, v) in
    # enumerate(...)}` inside OpcodeStats.get_specialization_failure_kinds).
    tgt_c = gen._cname(gen0.target)
    gen._copy(f"{tgt_c}", f"{start_v}")
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    if dynamic_step:
        t_lt = gen._new_temp('_Bool'); t_gt = gen._new_temp('_Bool')
        t_sp = gen._new_temp('_Bool'); cond_t = gen._new_temp('_Bool')
        gen._binop_into(t_lt, f"{tgt_c}", '<', f"{stop_v}")
        gen._binop_into(t_gt, f"{tgt_c}", '>', f"{stop_v}")
        gen._binop_into(t_sp, f"{step_v}", '>', '0')
        build.assign(gen, f'{cond_t}', f'{t_sp} ? {t_lt} : {t_gt}')
    else:
        cond_t = gen._binop('_Bool', f"{tgt_c}", cond_op, f"{stop_v}")
    gen._cond_goto(cond_t, bb_body, bb_after)
    gen._emit_label(bb_body)
    # The target holds this loop's plain int64 counter for the whole append
    # (this emitter has no bignum dispatch: the increment below is int64
    # arithmetic), so it carries the proven-integer word mark across the
    # body -- that mark is what lets `_lbt_boxed_none_compare` fold
    # `i is None` to the constant False instead of comparing the integer 0
    # with the bare-0 None word ([1 for i in range(3) if i is None]). The
    # mark is scoped to the append and withdrawn on exit.
    gen._word_mark_int_word(tgt_c)
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._word_unmark_int_word(tgt_c)
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    # `gen0.target` is declared int64_t (line above); this increment
    # temp must match exactly -- GIMPLE has no implicit int->int64_t
    # widening across statements, so declaring it 'int' (32-bit) here
    # produced "non-trivial conversion in 'var_decl'"/"type mismatch
    # in binary expression" on the very next line's `{gen0.target} =
    # {st};` for EVERY range-based comprehension (`[x for x in
    # range(...)]` and friends), not just some narrow edge case.
    # Found via pathlib/__init__.py's `tuple(self[i] for i in
    # range(*idx.indices(len(self))))`.
    st = gen._binop('int64_t', f"{tgt_c}", '+', f"{step_v}")
    gen._copy(f"{tgt_c}", st)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    # The comprehension is over: the enclosing function's own binding for this
    # name is live again (see `_restore_binding`).
    _restore_binding(gen, _as_str(gen0.target), saved_target)


def _compr_cursor_loop(gen, node, gen0, res: str, res_type: str, rec):
    """`[... for x in it]` where `it` is a resumable iterator local.

    Every other comprehension arm walked `mojo_list_len`/`mojo_list_get_*` from
    index 0, so a comprehension over a PARTIALLY CONSUMED cursor replayed the
    whole container: `it = iter([7,8,9]); next(it); print([x for x in it])`
    printed `[7, 8, 9]` where `[8, 9]` is the answer. Silent, exit 0 — and
    invisible while `it.__next__()` was still a stub that advanced nothing, so
    the only way to reach it was a `next(it)` the comprehension's author did
    not know about.

    Mirrors `_gen_for_iter_cursor` (the `for`-statement arm) element for
    element — read at the cursor, advance the cursor, leave it exhausted — and
    asks `mojo/middle/itcursor.py` for the element type and the read, so this
    and that arm cannot disagree about what the cursor means. The advance goes
    to the SHARED cursor temp, not a private index, so a `next(it)` or `for`
    AFTER the comprehension resumes where the comprehension stopped.

    Only the single-target form. A tuple target (`[a for a, b in pairs]`) is
    not claimed here and falls through to the container arms, exactly as
    `_gen_for_iter_cursor`'s call site declines the tuple target for the
    `for`-statement form — the two refusals are deliberately the same shape.
    """
    rec_cur = rec['cursor']
    elem = itc.element_ctype(rec)
    saved_target = _compr_bind_target(gen, _as_str(gen0.target), elem)
    _tgt = gen._cname(_as_str(gen0.target))
    n64 = gen._new_val('int64_t', rec['full'])
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(f"{rec_cur}", n64, bb_cond, bb_body, bb_post, bb_after, False)
    _evct, ev = itc.read_at(gen, rec, rec_cur)
    # `_safe_coerce_emit`, not a bare assignment: the loop variable may have
    # been first declared elsewhere in this function with a different C type
    # (`_declare_var` is first-decl-wins), which is the same hazard
    # `_compr_list_loop`'s single-target arm spells out at length.
    gen._safe_coerce_emit(_evct, gen._type_of(_as_str(gen0.target)), ev, _tgt)
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    # `1LL`, not `(int64_t)1`: a C-style cast is not a legal gimple OPERAND,
    # which `_compr_list_loop`'s own tuple arm records.
    gen._loop_tail(f"{rec_cur}", bb_cond, bb_post, bb_after, False)
    _restore_binding(gen, _as_str(gen0.target), saved_target)


def _compr_list_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    # `it_val` arrives from `_lower_comprehension` where it is reassigned
    # (the `_get_actual_type` cast block) — whole-function type
    # unification there can widen it back to int64_t even though it holds
    # a `MojoList *`. Every `f'... ({it_val})'` below would then emit
    # `mojo_str_from_int(<ptr>)` — a raw ASLR pointer decimal baked into
    # the generated code (`mojo_list_len (37556144960)`), the top
    # stage2-vs-stage3 non-determinism source. Bind a FRESH `char *`
    # local here (never reassigned → nothing to unify with) and use it in
    # every emitted reference. FRESH name, not `it_val = _as_str(it_val)`:
    # reassigning the param re-widens it via the same unification.
    _iv = _as_str(it_val)
    # Detect tuple unpacking target: "_, av" or "(_, av)" — and the 1-tuple
    # `(_,)` / `_,`, which unpacks too. `for_target_is_tuple` is the one reader
    # of that difference; reading "is there a comma in the text?" here is what
    # made `[x for (x,) in pairs_of_one]` bind the whole 1-tuple to `x` and
    # print `(0,)` where CPython prints `0`.
    target_str = gen0.target.strip()
    inner_str = target_str[1:-1].strip() if (target_str.startswith('(') and target_str.endswith(')')) else target_str
    if for_target_is_tuple(target_str):
        # Tuple target: each element of the outer list is a sub-list
        # (tuple). Mirrors _gen_for_list's identical, already-fixed
        # per-slot logic (see its own comment for the history): pick
        # the accessor PER SLOT via slot_types/_dict_items_val_elems/
        # _nested_elem_types instead of assuming every slot is a
        # string. The old code here read EVERY slot via
        # mojo_list_get_str unconditionally, which round-trips a
        # genuinely-numeric slot's bit pattern correctly (get_str then
        # cast back to int64_t is value-preserving) but then always
        # tagged the var `_actual_types[vn] = 'char *'` regardless —
        # so a later arithmetic use (e.g. `range(a, a + b) for a, b in
        # pairs` with pairs a list of int tuples) had `b` wrongly
        # treated as a pointer by `_lower_binary_tail`'s `_actual_
        # types.get(rv, ...)` lookup, producing "passing argument 2 of
        # 'mojo_range' makes integer from pointer without a cast".
        # Bracket-aware split (see _gen_for_list's identical fix): a naive
        # `inner_str.split(',')` tore a NESTED target like
        # `label, (value, den)` into the bogus fragments `(value` / `den)`
        # which were then declared and assigned VERBATIM as C identifiers
        # (`(value = _t10;` / `den) = _t11;`) — hard syntax errors at the
        # comprehension site (real: Tools/scripts/summarize_stats.py's
        # `[... for label, (value, den) in object_stats.items()]`).
        var_names = _split_top_level_comma(inner_str)
        # A `*`-starred slot binds the REMAINDER as a list, and every slot
        # after it is measured from the END of the item — so the position has
        # to be known before the declarations and the assignments below,
        # exactly as in `_gen_for_list` (see
        # `mojo/middle/loops_shared.starred_slot_index`, which is where the
        # shared arithmetic and the reason for it live).
        star_idx = starred_slot_index(var_names)
        n_after = 0 if star_idx < 0 else len(var_names) - star_idx - 1
        is_dict_items = _iv in gen._dict_items_val_elems
        value_elem = gen._dict_items_val_elems.get(_iv) if is_dict_items else None
        # Mirror of `_gen_for_list`'s `_tuple_boxed_slots`: a registered
        # `.items()` list carries each pair's per-slot kinds row (mojo_dict_items
        # sets it from the dict slot's setter), so the VALUE slot's word is a
        # true int only when the slot says kind 0 — a bool/None/double read
        # through the plain accessor prints as its raw word (1/0/IEEE bits)
        # where CPython prints True/None/the decimal. `mojo_list_get_boxed`
        # answers 'i' slots with the identical raw word, so an all-int pair is
        # byte-identical. This comprehension path used to diverge from the
        # `for` statement over the SAME `.items()` list exactly here:
        # `Properties.dump`'s `[f"{key}: {value}" for (key, value) in
        # simple_properties.items()]` printed `tier: 0` / `escapes: 1` where
        # the `for` spelling prints `tier: None` / `escapes: False`.
        slot_types = gen._elem_tuple_slots.get(_iv)
        pair_elem = gen._nested_elem_types.get(_iv, 'int64_t')
        # Mirror `_gen_for_list`'s identical widening: NOTHING recorded this
        # iterable's item slots (a parameter / call result), so the item may
        # be a tuple whose slots' kinds are a RUNTIME fact (its kinds row
        # travels with the value). `mojo_list_get_boxed` is the accessor that
        # is right for both an int slot (identical word) and a None/str one.
        # ...and the all-int record shape (`_tuple_slot_types_plain_int`):
        # the static 'int' slot type is the literal's storage, not proof the
        # word is never a box -- int 0 is the one ambiguous word, and the
        # bare-word bind answered `a is None` True for it (the same widening
        # `_gen_for_list` applies, bugs/CODEGEN_tuple_slot_is_none_nested).
        _compr_boxed_slots = (gen._word_has_slot_kinds(_iv)
                              or gen._word_has_slot_kinds(_as_str(_iv))
                              or is_dict_items
                              or _as_str(_iv) in gen._dict_items_val_elems
                              or (slot_types is not None
                                  or _iv not in gen._nested_elem_types)
                              or _tuple_slot_types_plain_int(gen, _iv))
        # The per-slot C types, from the ONE shared rule `_gen_for_list` uses
        # (`loops_shared._tuple_unpack_slot_elems`) rather than a copy of it:
        # this arm had its own hand-rolled version, and it drifted the moment
        # `d.items()` started handing out key OBJECTS — slot 0 stayed `char *`
        # for an integer or tuple key, so the key word was read as a string
        # pointer (`flow/29_dict_comprehension`: a SIGSEGV in
        # `mojo_dict_set_word`'s key probe). Two implementations of one rule is
        # exactly how that happens, so there is one now.
        slot_elems = _tuple_unpack_slot_elems(gen, _iv, len(var_names))

        # index walk + `_as_str` — NOT `for vn, se in zip(var_names,
        # slot_elems)`: the zip 2-tuple unpack boxes both slots on the
        # self-hosted path, so `_declare_var(vn, se)` got a boxed ctype
        # and `mojo_str_cat` in the decl builder ran `strlen()` on
        # garbage (a hard segfault on the single-TU `--dump
        # myinterpreter.py`, in a list comprehension with a tuple target).
        saved_slots = []
        for _czi in range(len(var_names)):
            _cvn = _as_str(var_names[_czi])
            _cse = _as_str(slot_elems[_czi]) if _czi < len(slot_elems) else 'int64_t'
            if _czi == star_idx:
                # The starred slot holds a LIST of the remaining elements,
                # which is also what makes it a `MojoList *` and not one of
                # the row's own slot types — see `_emit_starred_slot_list`.
                _cvn = starred_slot_name(_cvn)
                _cse = 'MojoList *'
            # Own binding per bound name, exactly as the single-target branch
            # below: `[(a, b) for a, b in pairs]` shadows BOTH names, and each
            # one's token is kept so the enclosing function's `a`/`b` come
            # back when the comprehension ends. `_compr_bind_target` owns the
            # DECLARATION as well as the shadow decision: a bare
            # `_declare_var` here first (the old `_declare_target_name`) saw
            # no `var_types` entry for a MODULE global at top level and
            # minted an unwritten local that the post-comprehension read then
            # resolved instead of the global (`a = 99` / `[a for a, b in
            # [(0, 10)]]` / `print(a)` printed garbage). A parenthesized slot
            # recurses through `_compr_target_leaf_names` here, so only its
            # INNER names are declared, as boxed int64_t (the assignment
            # recursion below reads the slot as an opaque boxed pair; mirrors
            # _gen_for_list's identical convention).
            _bind_ct = ('int64_t' if _cvn.startswith('(') and _cvn.endswith(')')
                        else _cse)
            for _bn in _compr_target_leaf_names(_cvn):
                saved_slots.append((_bn, _compr_bind_target(gen, _bn, _bind_ct)))
            if _czi == star_idx:
                _elem_put(gen, starred_slot_name(_as_str(var_names[_czi])), _as_str(slot_elems[_czi]))
        len64 = gen._rt_call('int64_t', 'mojo_list_len', [_iv])
        idx64 = gen._new_val('int64_t', '(int64_t)0')
        bb_cond = gen._new_bb(); bb_body = gen._new_bb()
        bb_post = gen._new_bb(); bb_after = gen._new_bb()
        gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
        raw_elem = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_iv, idx64])
        sub_list = gen._coerce_to_type('int64_t', 'MojoList *', raw_elem)

        def _emit_slot_assign(ptr, vn, i, se, boxed_slots):
            # Nested tuple target: the slot is an opaque boxed pair —
            # cast and recurse one level (deeper nesting recurses
            # identically), mirroring _gen_for_list. Checked BEFORE any
            # accessor dispatch so even a wrongly-str-typed slot can't
            # emit a parenthesized name verbatim.
            # `_p` fresh `char *` view: `ptr` (a `MojoList *` temp name)
            # gets unified to int64_t through this nested fn on the
            # self-hosted path, so `f'... ({ptr} ...)'` emitted a raw
            # ASLR pointer decimal (`mojo_list_get_str (46304590592, 0)`)
            # — a stage2-vs-stage3 non-determinism source.
            _p = _as_str(ptr)
            if vn.startswith('(') and vn.endswith(')'):
                raw_n = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_p, f"{i}"])
                nested_ptr = gen._coerce_to_type('int64_t', 'MojoList *', raw_n)
                nested_names = _split_top_level_comma(vn[1:-1].strip())
                for j, nn in enumerate(nested_names):
                    # The INNER tuple's per-slot kinds row is a runtime fact
                    # (the outer list's record can be absent/dropped or its
                    # static storage): box its non-str slots unconditionally,
                    # exactly as the zip/enumerate nested arms do. Passing
                    # False here left a depth-2 slot on the plain
                    # `mojo_list_get_int_fast_lenient` arm, where `a is None`
                    # compared the integer 0 with the None word.
                    _emit_slot_assign(nested_ptr, nn, j, 'int64_t', True)
                return
            cv = gen._cname(vn)
            suf = gimple_ctypes.TypeLattice.list_suffix(se)
            vt = _var_spelling(gen, vn, se)
            if suf == 'str':
                sub_str = gen._rt_call('char *', 'mojo_list_get_str', [_p, f"{i}"])
                if gimple_ctypes.TypeLattice.is_cstr(vt):
                    gen._copy(f"{cv}", sub_str)
                else:
                    sub_val = gen._cast('int64_t', sub_str)
                    gen._copy(f"{cv}", f"{sub_val}")
                    gen._actual_types[vn] = 'char *'
            elif gimple_ctypes.TypeLattice.is_double(suf):
                # A double slot of a tuple element (`for a, b in pairs`
                # inside a comprehension): read with the double accessor,
                # matching `_gen_for_list`'s `_emit_target_assign` twin.
                ds = gen._rt_call('double', 'mojo_list_get_double',
                                  [_p, f"{i}"])
                if gimple_ctypes.TypeLattice.is_double(vt):
                    gen._copy(f"{cv}", ds)
                else:
                    gen._safe_coerce_emit('double', vt, ds, cv)
            else:
                if boxed_slots and gimple_ctypes.TypeLattice.is_word(vt):
                    # The pair records its own per-slot kinds: the ONE shared
                    # unknown-kind slot bind (`loops_shared._emit_boxed_slot_bind`,
                    # see its docstring for the read and the three marks),
                    # exactly as `_gen_for_list`'s `_emit_target_assign` does.
                    # The element expression lowers in `_gen_compr_append`
                    # (called from the loop body AFTER these assignments), so
                    # the marks are live when its f-string/str() read takes the
                    # `mojo_repr_boxed` arm and its `is None` asks the box
                    # instead of comparing the word with 0. The boxed_container
                    # mark is the registry dispatch that knows a dict from an
                    # int -- a nested container slot is its bare pointer, not a
                    # box (see `_gen_for_list`'s identical mark).
                    _emit_boxed_slot_bind(gen, cv, _p, f"{i}")
                else:
                    raw = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_p, f"{i}"])
                    if gimple_ctypes.TypeLattice.is_word(vt):
                        gen._copy(f"{cv}", raw)
                    else:
                        gen._safe_coerce_emit('int64_t', vt, raw, cv)

        # With a star in the target the row's own length decides the starred
        # slot's bounds and every slot after it, so it is read once; a
        # starless target keeps the literal indices it always had.
        _sub_len = None
        if star_idx >= 0:
            _sub_len = gen._rt_call('int64_t', 'mojo_list_len', [_as_str(sub_list)])
        for i, vn in enumerate(var_names):
            if i == star_idx:
                _stop = _sub_len
                if n_after:
                    _na = gen._new_val('int64_t', f"{n_after}LL")
                    _stop = gen._binop('int64_t', f"{_sub_len}", '-', _na)
                _emit_starred_slot_list(gen, sub_list,
                                        starred_slot_name(_as_str(vn)),
                                        f"{i}LL", _stop,
                                        _as_str(slot_elems[i]))
                continue
            _slot_i = i
            if star_idx >= 0 and i > star_idx:
                _base = gen._binop('int64_t', f"{_sub_len}", '-', f"{n_after}LL")
                _off = gen._new_val('int64_t', f"{i - star_idx - 1}LL")
                _slot_i = gen._binop('int64_t', _base, '+', _off)
            _emit_slot_assign(sub_list, vn, _slot_i, slot_elems[i], _compr_boxed_slots)
        gen._gen_compr_append(node, gen0, res, res_type, bb_post)
# `1LL`/`0LL`, not `(int64_t)1`/`(int64_t)0`: a C-style cast is not a
# legal gimple OPERAND, so `idx + (int64_t)1` is a hard gimplification
# error ("expected expression before '(' token") that takes out the whole
# self-host closure. The `LL` suffix is the tree's existing idiom for a
# width-correct int64_t literal and needs no cast.
        gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
        for _sn, _st in saved_slots:
            _restore_binding(gen, _sn, _st)
        return
    # A list that carries its OWN per-slot kinds row describes each element
    # better than its promoted element type does: `[1, "one", 0, ...]` is
    # tracked as `char *` (the promoted type), but its slots are ints and
    # strs, and reading every slot as a string handed the int 1 through as the
    # pointer 1 and bound the target as a `char *`. `isinstance(x, int)` then
    # folded to a constant False from that C type and the comprehension
    # filtered everything out (`[x for x in mixed if isinstance(x, int)]`
    # printed `[]`). The `for` statement over the same list declares the
    # target `int64_t` and reads `mojo_list_get_boxed` for exactly this
    # reason (see `_gen_for_list`); the comprehension must make the identical
    # decision here, at the DECLARATION, because the element-type chosen at
    # this point is what every read of the target resolves against.
    _iv_has_kinds = (gen._word_has_slot_kinds(_iv)
                     or gen._word_has_slot_kinds(_as_str(_iv)))
    elem = 'int64_t' if _iv_has_kinds else _as_str(gen._elem_of(_iv))
    # The TUPLE arm above already binds its slots with `_compr_bind_target`
    # and restores them at its own `return`, so this arm uses the same pair
    # rather than a bare `_declare_var(force=...)`. One reason, which the
    # shadow half is not enough of on its own:
    #
    #   1. A comprehension's target is a FRESH binding, so it must not share
    #      the enclosing function's C variable. `_declare_var` is
    #      first-decl-wins, so without `force` a target that shadows an
    #      already-live name was written straight into that variable; and
    #      `force` alone leaves the shadow in place until the end of the
    #      FUNCTION, so the comprehension's last element is what every later
    #      read of that name sees — `a = [t for t in names]` then `t.k` reads
    #      the element. `_compr_bind_target`'s `force` is exactly this
    #      arm's old `_declare_var(..., force=...)`, and its saved token is
    #      what the `_restore_binding` at the bottom needs.
    #   2. `target_type = gen._type_of(...)` below is read AFTER this call, so
    #      a forced declaration also makes the element's OWN type the one the
    #      assignment below coerces to. Without it, a `char *` element whose
    #      target name happened to be a live `struct Token *` local took the
    #      "cast to int64_t if target is opaque" branch and emitted
    #      `t = (int64_t)mojo_list_get_str(...)` into a `struct Token *` —
    #      gcc's "non-trivial conversion in 'var_decl'", which is how this was
    #      found (fire_compiler.py's own `_parse_comptime`, whose multi-target
    #      comprehension named `t` while a `Token *` local `t` was live;
    #      CODEGEN_comprehension_target_shadows_struct_local).
    #
    # False in the common case — a target name that is not already live — so
    # the single-comprehension program is byte-identical to before.
    saved_target = _compr_bind_target(gen, _as_str(gen0.target), elem)
    # FRESH `char *` view of the loop-target C name: `gen0.target` (an AST
    # str field) erases to int64_t on the self-hosted path, so a bare
    # `f'  {gen0.target} = ...'` LVALUE emitted a raw ASLR pointer decimal
    # (`54648467328 = _t224;`) — a stage2-vs-stage3 idempotency failure.
    _tgt = gen._cname(_as_str(gen0.target))
    len64 = gen._rt_call('int64_t', 'mojo_list_len', [_iv])
    idx64 = gen._new_val('int64_t', '(int64_t)0')
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._loop_head(idx64, len64, bb_cond, bb_body, bb_post, bb_after, False)
    suf = gimple_ctypes.TypeLattice.list_suffix(gimple_ctypes._elem_type_of(gen, _iv))
    if _iv_has_kinds and gimple_ctypes.TypeLattice.is_word(gen._type_of(_as_str(gen0.target))):
        # a list that carries its own per-slot kinds: read each slot as the box
        # the runtime hands back (a float / str slot is boxed), exactly as the
        # `for` statement over such a list does, so the target IS the element
        # and a comprehension over it keeps each element's kind.
        # A list of CALLABLES keeps the plain read: its int slot holds a
        # function pointer, and the tagged read's integer VALUE box would be
        # invoked as the callee instead of it (see _gen_for_list's note).
        if gen._container_callable_ret.get(_as_str(_iv)):
            elem64 = gen._rt_call('int64_t', 'mojo_list_get_boxed', [_iv, idx64])
        else:
            elem64 = gen._rt_call('int64_t', 'mojo_list_get_boxed_tagged', [_iv, idx64])
        gen._word_mark_boxed(_tgt)
        # ...and the NARROW "may be the None box" fact: an `is None` on the
        # target must ask the box (`mojo_word_is_none`), and boxed-but-untagged
        # fell back to the word compare, so `[m for m in mixed if m is None]`
        # kept the 0 and False slots too (`flow/27`). Deliberately NOT
        # `_word_mark_tagged`: a str slot's read is the bare `char *`, and a
        # tagged mark made print/f-string spell it via `mojo_repr_boxed`,
        # which prints a heap string's ADDRESS (the three star-unpack/genexp
        # runner tests caught this).
        gen._word_mark_maybe_none(_tgt)
        build.assign(gen, f'{_tgt}', f'(int64_t) {elem64}')
    elif gimple_ctypes.TypeLattice.is_double(suf):
        gen._rt_into(_tgt, 'mojo_list_get_double', [_iv, idx64])
    elif suf == 'str':
        # mojo_list_get_str returns char*, handle type mismatch with target variable
        temp_str = gen._rt_call('char *', 'mojo_list_get_str', [_iv, idx64])
        target_type = gen._type_of(_as_str(gen0.target))
        if gimple_ctypes.TypeLattice.is_cstr(target_type):
            gen._copy(f"{_tgt}", temp_str)
        else:
            # Cast to int64_t if target is opaque
            int_ptr = gen._cast('int64_t', temp_str)
            gen._copy(f"{_tgt}", f"{int_ptr}")
    else:
        raw64 = gen._rt_call('int64_t', 'mojo_list_get_int_fast_lenient', [_iv, idx64])
        # The loop variable may have been first declared elsewhere in this
        # function with a non-int64_t C type (e.g. `f` used as a string in
        # one branch and as a node handle in `for f in node.fields` later —
        # _declare_var is first-decl-wins). Assigning an int64_t element
        # straight into a `char *` variable is a hard "makes pointer from
        # integer" compile error; mirror _gen_for_list's identical
        # coercion. A node handle boxed into a char*-declared var is a
        # bit-pattern-preserving cast — the field-access lowering already
        # reads boxed handles through the runtime tag dispatch.
        target_type = gen._type_of(_as_str(gen0.target))
        if not gimple_ctypes.TypeLattice.is_word(target_type):
            gen._safe_coerce_emit('int64_t', target_type, raw64, _tgt)
        else:
            build.assign(gen, f'{_tgt}', f'(int64_t) {raw64}')
            # An `int64_t` element of a list whose element kind nothing
            # recorded is a WORD of unknown kind — the same fact `_gen_for_list`
            # records for a `for` statement over the same list, and the reason
            # the two lowerings must agree. `sum(1 for v in d.values() if not v)`
            # over a dict with str/None/int values read each value as its raw
            # word and counted only the integer 0, because `not v` compared the
            # word with 0: `containers/36` answered 3 where CPython answers 4.
            gen._dyn_word_locals.add(_tgt)
            gen._dyn_word_locals.add(_as_str(gen0.target))
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._loop_tail(idx64, bb_cond, bb_post, bb_after, False)
    # The comprehension is over: the enclosing function's own binding for this
    # name is live again (see `_restore_binding`).
    _restore_binding(gen, _as_str(gen0.target), saved_target)


def _compr_generator_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    """`list(<supported generator call>())` / any other comprehension
    consuming one — mirrors _compr_list_loop's/_gen_for_generator_iter's
    resume()/value() convention (see _gen_for_generator_iter's
    docstring) so a `for` loop and this comprehension-based consumer
    (which `list(...)`/`set(...)`/etc. all route through via
    _lower_ctor_from_iterable) get identical, non-duplicated semantics."""
    _iv = _as_str(it_val)   # see _compr_list_loop
    api = gen._generator_var_api.get(_iv)
    if api is None:
        build.comment(gen, "/* TODO: comprehension over MojoGenerator* with no known API (unreachable in Milestone B scope) */")
        return
    base, vct = api['base'], api['value_ctype']
    # `[... for a, b in <tuple-yielding generator>():]` — mirrors
    # _gen_for_generator_iter's identical tuple-target handling (see
    # its own comment), EXCEPT a comprehension's target string is NOT
    # guaranteed to be paren-wrapped for a bare (unparenthesized)
    # tuple target the way ForStmt.target always is:
    # `_parse_generator_target` (fire_compiler.py) only wraps in
    # parens when the SOURCE itself wrote them (`for (a, b) in ...`);
    # `for a, b in ...` inside a comprehension parses to the literal
    # string "a, b" with no parens at all, unlike `_parse_unpack_
    # target`'s ForStmt path which always synthesizes the wrapping
    # parens regardless of source spelling. The old strict
    # startswith('(')/endswith(')') check here missed that bare form
    # entirely, silently falling through to the single-var branch
    # below and emitting a literal, invalid `e, _ = <tuple val>;`
    # comma-expression statement — which doesn't just fail to compile
    # cleanly itself, it desyncs the surrounding -fgimple parser badly
    # enough to cascade into dozens of unrelated "type defaults to
    # 'int'"/"conflicting types" errors on LATER, perfectly-formed
    # declarations (real repro: Lib/test/test_exception_group.py's
    # `[e for e, _ in leaf_generator(eg)]`). Mirrors `_compr_list_
    # loop`'s own already-correct both-forms detection (its "Detect
    # tuple unpacking target" comment) instead of reinventing a
    # narrower check.
    tuple_slot_ctypes = api.get('tuple_slot_ctypes')
    tuple_slot_elems = api.get('tuple_slot_elems')
    _target_str = gen0.target.strip()
    _inner_str = (_target_str[1:-1].strip()
                  if (_target_str.startswith('(') and _target_str.endswith(')'))
                  else _target_str)
    # `for_target_is_tuple`, not "does the text contain a comma": a 1-tuple
    # target is spelled `'(a,)'` and the comma is the only thing that says so,
    # so a comma test here has to be the one that knows about it (see
    # fire_compiler.py's "Unpacking-target representation").
    is_tuple_target = (for_target_is_tuple(_target_str)
                       and tuple_slot_ctypes is not None)
    # `[x for x, in gen()]` binds ONE name, and `gen0.target` is the literal
    # string `'(x,)'` — `_single_loop_target_name` is the reader that knows the
    # trailing comma is a spelling rather than a second slot. Declaring the raw
    # string emitted `int64_t (x,);`, which is not a C declaration, so the
    # comprehension did not compile. A real MULTI-slot target over a generator
    # whose yield arity is not a recorded tuple is the other mismatch and is
    # refused by name in the non-tuple arm below, exactly as
    # `_gen_for_generator_iter` refuses it.
    #
    # Read once, above the branch, because BOTH arms need it: the non-tuple arm
    # declares and binds it, and the `_restore_binding` call after the loop
    # has to put the enclosing function's own binding back under the SAME name
    # the loop shadowed — restoring under `gen0.target` would miss `(x,)` and
    # leave the shadow standing for the rest of the function.
    _one = _single_loop_target_name(_target_str)
    _tgt = _one if _one is not None else gen0.target
    saved_target = None
    if is_tuple_target:
        var_names = target_slots(_inner_str)
    else:
        var_names = None
        if _one is None and gimple_ctypes.for_target_is_tuple(_target_str):
            # The message lives in mojo/middle/coro.py beside the pipeline
            # pre-pass that raises the same refusal earlier (before the
            # unknown-declaration pass can answer with a less-specific
            # diagnostic for the same program): one builder, one wording.
            raise coro_mod.multi_slot_comprehension_refusal(gen0.target,
                                                             api.get('base'))
        saved_target = _compr_bind_target(gen, _tgt, vct)
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    cond_t = gen._rt_call('_Bool', f"{base}_resume", [_iv])
    gen._cond_goto(cond_t, bb_body, bb_after)
    gen._emit_label(bb_body)
    val = gen._rt_call(vct, f"{base}_value", [_iv])
    if is_tuple_target:
        gen._emit_generator_tuple_unpack(var_names, tuple_slot_ctypes, val, None, tuple_slot_elems)
    else:
        # _cname, not the raw Python name: see _compr_range_loop's
        # reserved-identifier comment (`index` et al. are renamed by
        # _declare_var; body reads resolve through _c_names).
        gen._copy(f"{gen._cname(_tgt)}", val)
        if api.get('mixed_slots') and gimple_ctypes.TypeLattice.is_word(vct):
            gen._word_mark_boxed(gen._cname(_tgt))
            gen._tagged_gen_vals.add(gen._cname(_tgt))
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    # The comprehension is over: the enclosing function's own binding for this
    # name is live again (see `_restore_binding`). A no-op for a free
    # name and for the tuple-target arm, which binds its slots through
    # `_gen_compr_append`'s own per-slot path.
    _restore_binding(gen, _tgt, saved_target)
    # Ownership: when the drained value is a freshly constructed generator
    # with no other reference (a direct call — `list(x for x in f())` /
    # `any(x for x in f())`), this drain is its only chance to be freed, so
    # destroy it, exactly as _gen_for_generator_iter does for `for x in
    # f():`. Before this, every unnamed temporary consumed here leaked its
    # whole coroutine (256KB stack + live-handle-registry entry) until
    # process exit, and the registry's quadratic growth hung any program
    # that drained enough of them (the Tools/cases_generator analyzer).
    # A named local, a module global and a parameter are marked False/absent
    # in _generator_value_owned and keep the old leave-alive behaviour:
    # `g = f(); sum(g); sum(g)` must still see a valid, exhausted generator
    # on the second pass, never a freed one.
    if gen._generator_value_owned.get(_iv):
        gen._rt_void(f"{base}_destroy", [_iv])


def _compr_dict_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    _iv = _as_str(it_val)   # see _compr_list_loop: keep the ptr a char* in the f-string
    saved_target = _compr_bind_target(gen, _as_str(gen0.target), 'char *')
    iter_t = gen._new_temp('MojoDictIter *')
    more_t = gen._new_temp('int')
    gen._rt_into(iter_t, 'mojo_dict_iter_new', [_iv])
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(more_t, 'mojo_dict_iter_next', [iter_t])
    cond_t = gen._cmp(more_t, '!=', '0')
    gen._cond_goto(cond_t, bb_body, bb_after)
    gen._emit_label(bb_body)
    key_tmp = gen._rt_call('const char *', 'mojo_dict_iter_key', [iter_t])
    tgt = gen0.target
    vt = _var_spelling(gen, tgt, 'char *')
    tgt_c = gen._cname(tgt)
    if (gimple_ctypes.TypeLattice.is_word(vt) or gimple_ctypes.TypeLattice.is_c_int(vt) or gimple_ctypes.TypeLattice.is_i32(vt)):
        vp = gen._cast('void *', key_tmp)
        box = gen._cast('int64_t', vp)
        gen._copy(f"{tgt_c}", f"{box}")
    else:
        build.assign(gen, f'{tgt_c}', f'(char *) {key_tmp}')
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    gen._rt_void('mojo_dict_iter_free', [iter_t])
    # The comprehension is over: the enclosing function's own binding for this
    # name is live again (see `_restore_binding`).
    _restore_binding(gen, _as_str(gen0.target), saved_target)


def _compr_target_is_shadowed(gen, target) -> bool:
    """True when a comprehension's loop target must get its OWN C variable.

    A comprehension's `for` target is a fresh binding in the comprehension's
    own scope, so it can never share the enclosing function's C variable for
    that source name. Without this, `_declare_var`'s first-decl-wins guard
    reused whatever was already declared -- and a self-shadowing `for n in n`
    earlier in the function leaves behind a SHADOW variable with that name,
    typed for THAT loop's elements.

    Measured in the self-host closure: `gen_module_impl` has a
    `for _n in _n` loop (int64_t elements) and later
    `{_safe_name(n) for n in _imported_names}` (a set of strings, so
    `char *`). The comprehension reused the loop's `_shadow5_n`, declared
    `int64_t`, and `char * = mojo_set_iter_val_str(...)` would not
    gimplify -- one of the four errors that took out bootstrap-stage2-cc.

    "Already bound" is not only about LOCAL C variables. `_declare_var`
    writes `var_types[name]` and `_c_names[name]`, and a bare read of a
    module-scope name consults exactly that table: `_lower_IdentExpr`'s
    module-global branch is gated on
    `(name in _func_declared_globals or name not in var_types)`. So a
    comprehension whose target happened to share a name with a MODULE
    CONSTANT silently rebound that global for the rest of the enclosing
    function, and every read after the comprehension went to the
    comprehension's last element. Measured, six lines:

        G = 5

        def f(rows):
            var out = [G for G in rows]
            return G + out[0]

    answered 3 where CPython answers 6 -- the local `G` shadowed the
    module's 5 for `return G + out[0]`, and the read never even reached
    `root__mojo_global_get_G()`. So the second question here is NOT a
    weaker one ("is there a local?") but the SAME question the read asks:
    `bare_global_read_plan` is that decision, extracted for exactly this
    second reader (see its docstring), and asking it is what keeps the
    write side and the read side from disagreeing about where a bare name
    lives.

    Only true when the name is already bound, so the single-comprehension
    case -- by far the common one -- is completely unchanged.
    """
    _n = _as_str(target)
    if _n in gen.var_types:
        return True
    return msh.bare_global_read_plan(gen, _n)[0]


def _compr_target_leaf_names(target_str: str) -> list:
    """The source names a comprehension target binds, in binding order.

    A parenthesised slot is not itself a variable, so `(a, (b, c))` binds
    `a`, `b`, `c` and not `(a, (b, c))`. One walk, so the declaration side and
    the restore side cannot disagree about how many bindings there are or what
    they are called — the same reason `_gen_for_list`'s per-slot machinery is
    bracket-aware rather than a `split(',')`.
    """
    _t = _as_str(target_str).strip()
    if _t.startswith('(') and _t.endswith(')'):
        out = []
        for _nv in _split_top_level_comma(_t[1:-1].strip()):
            out.extend(_compr_target_leaf_names(_nv))
        return out
    return [_t]


def _compr_bind_target(gen, name, ctype):
    """Declare a comprehension's loop target as a binding of its OWN, and
    return the token `_restore_binding` needs (None when the name was
    free, so the common case allocates nothing).

    A comprehension's `for` target is a new binding in the comprehension's own
    scope in every language here, so it can never reuse the enclosing
    function's C variable for that source name — and when it does, the damage
    is not subtle. Measured, six lines of plain Python (a `class` lowers to a
    struct, so the fixture is something CPython can be the oracle for; the
    regression is `test_gimple_runner.py`'s
    `comprehension_target_shadows_struct_local`): with a `struct Tok *` local
    named `t` in scope, `[t for t in names]` re-declared nothing, so the
    `char *` element was routed through an `(int64_t)` temp into the existing
    `Tok *` variable and gcc refused the whole program — `assignment to
    'Tok *' from 'int64_t' makes pointer from integer without a cast`. The same
    input with `t` an `int64_t` built, ran, and was silently wrong instead.

    So this is the `_declare_var(..., force=True)` the other comprehension
    lowerings already pass (see `_compr_target_is_shadowed`'s own docstring),
    applied where it was MISSING: every comprehension whose iterable lowers to
    a `MojoList *` goes through `_compr_list_loop`, whatever its result kind, so
    the list/set/dict comprehensions were all reaching the one loop helper that
    did not shadow.
    """
    _n = _as_str(name)
    # BUG-2026-035 (residual D): a comprehension target is a binding of its
    # OWN fed by element slot reads — never fw-evidenced. Discard any stale
    # fw status the name carried: the element store does not go through
    # `_write_dest`, so the central discard cannot see it, and a later read
    # under the RESTORED outer binding must not inherit fw evidence from a
    # shadow this comprehension made.
    gen._fw_locals.discard(_n)
    if not _compr_target_is_shadowed(gen, _n):
        gen._declare_var(_n, ctype)
        return None
    saved = _save_binding(gen, _n)
    gen._declare_var(_n, ctype, force=True)
    return saved


def _save_binding(gen, name):
    """The binding a Python local `name` has right now, across every table
    `_declare_var` writes: its C name, its type, and its element and actual
    types (each as present-or-absent, so a restore can tell "was absent" from
    "was None"). `_restore_binding` is its inverse."""
    return (gen._c_names.get(name), _elem_name(gen.var_types.get(name)),
            name in gen._elem_types, gen._elem_types.get(name),
            name in gen._actual_types, gen._actual_types.get(name))


def _bind_local_decl(gen, name, ctype):
    """Declare a `var` as a NEW binding of `name`.

    A Python-style local is typed once per function (`_declare_var` is
    first-decl-wins, and everything keyed by name follows that), which is right
    for every rebinding `x = ...` but wrong for a `var` that REDECLARES a name
    already bound: Mojo makes that a new variable in its own block, so

        var it = l.__iter__()          # int64_t handle
        with assert_raises():
            var it = iter(ll)          # MojoList *

    must not keep the outer `int64_t` storage (the old result was `it = ll;`
    with `__next__` silently stubbed, and once the cursor path refused it, a
    gcc assignment error). Such a `var` gets a fresh C name, and the outer
    binding comes back when the enclosing block closes (`_close_block_scope`).
    With no open block there is no outer scope to return to, so the shadow
    simply stands for the rest of the function.
    """
    if name not in gen.var_types:
        gen._declare_var(name, ctype)
        return
    saved = _save_binding(gen, name)
    gen._declare_var(name, ctype, force=True)
    if gen._block_scope_frames:
        gen._block_scope_frames[-1].append((name, saved))


def _open_block_scope(gen) -> list:
    """Open a block body (an if/else/elif, loop, with, try/except/finally or
    match-case body). Returns the frame `_close_block_scope` needs."""
    frame = []
    gen._block_scope_frames.append(frame)
    # BUG-2026-035 (residual D): the parallel fw frame — a `var`
    # redeclaration inside this block records the name's pre-store fw state
    # here (`_fw_note_vardecl`), and `_close_block_scope` undoes it. Plain
    # assign stores need no record: their value lands in the SAME slot, so
    # their add/discard is permanent and correct. The `__owner__` key names
    # the function that opened the frame: a lambda lifted mid-block lowers
    # through the SAME frame stack, and its own `var` redeclarations must
    # not record into the parent's frame (the record would be restored
    # into the PARENT's `_fw_locals` at the parent's close, carrying the
    # lambda's state — a wrong-function fw mark). `_fw_note_vardecl` skips
    # frames owned by another function; the nested function's own set is
    # discarded by the lambda-lift snapshot restore anyway.
    fwf: dict = {'__owner__': _as_str(getattr(gen, 'current_func_name', '') or '')}
    gen._fw_block_frames.append(fwf)
    return frame


def _fw_note_vardecl(gen, name) -> None:
    """Record a `var` redeclaration's PRE-store fw state in the innermost
    open block frame, so `_close_block_scope` can undo it (BUG-2026-035
    residual D). Only meaningful inside a block: at function level there is
    no shadow to undo, and the re-add that follows is permanent (correct —
    the declaration's value IS the binding's value from here on).

    The record is `setdefault`ed: the first change to a name within one
    frame captures the state the block was entered with, which is exactly
    what the post-block read must see once `_restore_binding` puts the
    outer binding back. Frames owned by ANOTHER function (a lambda lifted
    inside this block) are skipped — see `_open_block_scope`'s `__owner__`."""
    name = _as_str(name)
    if gen._fw_block_frames:
        fwf = gen._fw_block_frames[-1]
        if fwf.get('__owner__') != _as_str(
                getattr(gen, 'current_func_name', '') or ''):
            return
        fwf.setdefault(name, name in gen._fw_locals)


def _fw_set_local(gen, name, fw: bool) -> None:
    """Set or clear a local's fixed-width provenance (BUG-2026-035 residual
    D). Called by the proven store sites AFTER `_write_dest` has discarded
    the name: `fw=True` re-asserts provenance for a value the store proved
    plain (an fw temp, an fw local/param read); `fw=False` is the no-op the
    central discard already performed. Plain assigns inside a block do NOT
    record here — their add/discard is permanent because the value lands in
    the same slot; `var` shadows record via `_fw_note_vardecl` instead."""
    name = _as_str(name)
    if fw:
        gen._fw_locals.add(name)
    else:
        gen._fw_locals.discard(name)


def _close_block_scope(gen, frame: list) -> None:
    """Close the block `_open_block_scope` opened: undo every shadow a `var`
    made inside it, innermost first, so a read after the block sees the
    binding it saw before the block."""
    popped = gen._block_scope_frames.pop()
    assert popped is frame, 'block scopes closed out of order'
    for name, saved in reversed(frame):
        _restore_binding(gen, name, saved)
    # BUG-2026-035 (residual D): undo the fw states the block's `var`
    # redeclarations recorded — the outer binding they shadowed comes back,
    # and with it the fw status it had at block entry. `__owner__` is the
    # frame's opening function, not a name record.
    fw_frame = gen._fw_block_frames.pop()
    for _n, _had in reversed(list(fw_frame.items())):
        if _n == '__owner__':
            continue
        if _had:
            gen._fw_locals.add(_n)
        else:
            gen._fw_locals.discard(_n)


def _restore_binding(gen, name, saved):
    """Undo a shadow: put the binding `saved` (from `_save_binding`) back
    under `name`. Serves `_compr_bind_target`'s comprehension targets and the
    block-scoped `var` redeclarations of `_bind_local_decl`.

    Without this the shadow would last until the end of the function, and the
    comprehension's LAST element would be what every later read of that name
    sees — trading a loud compile error for a silent wrong answer on
    `a = [t for t in names]` followed by `t.k`. The C declaration the shadow
    made is left alone (`_declare_var`'s force branch never touches the old
    one; it is still valid C, just no longer reachable under that name), and
    the free-name case restores nothing because nothing was saved.
    """
    # `not saved` as well: a None passed as a call argument reaches the compiled body as
    # the word 0 (GIR stage 5c), and unpacking it as the 6-tuple below raised
    # "object is not iterable" for every comprehension over a free name.
    if saved is None or not saved:
        return
    _n = _as_str(name)
    prev_cname, prev_type, had_elem, prev_elem, had_actual, prev_actual = saved
    if prev_cname is None:
        gen._c_names.pop(_n, None)
    else:
        gen._c_names[_n] = prev_cname
    # POP, not assign, when there was no `var_types` entry to restore: the
    # shadow can now be taken by a name that was not a local of this function
    # at all (see `_compr_target_is_shadowed` — a MODULE-scope binding counts),
    # and `var_types[name] = None` is worse than useless, it is a live
    # "declared with no type" entry that `_lower_IdentExpr`'s
    # `name not in gen.var_types` gates read as "not a local, resolve me as a
    # global" while every other consumer saw the key and read the None.
    if prev_type is None:
        gen.var_types.pop(_n, None)
    else:
        _var_put(gen, _n, prev_type)
    if had_elem:
        _elem_put(gen, _n, prev_elem)
    else:
        gen._elem_types.pop(_n, None)
    # `_actual_types` too, because `_emit_slot_assign`'s string branch writes
    # one for the TARGET name (`gen._actual_types[vn] = 'char *'`), and a later
    # read of the enclosing binding asks that table what it holds.
    if had_actual:
        gen._actual_types[_n] = prev_actual
    else:
        gen._actual_types.pop(_n, None)


def _compr_set_loop(gen, node, gen0, res: str, res_type: str, it_val: str):
    _iv = _as_str(it_val)   # see _compr_list_loop
    # The source set's element DOMAIN picks the read, exactly as `_gen_for_set`
    # (the `for` statement over a set) does for the same three domains:
    #
    #  * str (tag 1): must round-trip its elements as `char *` — reading them
    #    back with mojo_set_iter_val_int tags the pointer bits 'int', so a
    #    later `x in frozenset` via mojo_set_contains_str misses every element.
    #  * bytes (tag 2): the slot is a NUL-terminated CONTENT copy, and its
    #    `val_i` sibling is 0 by construction — `mojo_set_iter_val_int` answers
    #    the int view of a str slot but has no bytes arm, so it handed back 0
    #    for every bytes element. Measured: `{x for x in {b'k', b'z'}}` was a
    #    one-element set of 0 (the filter form `{x for x in g if x == b'k'}`
    #    was empty), while `for x in g:` was right. Re-materialize the element
    #    through `mojo_set_val_bytes`, the accessor that exists for this tag.
    #  * int (tag 0): the bare word.
    # A source set that may hold `None` (tag 3) must round-trip its elements
    # as BOXED words (`mojo_set_iter_val_boxed`): the int read spells a
    # tag-3 slot as the int 0, so `{x for x in {None, 1}}` built `{0, 1}`
    # (`set_may_contain_none`). The boxed read answers every other tag with
    # the word that tag's consumers already read, so it subsumes the str and
    # bytes arms for a None-bearing set.
    _sv_elem = _as_str(gen._elem_of(_iv))
    _sv_is_str = (gimple_ctypes.TypeLattice.is_cstr(_sv_elem))
    _sv_is_bytes = (gimple_ctypes.TypeLattice.is_bytes(_sv_elem))
    _sv_may_none = set_may_contain_none(gen, _iv)
    saved_target = _compr_bind_target(gen, _as_str(gen0.target),
                                    'int64_t' if _sv_may_none
                                    else ('MojoBytes *' if _sv_is_bytes
                                          else ('char *' if _sv_is_str else 'int64_t')))
    iter_t = gen._new_temp('MojoSetIter *')
    more_t = gen._new_temp('int')
    gen._rt_into(iter_t, 'mojo_set_iter_new', [_iv])
    bb_cond = gen._new_bb(); bb_body = gen._new_bb()
    bb_post = gen._new_bb(); bb_after = gen._new_bb()
    gen._goto(bb_cond)
    gen._emit_label(bb_cond)
    gen._rt_into(more_t, 'mojo_set_iter_next', [iter_t])
    cond_t = gen._cmp(more_t, '!=', '0')
    gen._cond_goto(cond_t, bb_body, bb_after)
    gen._emit_label(bb_body)
    if _sv_may_none:
        # The tag-aware read, marked exactly as `_compr_list_loop` marks its
        # kinded-list read: boxed (print/str dispatch by the box's kind) and
        # maybe-none (an `is None` / `== None` on the target asks the box,
        # `mojo_word_is_none`), deliberately NOT tagged -- a str slot's read
        # is its bare `char *`, which a tagged mark spelled by its address.
        gen._rt_into(gen._cname(gen0.target), 'mojo_set_iter_val_boxed', [iter_t])
        gen._word_mark_boxed(gen._cname(_as_str(gen0.target)))
        gen._word_mark_maybe_none(gen._cname(_as_str(gen0.target)))
    elif _sv_is_bytes:
        # `mojo_set_val_bytes` takes the backing SLOT INDEX, not the iterator,
        # and the loop body is the only place that index is still the current
        # one. Same two calls as `_gen_for_set`'s tag-2 arm.
        _slot = gen._new_temp('int64_t')
        gen._rt_into(_slot, 'mojo_set_iter_pos', [iter_t])
        gen._rt_into(gen._cname(gen0.target), 'mojo_set_val_bytes', [_iv, _slot])
    elif _sv_is_str:
        gen._rt_into(gen._cname(gen0.target), 'mojo_set_iter_val_str', [iter_t])
    else:
        gen._rt_into(gen._cname(gen0.target), 'mojo_set_iter_val_int', [iter_t])
    gen._gen_compr_append(node, gen0, res, res_type, bb_post)
    gen._goto(bb_post)
    gen._emit_label(bb_post)
    gen._goto(bb_cond)
    gen._emit_label(bb_after)
    gen._rt_void('mojo_set_iter_free', [iter_t])
    # The comprehension is over: the enclosing function's own binding for this
    # name is live again (see `_restore_binding`).
    _restore_binding(gen, _as_str(gen0.target), saved_target)


def note_container_callable_ret(gen, container_val: str, value_text: str,
                                value_ctype: str = 'int64_t',
                                value_node=None, key_text=None) -> None:
    """A callable stored into a CONTAINER keeps its return type for a later
    `d[k](...)` / `lst[0](...)` call, which is the one place a container
    subscript can be a CALLEE. Called from every store of an int64 slot into
    any container this codegen tracks; a non-callable value matches none of
    the three sources below and is a no-op, which is what keeps this off the
    hot path. A callable whose result type NO source knows (a builtin read as
    a value) does not record either, but it POISONS the container's entry --
    the container-wide answer is only sound when every callable in it agrees,
    and an unknown-typed element is disagreement (see the `if not _rt` arm).

    CONTAINER, not dict: the table is keyed by the container's lowered name
    and its consumer is the subscript-callee gate in `_lower_call`, which
    asks "was a callable recorded being stored into THIS container?" without
    caring which kind it is — so `_lower_list_literal`'s per-element append
    (a single chokepoint) records through this same function, and the honest
    name is the container-neutral one. It was `_dict_callable_ret` while only
    dicts used it; `gimple_call_through_subscript_callee` and
    `gimple_call_through_a_list_subscript_callee` are the regressions that
    hold both spellings, dict and list, to one answer.

    THREE sources, because a first-class callable has more than one
    representation here and every one of them has to reach the same
    consumer:

      - `_callable_ret_types` — a non-capturing closure or a lifted free
        function, i.e. a bare `void *` function pointer.
      - `_bound_method_ret_types` — anything that needs a receiver
        alongside the pointer: a struct method bound as a value (`C().m`)
        and a CAPTURING closure (`lambda x: x + n`, whose env is the
        receiver). Both are a `MojoBoundMethod *`.
      - `value_ctype` itself, for a `MojoBoundMethod *` whose construction
        temp is not in either table because the value is a call RESULT
        (`e['c'] = mk(100)`): `_call_expr` materializes it into a fresh
        temp and nothing records its return type, because `mk`'s caller is
        not a static callable-materialization site. A `MojoBoundMethod *`
        is a callable BY CONSTRUCTION — the only producer in the tree is
        `mojo_bound_method_new` — so this is a positive test, not a guess,
        and 'int64_t' is the honest return type: that is what
        `mojo_fnptr_call_N` hands back, and the consumer uses the answer
        only to choose the helper.

    The first two alone left two silent-wrong-answer shapes, both exit 0
    with a printed `0` while `f = d[k]; f(...)` printed CPython's answer:
    `dd = {}; dd['m'] = C().m; print(dd['m'](4))` (the bound method is the
    dict's FIRST callable store, so nothing had put the container in the
    table — one lambda stored first and the bound method rides in on that
    entry, which is how the original bug report's `d['k'] = lambda a, b:
    a + b` repro looked already-fixed) and `e['c'] = mk(100)` (a call
    result, which neither table can have). The value in the dict was a
    perfectly good bound method in both cases — `mojo_fnptr_call_1`
    dispatches it, which is exactly what the working named-local spelling
    emits — so what was missing was an ENTRY, not a mechanism.
    """
    _rt = (gen._callable_ret_types.get(value_text)
           or gen._bound_method_ret_types.get(value_text))
    # A CALL RESULT (`e['c'] = mk(100)` where `mk` returns a closure). The two
    # tables above are keyed by a lowered VALUE, and a call result is a fresh
    # temp no materialization site recorded; the fact is under the CALLEE's
    # name in the compile-scoped `_return_callable_ret_types`, which the
    # callee's own `return` wrote. Same source
    # `carry_callable_ret_from_call` reads for the named-local hop, and it has
    # to be read again here because this is a different destination.
    if not _rt and isinstance(value_node, gimple_ctypes.CallExpr):
        _vf = getattr(value_node, 'func', None)
        if isinstance(_vf, gimple_ctypes.IdentExpr):
            _rt = gen._return_callable_ret_types.get(_as_str(_vf.name))
    if not _rt and gimple_ctypes.TypeLattice.is_bound_method(value_ctype):
        _rt = 'int64_t'
    if not _rt:
        # A FUNCTION VALUE whose result type is UNKNOWN. Every materialization
        # site notes the value in `_func_value_names`, but only the sites that
        # know the callee's return type record one in `_callable_ret_types` /
        # `_bound_method_ret_types` -- a builtin read as a value (`abs` in
        # `fs = [half, abs]`) is in the former and not the latter. The
        # container-wide answer is only sound when EVERY callable in the
        # container agrees on it, so an element whose type is unknown makes
        # the container ambiguous -- the same sticky '' a second disagreeing
        # type writes, and sticky in BOTH store orders (an unknown-typed
        # element arriving first poisons, and the `_cur and ...` rule below
        # never re-records over a '') -- and a call through the container then
        # keeps the box and its runtime kind (`fs[1](-3)` printed 3.0 for
        # `abs(-3)` off the list's recorded `double`; the mixed-result
        # function-list bug, fixed 2026-12-24). The test is the POSITIVE one
        # -- this value text was materialized as a function value -- so a
        # non-callable store stays the no-op it was.
        if value_text in getattr(gen, '_func_value_names', ()):
            gen._container_callable_ret[container_val] = ''
        return
    # Stage 5c: a stored callable whose lifted body returns a scalar beside
    # None makes the CONTAINER a tagged-callable source; the subscript-callee
    # gate marks the element value so the call result is a tagged word.
    _tag = (value_text in getattr(gen, '_bound_method_tagged', ())
            or value_text in getattr(gen, '_callable_tagged', ()))
    if not _tag and isinstance(value_node, gimple_ctypes.CallExpr) \
            and isinstance(value_node.func, gimple_ctypes.IdentExpr):
        _tag = bool(gen._return_ret_for(
            _as_str(value_node.func.name),
            (gen._return_bound_method_tagged, gen._return_callable_tagged)))
    if _tag:
        gen._container_callable_tagged[container_val] = 1
    _cur = gen._container_callable_ret.get(container_val)
    if key_text is not None:
        # A dict LITERAL entry with a literal key: remember THIS key's
        # callable return type, which the container-wide unanimity rule above
        # deliberately forgets once a second kind appears (funcs/08).
        gen._dict_key_callable_ret[_as_str(container_val) + '\x00' + _as_str(key_text)] = _rt
    if _cur is None:
        gen._container_callable_ret[container_val] = _rt
    elif _cur and _cur != _rt:
        # A second, DIFFERENT return type for the same container: ambiguous
        # from here on, and it must STAY ambiguous -- a third store of the
        # first type must not un-poison it, so the '' is sticky (`_cur and
        # ...` above never re-enters this branch once poisoned).
        gen._container_callable_ret[container_val] = ''


def set_struct_elem_operands(gen, ctype, val):
    """The runtime operands that make a STRUCT value a set element, or None.

    Returns `(eq_operand, hash_temp, repr_operand, type_name)`:
    the `void *` naming the struct's `_mojo_struct_eq_<S>` comparator, the
    value hash computed by the struct's own `__hash__`, the `void *` naming
    its element-repr shim (or a NULL word), and the struct's name as the
    element's TYPE DOMAIN.

    A set slot is compared only against slots of the same domain, so a set
    holding two different struct types never calls one type's `__eq__` on
    the other's layout. One helper rather than a copy per lowering site: the
    literal, the comprehension, `.add`, `discard`/`remove` and the `in` probe
    must all agree on the domain string and on which hash they store, or the
    same value added one way is invisible to the probe written another.
    """
    shim = gmp.struct_set_eq_shim(gen, ctype)
    if not shim:
        return None
    hashv = ggc._struct_hash_value(gen, ctype, val)
    if hashv is None:
        return None
    sn = gimple_exprtypes._struct_name_of(ctype)
    if not sn:
        return None
    eq_operand = elem_repr_operand(gen, shim)
    rshim = gimple_exprtypes.struct_elem_repr_shim(gen, ctype)
    repr_operand = (elem_repr_operand(gen, rshim) if rshim
                    else gen._new_val('void *', '0'))
    return eq_operand, hashv, repr_operand, gen._intern_string(sn)


def emit_set_add_struct(gen, set_val: str, ctype, val) -> bool:
    """Add a struct value to a set under its value-equality domain. False
    when `ctype` is not a value-comparable struct (caller keeps its own
    fallback)."""
    ops = set_struct_elem_operands(gen, ctype, val)
    if ops is None:
        return False
    eq_operand, hashv, repr_operand, type_name = ops
    gen._emit_call('void', '', 'mojo_set_add_struct',
                   [('MojoSet *', set_val), ('void *', val),
                    ('int64_t', hashv), ('char *', type_name),
                    ('void *', eq_operand), ('void *', repr_operand)])
    return True


def emit_set_probe_struct(gen, fname: str, set_val: str, ctype, val,
                          result_var: str = '') -> bool:
    """`mojo_set_<fname>_struct(set, val, hash, type, eq)` — the contains /
    discard / remove family, which shares one operand shape. `contains`
    writes its int answer into `result_var`."""
    ops = set_struct_elem_operands(gen, ctype, val)
    if ops is None:
        return False
    eq_operand, hashv, repr_operand, type_name = ops
    args = [('MojoSet *', set_val), ('void *', val),
            ('int64_t', hashv), ('char *', type_name),
            ('void *', eq_operand)]
    # `remove` is the one probe whose miss RAISES, and CPython's KeyError names
    # the value asked for, so it also takes the element-repr shim (the runtime
    # applies it to the probe value). contains/discard never raise on a miss.
    if fname == 'remove':
        args.append(('void *', repr_operand))
    gen._emit_call('int' if fname == 'contains' else 'void', result_var,
                   f'mojo_set_{fname}_struct', args)
    return True


def elem_repr_operand(gen, shim: str) -> str:
    """The `void *` OPERAND naming the element-repr shim, for the runtime call.

    The file-scope `static void *_funcptr_<shim> = (void *)<shim>;` this codegen
    already emits for every function-pointer target, rather than the shim's
    bare name. A function designator is not a legal gimple OPERAND, so passing
    it inline produced

        _t42 = _mojo_elem_repr_DType;

    and gcc -fgimple refused the whole closure with "non-trivial conversion in
    'function_decl'" -- one error per list literal in every module of the
    stdlib, so `make mojoc` did not link at all (measured on the stdlib
    `builtin/dtype.mojo`, three per function, plus the same shape in
    `parsing_floats.mojo`). `(void *)name` is the same problem inside a cast,
    which is equally not an operand, so the cast has to live in a real static
    initializer instead; that initializer is what `_funcptr_builtins_needed`
    collects and module_gen emits.

    Read into a TEMP rather than passed as the bare global, and that is not
    tidiness: a file-scope variable is not a legal gimple operand either, so

        mojo_list_set_elem_repr (_t1, _funcptr__mojo_elem_repr_P);

    is "invalid argument to gimple call" even with the static defined. `_new_val`
    is what every other function-pointer path already uses for exactly this --
    it emits `_t = _funcptr_X;` and hands back the temp -- so the shim is named
    and loaded the same way the lifted-closure, builtin-callable and vararg
    paths are.

    ONE spelling for every function-pointer target, which is what makes this a
    fix rather than a third way of naming the same thing: they all reach a
    function pointer through `_funcptr_` already.
    """
    gen._funcptr_builtins_needed.add(shim)
    return gen._new_val('void *', f'_funcptr_{shim}')


def emit_dict_none_key_store(gen, dict_val: str, val_ctype: str, val: str, val_node) -> None:
    """The store of a value under the `None` KEY (`{None: v}`, `d[None] = v`).

    A `None` key is its own key domain in the runtime (keykind 3), distinct from
    the integer 0 that `None` lowers to, so it cannot go through the ordinary
    key-conversion chain: every value kind has its own `mojo_dict_set_none_key_*`
    setter, chosen here exactly as `emit_dict_int_value_store` chooses for a
    string key. The one spelling, shared by the dict literal and the subscript
    store, which had only the former (so `d[None] = 5` made a separate int-0
    entry and `{None: 1, 0: 2}` could not round-trip)."""
    gen._note_container_callable_ret(dict_val, val, val_ctype, val_node)
    if gimple_ctypes.TypeLattice.is_cstr(val_ctype):
        if isinstance(val, str) and val.startswith('_slit_'):
            val = gen._new_val('char *', f"{val}")
        gen._emit_call('void', '', 'mojo_dict_set_none_key_str',
                       [('MojoDict *', dict_val), ('char *', val)])
        return
    if gen._is_none_literal(val_node):
        gen._emit_call('void', '', 'mojo_dict_set_none_key_none', [('MojoDict *', dict_val)])
        return
    if val_ctype in gimple_ctypes._FLOAT_TYPES:
        gen._emit_call('void', '', 'mojo_dict_set_none_key_double',
                       [('MojoDict *', dict_val), (val_ctype, val)])
        return
    _shim = gimple_exprtypes.struct_elem_repr_shim(gen, val_ctype)
    if _shim:
        gen._emit_call('void', '', 'mojo_dict_set_none_key_struct',
                       [('MojoDict *', dict_val), (val_ctype, val)])
        return
    # The BOX-HOLDING word arm, the same one `emit_dict_int_value_store`
    # takes: `d[None] = c.s` must keep the box's kind (see
    # `mojo_dict_set_word`'s comment).
    if gimple_ctypes.TypeLattice.is_word(val_ctype) \
            and is_box_word_expr(gen, val_node, val):
        gen._emit_call('void', '', 'mojo_dict_set_none_key_word',
                       [('MojoDict *', dict_val), ('int64_t', val)])
        return
    vv64 = gen._to_int64(val_ctype, val)
    if gimple_exprtypes.is_python_bool_expr(gen, val_node):
        gen._emit_call('void', '', 'mojo_dict_set_none_key_bool',
                       [('MojoDict *', dict_val), ('int64_t', vv64)])
        return
    gen._emit_call('void', '', 'mojo_dict_set_none_key_int',
                   [('MojoDict *', dict_val), ('int64_t', vv64)])


def emit_dict_int_value_store(gen, dict_val: str, key_ctype: str, key_val: str,
                              val_ctype: str, val: str, val_node,
                              key_node=None) -> None:
    """The one dict store, for EVERY value kind, shared by the dict literal
    (`_emit_dict_pair_store`), the dict comprehension (`_gen_compr_append`), the
    subscript store `d[k] = v`, the same store under a bytes key, and the two
    `d[k] = v` shapes that reach a dict through an opaque int-typed receiver —
    six copies of the same three lines, which is how they came to disagree:
    five still spelled the store against the deleted whole-dict marker
    `mojo_mark_dict_bool_values`, and the sixth called a
    `gen._emit_dict_int_value_store` that was never a delegate.

    Value kinds and their setters, each chosen from something the store site
    can still see (a `char *` first — see that arm's comment for why it is here
    and not at the three sites that used to carry it):

    `key_ctype == 'MojoBytes *'` is its own key domain in the runtime (see
    `_DictSlot.keykind`), which is what the `bytes_` prefix below selects — so
    the two halves of one literal cannot disagree about which domain a key is
    in.

    Every value kind is decided HERE rather than at each call site, because the
    call sites are what disagreed:
    * a FLOAT goes to `mojo_dict_set_double`, which stores the IEEE-754 bits
      with `_DictSlot.kind == 1`. It used to be `_to_int64`'d into
      `mojo_dict_set_int` on every path but the dict literal, so
      `d['f'] = 1.5` stored the integer 1 (`print(d)` said `{'f': 1}`) and the
      literal `{'f': 1.5}` stored 1.5 — one dict, two answers, decided by
      which line wrote it. A C cast cannot be used instead: `(double)` and
      `(int64_t)` casts are not legal gimple operands, which is why the
      conversion goes through the value's own declared type and a setter.
    * a Python bool — which is the same int64_t slot as the integer 1/0 here
      (see `_lower_BoolLiteral`), so the store's TYPE cannot tell them apart
      and only the EXPRESSION can — goes through `mojo_dict_set_bool`, which
      tags THAT slot `kind == 3` and the dict's repr prints True/False for
      that value alone. `is_python_bool_expr` is the one predicate that says
      so. This replaced a whole-dict registry
      (`mojo_mark_dict_bool_values`, since deleted): one bool value made every
      OTHER value in the same dict print as True/False too, so
      `{'name': p.name, 'ok': p.ok}` rendered `{'name': True, 'ok': True}`.
    * a bare `None` is int64_t 0 here and so is the integer 0, for the same
      reason, and goes through `mojo_dict_set_none` (`kind == 4`) — which is
      what lets `{'z': 0}` print `0` and `{'n': None}` print `None` from the
      same generic value repr. `_is_none_literal` is the predicate, and it is
      deliberately a bare-NAME check (`None` is parsed as `IdentExpr('None')`),
      not a value check: an `x` that HAPPENS to be None at runtime is not
      knowable here, and such a slot keeps the plain int kind.

    `note_container_callable_ret` runs first for all of them — a stored callable
    keeps its return type whatever its slot kind is.

    The store goes through `_emit_call`, NOT a raw `gen._emit`, because that
    is what resolves the placeholder key `_char_to_cstr` handed out: an
    integer key arrives as a raw machine word and `_apply_kw_keys` rewrites the
    call to the `_kw` twin (`mojo_dict_set_int_kw(d, 3, v)`). A raw emit skips
    that and hands the runtime `(char *)3` as a key to hash, which segfaults."""
    # A LITERAL string key lets the callable's return type be kept for THAT
    # key alone (`_dict_key_callable_ret`), which the container-wide
    # unanimity rule cannot do once a second kind is stored (funcs/08).
    _key_text = None
    if isinstance(key_node, gimple_ctypes.StringLiteral):
        _key_text = _as_str(getattr(key_node, 'value', ''))
    gen._note_container_callable_ret(dict_val, val, val_ctype, val_node,
                                     key_text=_key_text)
    _bs = 'bytes_' if gimple_ctypes.TypeLattice.is_bytes(key_ctype) else ''
    # A `char *` value, through `mojo_dict_set_str`, which tags the slot
    # `kind == 2`. This arm is why the function is not named for the int case
    # any more: it used to be documented as "the one dict store of a NON-STRING
    # VALUE", and the three sites that had a `char *` value each hand-rolled
    # that one line — so a FOURTH site, the one that reaches a dict through an
    # OPAQUE int-typed receiver (a container global, which reads back as the
    # boxed `int64_t`; `bare_global_read_plan` is the decision that types it),
    # had no arm at all and stored the pointer through `mojo_dict_set_int`
    # with `kind == 0`. The value was then indistinguishable from an integer,
    # and every kind-aware consumer said so: `'%(s)s' % d` printed the pointer
    # decimal where CPython prints the string. `print(d)` happened to survive,
    # because a `kind == 0` word above 65536 goes to the generic reader, which
    # renders a pointer-shaped word as a string — which is exactly why this hid
    # behind a correct-looking dict repr.
    #
    # The `_slit_` load is the same one the hand-rolled arms did: a string
    # LITERAL lowers to the bare name of a `static char *` pool entry, and the
    # setter's parameter is read as a string, so the name goes through a real
    # `char *` temp first.
    if gimple_ctypes.TypeLattice.is_cstr(val_ctype):
        if val.startswith('_slit_'):
            val = gen._new_val('char *', f"{val}")
        gen._emit_call('void', '', 'mojo_dict_set_' + _bs + 'str',
                       [('MojoDict *', dict_val), (key_ctype, key_val),
                        ('char *', val)])
        return
    if gen._is_none_literal(val_node):
        gen._emit_call('void', '', 'mojo_dict_set_' + _bs + 'none',
                       [('MojoDict *', dict_val), (key_ctype, key_val)])
        return
    if val_ctype in gimple_ctypes._FLOAT_TYPES:
        gen._emit_call('void', '', 'mojo_dict_set_' + _bs + 'double',
                       [('MojoDict *', dict_val), (key_ctype, key_val),
                        ('double', val)])
        return
    # A STRUCT value is stored TAGGED and, with the repr function this compile
    # emitted for that struct, recorded ON THE DICT — the same bargain
    # `mojo_list_set_elem_repr` makes for a list, for the same reason: the
    # value's static type is known here and is unrecoverable by the time
    # anything walks the dict, because a struct-allocated value carries no
    # runtime type tag for `_mojo_dispatch_repr` to find. Without it
    # `print({'k': p})` rendered the generated field dump `P(x='a')` where
    # CPython renders the user's `__repr__`.
    #
    # The dict records ONE function while the tag is per SLOT, so a dict
    # holding two different struct types cannot have both rendered by it: the
    # first struct recorded owns `kind == 5` and any other struct value is
    # tagged `kind == 6` — "a struct this dict's repr does not describe" — and
    # falls back to the generic dispatch. Tagging per slot is what keeps the
    # answer from depending on store ORDER: the record is never cleared, so
    # `d['p'] = p; d['n'] = 5` renders `{'p': R<a>, 'n': 5}` and
    # `d['n'] = 5; d['p'] = p` renders the same, where clearing the record on
    # the int would have made the first of those print a field dump.
    _shim = gimple_exprtypes.struct_elem_repr_shim(gen, val_ctype)
    if _shim:
        _have = gen._dict_val_repr.get(dict_val, '')
        if not _have:
            gen._dict_val_repr[dict_val] = _shim
            gen._emit_call('void', '', 'mojo_dict_set_val_repr',
                           [('MojoDict *', dict_val),
                            ('void *', elem_repr_operand(gen, _shim))])
        _st = 'struct' if _have in ('', _shim) else 'other_struct'
        if _st == 'other_struct':
            # A second struct type: its own repr goes on the slot, since the
            # dict's recorded function describes only the first one. The bytes-
            # keyed setter is the `_bs` twin of the str one.
            gen._emit_call('void', '', f'mojo_dict_set_{_bs}other_struct_repr',
                           [('MojoDict *', dict_val), (key_ctype, key_val),
                            (val_ctype, val),
                            ('void *', elem_repr_operand(gen, _shim))])
            return
        gen._emit_call('void', '', 'mojo_dict_set_' + _bs + _st,
                       [('MojoDict *', dict_val), (key_ctype, key_val),
                        (val_ctype, val)])
        return
    # A BOX-HOLDING word (stage 5c): a READ of a mixed struct field (`c.s`
    # beside `None`), a mixed-kind local, or a tagged generator word. Its C
    # type is `int64_t` and says nothing about what it holds — the kind is the
    # box's — so the store asks the runtime (`mojo_dict_set_word`, the dict
    # twin of `mojo_list_append_word`). The plain int arm below stored the
    # box's ADDRESS, which is why `{'k': c.s}` printed `{'k': 0}` for a field
    # holding `None` and `{'k': <address>}` for one holding a string.
    if gimple_ctypes.TypeLattice.is_word(val_ctype) \
            and is_box_word_expr(gen, val_node, val):
        gen._emit_call('void', '', 'mojo_dict_set_' + _bs + 'word',
                       [('MojoDict *', dict_val), (key_ctype, key_val),
                        ('int64_t', val)])
        return
    vv64 = gen._to_int64(val_ctype, val)
    _suffix = 'bool' if gimple_exprtypes.is_python_bool_expr(gen, val_node) else 'int'
    gen._emit_call('void', '', 'mojo_dict_set_' + _bs + _suffix,
                   [('MojoDict *', dict_val), (key_ctype, key_val),
                    ('int64_t', vv64)])


def set_elem_kind_byte(ctype: str) -> str:
    """The one-byte element kind an `.add(x)` / set-literature element
    contributes, in the MOJO_KIND_* style the kinds rows use ('w' = a word
    whose kind only the runtime knows). Used only to decide whether a set's
    adds AGREE; the exact row is written by the runtime
    (`mojo_set_to_list`)."""
    if gimple_ctypes.TypeLattice.is_cstr(ctype):
        return 'p'
    if gimple_ctypes.TypeLattice.is_bytes(ctype):
        return 's'
    if gimple_ctypes.TypeLattice.is_double(ctype):
        return 'd'
    if gimple_ctypes.TypeLattice.is_bool(ctype):
        return 'b'
    if gimple_ctypes.TypeLattice.is_int_word(ctype):
        return 'i'
    return 'w'


def note_set_elem_kind(gen, set_name: str, kind: str) -> None:
    """Record that `set_name` received an element of `kind` (see
    `set_elem_kind_byte`). When a set's adds DISAGREE, it is marked as a
    container whose slots carry their own kinds: `mojo_set_to_list` writes
    that exact row at run time, and a consumer that can read per slot (the
    key builder of a keyed sort) then asks the runtime instead of trusting
    the last kind's uniform accessor. That trust is what made all three
    elements of `{0, "", None}` stringify as "" and left
    `sorted(s, key=str)` in input order (`containers/26_set_add_discard`)."""
    _nm = _as_str(set_name)
    # A module-scope `.add(None)` receiver is a fresh READ temp of the
    # global (`_global_read_src`), not the global's NAME: record on the
    # name too, sharing ONE row object, or the next read of the global
    # never sees the 'n' (the `s = set(); s.add(None)` shape, where the
    # global had no kinds row to share at read time). A local receiver has
    # no source entry and is untouched.
    _gn = None
    _gsrc = getattr(gen, '_global_read_src', None)
    if _gsrc is not None and _nm in _gsrc:
        _cand = _as_str(_gsrc[_nm])
        if _cand != _nm:
            _gn = _cand
    _ks = gen._set_elem_kinds.get(_nm)
    if _gn is not None:
        _gks = gen._set_elem_kinds.get(_gn)
        if _gks is not None:
            if _ks is not None and _ks is not _gks:
                for _k in _ks:
                    if _k not in _gks:
                        _gks.append(_k)
            _ks = _gks
            gen._set_elem_kinds[_nm] = _ks
        elif _ks is None:
            _ks = []
            gen._set_elem_kinds[_gn] = _ks
            gen._set_elem_kinds[_nm] = _ks
        else:
            gen._set_elem_kinds[_gn] = _ks
    if _ks is None:
        _ks = []
        gen._set_elem_kinds[_nm] = _ks
    if kind not in _ks:
        _ks.append(kind)
    if len(_ks) > 1:
        gen._word_mark_slot_kinds(_nm)
        if _gn is not None:
            gen._word_mark_slot_kinds(_gn)


def set_may_contain_none(gen, set_name: str) -> bool:
    """Could iterating `set_name` yield a `None` member (tag 3)? The
    compile-time evidence is the recorded element kinds: a set that received
    a `None` element -- a literal, an `.add(None)` / `.add(<None local>)`, a
    comprehension element that may be the None box -- has 'n' in its kinds
    (carried onto the bound name by `carry_value_info`). Such a set must
    iterate through `mojo_set_iter_val_boxed`: the int read spells a tag-3
    slot as the int 0, which is how `for x in {None}: print(x)` printed `0`.
    A set with no recorded kinds (a parameter, a call result) answers False
    and keeps its typed read, exactly as a list with no kinds row does."""
    for _nm in (_as_str(set_name), _as_str(gen._cname(_as_str(set_name)))):
        _ks = gen._set_elem_kinds.get(_nm)
        if _ks and 'n' in _ks:
            return True
    return False


# ── module-scope `globals()` ────────────────────────────────────────────────
#
# `globals()` at module scope is the one name-table query the compiled path
# can answer statically: the module's globals ARE its `_<mod>_globals` struct,
# and the names bound before a given top-level statement are readable from the
# statement list. So a `globals()` call there lowers to a snapshot dict of
# those names (`operators = {.. for op, pat in globals().items() ..}` in
# Tools/cases_generator/lexer.py), and a direct `globals()[k] = v` store lowers
# to a runtime dispatch over the same names that writes the real struct fields
# (`for op in operators: globals()[op] = op`). Before this both were the
# generic unknown-builtin weak stub, which printed `globals: unavailable in
# compiled mode` and returned NULL: the analyzer binary ran with an empty
# operator table and died on every input.
#
# Deliberately NOT here (and refused by the write dispatch's else arm rather
# than guessed at):
#   * a `globals()` call inside a real function body — it keeps the existing
#     stub, because its "names bound so far" is a property of run time, not of
#     any statement list;
#   * creating a NEW module global through `globals()[k] = v` (a name with no
#     compiled struct field). That is arbitrary runtime name binding, a
#     different and much larger project;
#   * `del globals()[k]`, `globals().update(..)` and a snapshot dict kept in a
#     local and mutated later (the snapshot is not a live view).
# Functions, classes and imports are separate symbol kinds here (they have no
# globals-struct field), so the snapshot carries the module's value bindings,
# not every entry of CPython's module dict.
#
# One table, two readers: `lower_module_globals_read` and
# `lower_module_globals_setitem` both take their key set from
# `module_globals_bound_names`, so the dict a program iterates and the names a
# write can land on cannot disagree.


def is_module_globals_call(gen, node) -> bool:
    """True for a bare zero-argument `globals()` call this compile can lower.

    `_locally_binds_name` keeps a user function/variable that happens to be
    called `globals` on the ordinary path (real Python would shadow the
    builtin the same way). The module's globals are its `_<mod>_globals`
    struct, readable from any function of the same module, so a call inside a
    real function body is the same module namespace read as one at module top
    level — a snapshot of the module's value bindings (the read path; a
    `globals()[k] = v` store in function scope reaches the same field-dispatch
    lowering, which writes the module's struct fields).
    """
    return (isinstance(node, CallExpr)
            and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) == 'globals'
            and not node.args
            and not getattr(node, 'kwargs', None)
            and not gen._locally_binds_name('globals'))


def _mg_bind_names(target) -> list:
    """LEAF names a module-level target binds.

    `fire_compiler.for_target_names` owns the target representation (nested
    tuple/list patterns, the `'(a,)'` 1-tuple spelling, the starred leaf), so
    this is the same walk every other bound-name consumer uses rather than a
    fourth copy of it. The star is dropped because `*rest` binds `rest`.
    """
    out = []
    for _n in for_target_names(target):
        out.append(_n[1:].strip() if _n.startswith('*') else _n)
    return out


def _mg_collect_stmt_bindings(stmt, out: list) -> None:
    """Append the module-level names `stmt` binds to `out` (append-ordered,
    no duplicates).

    This is a MODULE-scope walk, and that is why it is not
    `boundnames._lbn_walk`: a comprehension's `for` target is a local of the
    comprehension (Python 3), and a `def`/`class` body's names are its own, so
    descending into either would invent names CPython's module dict does not
    contain at that point. Statement-level `for`/`if`/`try`/`with` bodies ARE
    module scope, so those recurse. A name in a branch that did not execute is
    included: the key set is the compile-time one, which is the honest bound
    this part can offer (and the doc's decision).
    """
    if isinstance(stmt, AssignStmt):
        names = _mg_bind_names(stmt.target)
    elif isinstance(stmt, MultiAssignStmt):
        names = []
        for _t in stmt.targets:
            names.extend(_mg_bind_names(_t))
    elif isinstance(stmt, AugAssignStmt):
        names = _mg_bind_names(stmt.target)
    elif isinstance(stmt, VarDecl):
        names = [_as_str(stmt.name)]
    elif isinstance(stmt, ForStmt):
        names = _mg_bind_names(stmt.target)
        _mg_collect_stmts_bindings(stmt.body, out)
        _mg_collect_stmts_bindings(stmt.else_body, out)
    elif isinstance(stmt, ComptimeForStmt):
        names = _mg_bind_names(stmt.target)
        _mg_collect_stmts_bindings(stmt.body, out)
    elif isinstance(stmt, WhileStmt):
        names = []
        _mg_collect_stmts_bindings(stmt.body, out)
        _mg_collect_stmts_bindings(stmt.else_body, out)
    elif isinstance(stmt, IfStmt):
        names = []
        _mg_collect_stmts_bindings(stmt.then_body, out)
        for _c, _b in (stmt.elifs or []):
            _mg_collect_stmts_bindings(_b, out)
        _mg_collect_stmts_bindings(stmt.else_body, out)
    elif isinstance(stmt, ComptimeIfStmt):
        names = []
        _mg_collect_stmts_bindings(stmt.then_body, out)
        for _c, _b in (stmt.elifs or []):
            _mg_collect_stmts_bindings(_b, out)
        _mg_collect_stmts_bindings(stmt.else_body, out)
    elif isinstance(stmt, TryStmt):
        names = []
        _mg_collect_stmts_bindings(stmt.body, out)
        for _h in (stmt.handlers or []):
            _hn = _as_str(_h.name)
            if _hn and _hn not in out:
                out.append(_hn)
            _mg_collect_stmts_bindings(_h.body, out)
        _mg_collect_stmts_bindings(stmt.else_body, out)
        _mg_collect_stmts_bindings(stmt.finally_body, out)
    elif isinstance(stmt, WithStmt):
        names = []
        for _it in (stmt.items or []):
            _al = _it.alias
            if _al is None:
                continue
            _an = _as_str(_al.name) if isinstance(_al, IdentExpr) else _as_str(_al)
            if _an and _an not in out:
                out.append(_an)
        _mg_collect_stmts_bindings(stmt.body, out)
    elif isinstance(stmt, MatchStmt):
        names = []
        for _mc in (stmt.cases or []):
            _mg_collect_stmts_bindings(_mc.body, out)
    elif isinstance(stmt, DelStmt):
        # `del name` removes the entry from CPython's module dict, so a later
        # `globals()` must not show it. Subscript/member deletions
        # (`del d[k]`) bind nothing.
        for _t in (stmt.targets or []):
            if isinstance(_t, IdentExpr):
                _dn = _as_str(_t.name)
                if _dn in out:
                    out.remove(_dn)
        names = []
    else:
        names = []
    for _n in names:
        if _n and _n not in out:
            out.append(_n)


def _mg_collect_stmts_bindings(stmts, out: list) -> None:
    for _s in stmts or []:
        _mg_collect_stmt_bindings(_s, out)


def note_toplevel_bindings(gen, stmt) -> None:
    """Record what a finished top-level statement bound.

    `_gen_toplevel` calls this after lowering each statement, so during the
    NEXT statement's `globals()` the list is exactly "names bound earlier in
    the module" — the runtime order for straight-line module code.
    """
    bound = getattr(gen, '_toplevel_bound_globals', None)
    if bound is None:
        bound = []
        gen._toplevel_bound_globals = bound
    _mg_collect_stmt_bindings(stmt, bound)


def module_globals_bound_names(gen) -> list:
    """The module-value names a module-scope `globals()` may expose here.

    Filtered to names this compile concluded a type for as one of THIS
    module's own globals (`_own_global_var_types`, the "it's ours" test
    `bare_global_read_plan` uses) and that have a globals-struct field. An
    import/`def`/`class` name has no field and is not a value binding of the
    compiled namespace.

    At module top level this is the sequential "names bound so far" view
    (`_toplevel_bound_globals`), so a `globals()` read sees exactly what
    CPython's module execution order has bound at that point. Inside a real
    function body the module's globals struct is the same namespace but the
    sequential cursor is a toplevel concept; there every module value global
    with a struct field is in scope, so the snapshot is the module's full set.
    """
    own = getattr(gen, '_own_global_var_types', None) or {}
    gv = getattr(gen, '_global_var_types', None) or {}
    out = []
    if getattr(gen, '_in_toplevel_gen', False):
        for _n in getattr(gen, '_toplevel_bound_globals', None) or []:
            if _n in own and _n in gv and _n not in out:
                out.append(_n)
    else:
        # Function scope: every own module global with a field is part of the
        # module namespace. Preserve a stable order (toplevel-bound names first
        # when known, then any remaining own globals).
        for _n in getattr(gen, '_toplevel_bound_globals', None) or []:
            if _n in own and _n in gv and _n not in out:
                out.append(_n)
        for _n in own:
            if _n in gv and _n not in out:
                out.append(_n)
    return out


def lower_module_globals_read(gen, node=None) -> tuple[str, str]:
    """`globals()` at module scope -> a fresh `MojoDict *` snapshot.

    Each value is read through the SAME bare-name read path a normal
    module-level `print(NAME)` uses, so the dict's slot kind (str / int /
    float / struct) agrees with the field's real C type by construction
    instead of by a second type table.
    """
    _d = gen._call_expr('MojoDict *', 'mojo_dict_new', [])
    for _name in module_globals_bound_names(gen):
        _ct, _v = gen.lower_expr(IdentExpr(_as_str(_name)))
        _k = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(_name)))
        emit_dict_int_value_store(gen, _d, 'char *', _k, _ct, _v, None)
    if module_has_overflow_dict(gen):
        # The names a run-time `globals()[k] = v` created, after the module's
        # own bindings (a field the snapshot already holds wins).
        _ov = gen._new_val('MojoDict *', _mg_overflow_field_ref(gen))
        gen._rt_void('mojo_globals_overflow_merge', [f"{_d}", f"{_ov}"])
    return 'MojoDict *', _d


def is_typing_cast_call(gen, node) -> bool:
    """True for a two-positional-arg `cast(type, value)` call whose `cast`
    arrived through a `from ... import cast` this compile could never
    resolve (the name is in `_unresolved_import_aliases`) — the CPython
    `typing.cast` shape. CPython's `typing.cast` is a run-time no-op that
    returns `value` unchanged, so the call's result is just the value
    argument. Without this the name binds to the weak "unavailable in
    compiled mode" stub, which prints and returns 0 — the
    Tools/cases_generator analyzer's `kind = cast(Literal["inst", "op"],
    tkn.text)` then classified every instruction as None (the whole
    Uops/Instructions section came out wrong) and the parse of the stack
    effects fed 0 into the dataclass constructors.

    `typing` is a CPython stdlib module this compiler does not compile
    (Lib/typing.py itself fails: a `StructDef` without `body`), so its
    imports can only ever answer this way; `_locally_binds_name` keeps a
    user function/variable that happens to be called `cast` on the
    ordinary path (real Python would shadow the import the same way).
    """
    return (isinstance(node, CallExpr)
            and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) == 'cast'
            and len(node.args) == 2
            and not getattr(node, 'kwargs', None)
            and _as_str(node.func.name) in gen._unresolved_import_aliases
            and not gen._locally_binds_name('cast'))


def is_print_value_call(gen, node) -> bool:
    """True for a `print(...)` call whose VALUE is consumed (`r = print(a, b)`,
    `f(print(x))`). Statement-position `print` is routed to `_gen_print` by
    `emit_stmts._gen_stmt_ExprStmt`; every other position reaches `_lower_call`,
    where it fell through to the ordinary call lowering: that printed only the
    first argument, with no separator and no newline, and bound the result to
    0 instead of the None the CPython call returns. `_locally_binds_name` keeps
    a user function named `print` on the ordinary path.
    """
    return (isinstance(node, CallExpr)
            and isinstance(node.func, IdentExpr)
            and _as_str(node.func.name) == 'print'
            and not gen._locally_binds_name('print'))


def lower_print_value_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`print(...)` in value position: do the print statement (the same
    `_gen_print` the statement fast path uses, so `sep=`/`end=`/`file=` and the
    trailing newline behave identically), then answer the value `None`, which
    is what CPython's `print` returns."""
    gen._gen_print(node.args, node.kwargs)
    return gen._lower_NoneLiteral(node)


def lower_typing_cast_call(gen, node: gimple_ctypes.CallExpr) -> tuple[str, str]:
    """`cast(type, value)` -> `value`: lower only the value argument and
    hand its (ctype, val) back as the call's result — the object identity
    CPython's cast has, with no call and no diagnostic. The type argument
    is never evaluated: CPython evaluates it and discards it, and here it
    is a subscript on an equally unresolved name (`Literal[...`), so
    evaluating it would just burn a temp on a value nothing reads."""
    return gen.lower_expr(node.args[1])


def _mg_write_compatible(field_t: str, val_t: str) -> bool:
    """Can `val_t` be stored into a `field_t` field without a lie?

    Same type, or two numeric types (the one coercion this codegen performs
    everywhere). Anything else — notably a `char *` value for an `int` field —
    is skipped, and a runtime key that names it reaches the honest refusal
    rather than emitting a `-Wint-conversion` hard error or a wrong value.
    """
    field_t = _as_str(field_t)
    val_t = _as_str(val_t)
    if field_t == val_t:
        return True
    _ints = gimple_ctypes._SCALAR_INT_TYPES
    _floats = gimple_ctypes._SCALAR_FLOAT_TYPES
    return ((field_t in _ints and val_t in _ints)
            or (field_t in _floats and val_t in _floats))


def _mg_arm_guard(field_t: str, val_t: str):
    """How a `globals()[key] = value` arm for a field of type `field_t` is
    taken for a value of type `val_t`.

    None: the arm is omitted -- the value cannot be stored in that field
    without a lie (a `char *` into a float field, say).
    'plain': the arm is taken on the key alone; the types agree.
    'text-word': `val_t` is an integer word, which is what a loop variable
    over a mixed-key dict is when the compiler cannot name its kind, and the
    field is text. The word may be a string: a `char *` slot is read as a
    kind-'p' box (`mojo_list_get_boxed`), so the arm is taken only when the
    word IS text (`mojo_word_is_text` accepts a string box and a bare
    registered string). Before this, such a value matched no arm and the store
    refused for every module global, although the key named it.
    'int-word': the same word into an integer field: taken only when the word
    is NOT text, so a string is never written into an int global as its
    pointer bits.
    """
    field_t = _as_str(field_t)
    val_t = _as_str(val_t)
    _ints = gimple_ctypes._SCALAR_INT_TYPES
    if val_t in _ints and gimple_ctypes.TypeLattice.is_cstr(field_t):
        return 'text-word'
    if val_t in _ints and field_t in _ints:
        return 'int-word'
    if _mg_write_compatible(field_t, val_t):
        return 'plain'
    return None


# The run-time overflow namespace of a module that stores into `globals()` by a
# key it does not bind at compile time (CODEGEN_globals_subscript_store_new_
# module_global). It is one more field of the module's `_<mod>_globals` struct,
# a `MojoDict *` created on the first store, so the namespace needs no new
# storage class: the store and the read both reach it through the struct field
# every other module global already uses. The field exists only in a module
# whose source has such a store (`module_has_overflow_dict`), so no other
# module's generated C changes.
MODULE_OVERFLOW_FIELD = '__mojo_globals_overflow'


def scan_module_has_globals_store(stmts) -> bool:
    """True when some statement of the module (at any depth, function bodies
    included) is `globals()[key] = value`. Computed once per module before any
    body is lowered, because a read of the namespace can precede the store in
    source order.

    The structural test only: `is_module_globals_call`'s `globals` shadowing
    check needs a function's scope, and a shadowed `globals` would only make
    this scan answer True for a module that never reaches the namespace, which
    costs one unused struct field.
    """
    for _s in stmts or []:
        for _n in _iter_ast(_s):
            if not isinstance(_n, AssignStmt):
                continue
            _t = _n.target
            if not isinstance(_t, SubscriptExpr):
                continue
            _c = _t.obj
            if (isinstance(_c, CallExpr) and isinstance(_c.func, IdentExpr)
                    and _as_str(_c.func.name) == 'globals'
                    and not _c.args and not getattr(_c, 'kwargs', None)):
                return True
    return False


def module_has_overflow_dict(gen) -> bool:
    """Does the module being lowered own a run-time overflow namespace?"""
    _mods = getattr(gen, '_module_dyn_globals', None)
    if not _mods:
        return False
    return (gen._current_module_ctx or 'root') in _mods


def _mg_overflow_field_ref(gen) -> str:
    """The C lvalue of this module's overflow namespace (`_<mod>_globals.<field>`),
    spelled exactly as the module's struct declares it (module_gen.py)."""
    _mod = gimple_ctypes._c_field_name(gen._current_module_ctx or 'root')
    return f"_{_mod}_globals.{gimple_ctypes._c_field_name(MODULE_OVERFLOW_FIELD)}"


def lower_module_overflow_read(gen, name: str) -> tuple[str, str]:
    """A bare read of `name` that no module binding or import answers, in a
    module with an overflow namespace: the value the run-time store put there,
    or CPython's `NameError` when no such store ran.

    The value is a word of no static kind, read through the mixed-dict
    subscript (`mojo_dict_subscript_boxed`), so the kind each store recorded
    (int / str / float / bool / None) survives to the printer, exactly as for a
    dict literal with values of several kinds.
    """
    _cur = gen._new_val('MojoDict *', _mg_overflow_field_ref(gen))
    _key = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(name)))
    t = gen._call_expr('int64_t', 'mojo_globals_overflow_get_boxed',
                       [('MojoDict *', _cur), ('char *', _key)])
    # `_cur` (the C temp), not the field name: the marker records a re-read
    # of the dict by THIS expression.
    ggc._mark_unknown_dict_value(gen, _cur, t, _key, 'str')
    return 'int64_t', t


def _mg_store_overflow(gen, key: str, vt: str, v: str) -> None:
    """Store `v` (of type `vt`) under the run-time `key` into the module's
    overflow namespace, creating the namespace on the first store.

    `emit_dict_int_value_store` decides the slot's kind from the value's C type,
    the same store a dict literal with that value makes, so a later read gets
    the kind back.
    """
    _fld = _mg_overflow_field_ref(gen)
    _cur = gen._new_val('MojoDict *', _fld)
    build.if_block(gen, gen._cmp(_cur, '==', '0'))
    _fresh = gen._call_expr('MojoDict *', 'mojo_dict_new', [])
    build.assign(gen, _fld, _fresh, '  /* first run-time global: create the namespace */')
    build.assign(gen, _cur, _fresh)
    build.end_block(gen)
    emit_dict_int_value_store(gen, _cur, 'char *', key, vt, v, None)


def lower_module_globals_setitem(gen, node) -> None:
    """`globals()[key] = value` at module scope -> a field dispatch, then the
    module's overflow namespace.

    `key` is a run-time string, so the compile-time answer is a chain of
    comparisons over the module's bound names:

    * a key that matches a bound name whose field can hold this value kind
      writes that field (the arm);
    * a key that matches a bound name whose field CANNOT hold this value kind
      is refused: CPython rebinds the name to a value of another type, and a
      compiled global is one typed C field that cannot change type. A literal
      key of that shape is refused at BUILD time; a run-time key is refused
      loudly when it runs, rather than stored where the field would keep
      answering with the old value;
    * any other key is a NEW module name: it is stored in the overflow
      namespace (`_mg_store_overflow`), where `_lower_IdentExpr`'s read finds it.

    A module with no overflow namespace (not reachable for a store the module
    scan found) keeps the old loud run-time refusal for a new name.
    """
    _kt, _kv = gen.lower_expr(node.target.index)
    _kc, _key = gen._char_to_cstr(_kt, _kv, True, True)
    _vt, _v = gen.lower_expr(node.value)
    _overflow = module_has_overflow_dict(gen)
    # Compute every comparison UP FRONT: `_new_val` emits its temp's
    # declaration where it is called, so calling it between the `if` and the
    # `else if` would put `_tN = mojo_cstr_cmp (..)` inside the emitted chain
    # and C would see `else` with no preceding `if`.
    _arms = []
    _refused = []
    _refused_names = []
    for _name in module_globals_bound_names(gen):
        _ft = gen._global_dst_ctype(_name)
        _guard = _mg_arm_guard(_ft, _vt)
        _lit = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(_name)))
        _cmp = gen._rt_call('int', 'mojo_cstr_cmp', [f"{_key}", _lit])
        _cond = gen._cmp(_cmp, '==', '0')
        if _guard is None:
            _refused.append(_cond)
            _refused_names.append(_name)
            continue
        if _guard != 'plain':
            # The value is a word of no statically known kind (a loop variable
            # over a mixed-key dict). Its kind is decided at run time, the way
            # `_repr_boxed_container` decides one: the arm is taken only for a
            # word of the field's own kind. The text arm's payload is unwrapped
            # by the coercion (`mojo_box_word` answers a string box's pointer).
            _is_text = gen._rt_call('int', 'mojo_word_is_text', [f"{_v}"])
            if _guard == 'int-word':
                _is_text = gen._cmp(_is_text, '==', '0')
            _cond = gen._binop('int', _cond, '&', _is_text)
        _arms.append((_name, _ft, _cond))
    # A LITERAL key that names a bound name this value cannot be stored in is
    # refused at build time: the key is known, so the store can never succeed.
    if isinstance(node.target.index, gimple_ctypes.StringLiteral):
        _lit_key = _as_str(getattr(node.target.index, 'value', ''))
        if _lit_key in _refused_names:
            raise RuntimeError(
                'error: globals()[' + repr(_lit_key) + '] = value cannot be compiled: '
                'the module global ' + _lit_key + ' is a single typed C field of a '
                'different kind, and the compiled path cannot re-type a global at run '
                'time (CPython rebinds the name to the value).')
    if not _arms and not _overflow and not _refused:
        # The value's kind matches NO module-global field and there is no
        # overflow namespace to take a new name: this store can never write
        # anything, so refuse the BUILD with a diagnostic naming the store.
        raise RuntimeError(
            'error: globals()[name] = value cannot be compiled: the value is '
            'of type ' + _as_str(_vt) + ', and no module global of this '
            'compiled module has a field that can hold it -- each global is a '
            'single typed C field, and the compiled path cannot re-type a '
            'global at run time (CPython rebinds the name to the value). The '
            'store would raise when it runs; the build is refused here '
            'instead.')
    for _i, (_name, _ft, _cond) in enumerate(_arms):
        if _i == 0:
            build.if_block(gen, _cond)
        else:
            build.else_if_block(gen, _cond)
        gen._safe_coerce_emit(_vt, _ft, _v, _write_dest(gen, _name))
        build.end_block(gen)
    # Everything after the arms is the not-a-field branch: a key that matched
    # no arm (a new name, or a refused bound name) reaches it.
    if _arms:
        build.else_block(gen)
    for _rc, _rn in zip(_refused, _refused_names):
        build.if_block(gen, _rc)
        gen._rt_void('mojo_raise_not_implemented',
                     ['"globals()[name] = value: rebinding a module global to a value of '
                      'another kind is not supported by the compiled path"'])
        build.end_block(gen)
    if _overflow:
        _mg_store_overflow(gen, _key, _vt, _v)
    else:
        gen._rt_void('mojo_raise_not_implemented',
                     ['"globals()[name] = value: creating a new module global '
                      'at run time is not supported by the compiled path"'])
    if _arms:
        build.end_block(gen)


def lower_module_globals_delitem(gen, node) -> None:
    """`del globals()[key]` at module scope -> a name check, then the module's
    overflow namespace. The mirror of `lower_module_globals_setitem`.

    The module's globals are a live view: a deletion must remove the module
    binding, not a key from the snapshot `globals()` reads as a temporary
    (`lower_module_globals_read`), which is what the generic subscript path
    did, silently. `key` is a run-time string, so:

    * a key that names a bound name is refused. That name is a single typed C
      field with no presence bit, so there is nothing to clear, and removing
      it silently would leave the field answering with the old value. A
      LITERAL key is refused at build time; a run-time key is refused when it
      runs, as `lower_module_globals_setitem` refuses a re-typing store;
    * any other key is a run-time name: it is removed from the overflow
      namespace (`mojo_dict_del_item`). That runtime call raises `KeyError`
      on a miss, which is CPython's answer, and a NULL namespace (no run-time
      store has created it yet, or the module has none) is a miss too. The
      bare-name read of the removed name then raises `NameError`
      (`mojo_globals_overflow_get_boxed`).
    """
    if isinstance(node.index, gimple_ctypes.SliceExpr):
        raise RuntimeError(
            'error: del globals()[slice] cannot be compiled: the module namespace '
            'is a mapping, and CPython refuses a slice key at run time (TypeError).')
    _kt, _kv = gen.lower_expr(node.index)
    _kc, _key = gen._char_to_cstr(_kt, _kv, True, True)
    _bound = []
    for _name in module_globals_bound_names(gen):
        _lit = gen._new_val('char *', gen._intern_string(gimple_ctypes._c_escape(_name)))
        _cmp = gen._rt_call('int', 'mojo_cstr_cmp', [f"{_key}", _lit])
        _bound.append((_name, gen._cmp(_cmp, '==', '0')))
    if isinstance(node.index, gimple_ctypes.StringLiteral):
        _lit_key = _as_str(getattr(node.index, 'value', ''))
        if _lit_key in [_n for _n, _ in _bound]:
            raise RuntimeError(
                'error: del globals()[' + repr(_lit_key) + '] cannot be compiled: '
                'the module global ' + _lit_key + ' is a single typed C field with no '
                'presence bit, and the compiled path cannot delete a global at run '
                'time (CPython unbinds the name).')
    # Computed before any `if` is opened: `_new_val` emits where it is called.
    for _name, _cond in _bound:
        build.if_block(gen, _cond)
        gen._rt_void('mojo_raise_not_implemented',
                     ['"del globals()[name]: deleting a module global of the compiled '
                      'module is not supported by the compiled path"'])
        build.end_block(gen)
    if module_has_overflow_dict(gen):
        _ov = gen._new_val('MojoDict *', _mg_overflow_field_ref(gen))
    else:
        _ov = '(MojoDict *)0'
    gen._emit_call('void', '', 'mojo_dict_del_item',
                   [('MojoDict *', _ov), (_kc, _key)])


def _repr_boxed_container(gen, value: str):
    """`repr()` of a container held in an `int64_t` box whose KIND is not
    statically known, as a `char *` temp.

    The box is this codegen's answer for a value with no single C type, and
    the case that produces one is a real and common one: a function whose
    `return` statements disagree (`if k: return names` / `return {x for x in
    names}`) has no container type, so `TypeLattice.join` gives it the box
    and the CALL SITE cannot know which of the three containers it will get.
    Every consumer of such a value therefore has to ask at runtime, which is
    exactly what the three `mojo_is_registered_*` registries are for — the
    same discrimination `_coerce_to_list`'s opaque-boxed-value arm and
    `_lower_Subscript`'s dispatch already do, so this is that established
    shape applied to the repr rather than a new mechanism.

    Without it the caller guessed one kind (the box's own `_actual_types`
    entry, recorded from whichever `return` happened to be seen last) and
    `_mojo_repr_list` then read a `MojoSet`'s slots as a `MojoList`'s — a
    real out-of-bounds read past the set's slot array, i.e. a SEGV rather
    than a wrong answer.

    The fallback arm keeps a genuine scalar honest: it is the ordinary
    decimal the numeric path would have produced, so this helper is a strict
    improvement for every input, never a worse answer than the code it
    replaces.
    """
    _res = gen._new_temp('char *')
    # `_ensure_local`, not `_new_val`: this helper's whole subject is a value
    # whose C type is NOT statically known, so the expression it is handed is
    # regularly declared as something that is not `int64_t` (see
    # `_boxed_word_input` below). `_new_val` casts only a bare integer
    # LITERAL, so it emits `_tN = <that var>;` with no cast, which is
    # `non-trivial conversion in 'var_decl'` under `-fgimple`'s strict
    # verifier. `_ensure_local` is the chokepoint that already answers "load
    # this into a temp of MY type, casting if its declared type differs".
    _it64 = gen._ensure_local('int64_t', value)
    bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
    bb_set = gen._new_bb(); bb_not_set = gen._new_bb()
    bb_list = gen._new_bb(); bb_not_list = gen._new_bb()
    bb_str = gen._new_bb(); bb_not_str = gen._new_bb()
    bb_after = gen._new_bb()
    isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', _it64)])
    gen._cond_goto(isd, bb_dict, bb_not_dict)
    gen._emit_label(bb_dict)
    _dp = gen._coerce_to_type('int64_t', 'MojoDict *', _it64)
    gen._rt_into(_res, '_mojo_repr_dict', [_dp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_dict)
    iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', _it64)])
    gen._cond_goto(iss, bb_set, bb_not_set)
    gen._emit_label(bb_set)
    _sp = gen._coerce_to_type('int64_t', 'MojoSet *', _it64)
    gen._rt_into(_res, '_mojo_repr_set', [_sp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_set)
    isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', _it64)])
    gen._cond_goto(isl, bb_list, bb_not_list)
    gen._emit_label(bb_list)
    _lp = gen._coerce_to_type('int64_t', 'MojoList *', _it64)
    _fn, _fargs = gen._list_repr_call(value, _lp)
    _lv = gen._call_expr('char *', _fn, _fargs)
    gen._copy(_res, _lv)
    gen._goto(bb_after)
    gen._emit_label(bb_not_list)
    ibs = gen._call_expr('int', 'mojo_boxed_is_str', [('int64_t', _it64)])
    gen._cond_goto(ibs, bb_str, bb_not_str)
    gen._emit_label(bb_str)
    _sp2 = gen._coerce_to_type('int64_t', 'char *', _it64)
    gen._copy(_res, _sp2)
    gen._goto(bb_after)
    gen._emit_label(bb_not_str)
    # Every other word: a float/bool/None box renders by its own kind, a bare
    # integer as its decimal (mojo_repr_boxed answers both).
    gen._rt_into(_res, 'mojo_repr_boxed', [_it64])
    gen._emit_label(bb_after)
    return _res


def _len_of_boxed(gen, value: str) -> str:
    """`len()` of a container or string held in an `int64_t` box, as an
    `int64_t` temp.

    The same question `_repr_boxed_container` above answers, for the same
    reason and by the same mechanism — the box is this codegen's answer for a
    value with no single C type, and one C type per parameter means a
    genuinely polymorphic parameter gets ONE of them. `def lst(x): return
    len(x)` called as both `lst([1, 2, 3])` and `lst("abcd")` declares `int64_t
    x`, and the answer then depends entirely on which kind the lowering
    commits to: `mojo_list_len` read the string's own bytes as a `MojoList`
    header and printed `7308325556857761645` where CPython prints `4`.

    That was not a value comparison anyone could have caught: it is whatever
    heap bytes follow the pointer, so it is stable per run and arbitrary
    across runs.

Order matters and is the same one `_repr_boxed_container` uses: the live
    container registries first — list, dict, set AND bytes, because
    `mojo_boxed_is_str` calls a boxed bytes value a string (it is
    pointer-shaped and is none of a list, dict, set or box) and `mojo_strlen`
    over a bytes object walks its payload for a NUL, answering a length right
    only by the accident that `MojoBytes.len` sits at `MojoList.len`'s offset
    — and then the model's own `mojo_boxed_is_str` discriminator, and
    `mojo_list_len` LAST as the unconditional fallback. That last arm is what
    keeps this a strict improvement rather than a change of behaviour for
    everything else: the previous lowering was `mojo_list_len`
    unconditionally, so every input the registries do not recognise still gets
    exactly the answer it got before.

    The boxed word is fetched with `_ensure_local`, not `_new_val`, and that
    is not a style choice — it is what makes the closure compile. This
    helper's subject is a value whose C type is NOT statically known, so the
    expression handed to it is regularly declared as something else. The
    nested-`def` local declared from `None` (which used to truncate a boxed
    pointer to `int`) is fixed at its DECLARATION now — `_gen_lifted_closure`
    gives a lifted closure the same per-function local-type pre-pass a
    top-level `def` gets — but `_ensure_local` remains the right fetch for
    every subject whose declared type is genuinely a different scalar.
    `_new_val` casts only a bare integer LITERAL, so on such a subject it
    emitted `int64_t _tN = <var>;`, and under `-fgimple`'s strict verifier
    that is `non-trivial conversion in 'var_decl'`, a hard gcc error with no
    binary at all: measured, four of them in `mojo/middle/coro.py`'s
    `_visit_call` plus one in `myinterpreter.py`'s `MojoString`, i.e.
    `fire.py build fire.py` stopped building. `_ensure_local` is the existing
    chokepoint for exactly this question — "give me this value in a temp of
    MY type, casting when its DECLARED type is a different scalar" — and it
    emits nothing extra when there is no mismatch, so every input that
    compiled before compiles the same.
    """
    _res = gen._new_temp('int64_t')
    _it64 = gen._ensure_local('int64_t', value)
    # A kind-'l'/'p'/'s' box — the tagged word of a mixed float+pointer return
    # — holds its container pointer in the box's bits. The registry dispatch
    # below only recognises a BARE container pointer, and would read the box
    # cell as a list header (`len(f(1))` on the tuple arm printed the tuple's
    # repr where CPython prints 2). `mojo_box_word` is the one unbox: it
    # answers the pointer for those kinds and the word unchanged otherwise
    # (a float box stays a box, which the registry arms decline, as they
    # should — a float has no len()).
    _it64 = gen._call_expr('int64_t', 'mojo_box_word', [('int64_t', _it64)])
    # The text of a kind-'p' string box (`mojo_box_from_str`, a tagged word that
    # holds a str) is the pointer the box carries. `mojo_str_box_word` unwraps
    # only that kind, so the string arm below measures the text itself.
    _stxt = gen._call_expr('int64_t', 'mojo_str_box_word', [('int64_t', _it64)])
    bb_dict = gen._new_bb(); bb_not_dict = gen._new_bb()
    bb_set = gen._new_bb(); bb_not_set = gen._new_bb()
    bb_list = gen._new_bb(); bb_not_list = gen._new_bb()
    bb_byt = gen._new_bb(); bb_not_byt = gen._new_bb()
    bb_str = gen._new_bb(); bb_not_str = gen._new_bb()
    bb_after = gen._new_bb()
    isd = gen._call_expr('int', 'mojo_is_registered_dict', [('int64_t', _it64)])
    gen._cond_goto(isd, bb_dict, bb_not_dict)
    gen._emit_label(bb_dict)
    _dp = gen._coerce_to_type('int64_t', 'MojoDict *', _it64)
    gen._rt_into(_res, 'mojo_dict_len', [_dp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_dict)
    iss = gen._call_expr('int', 'mojo_is_registered_set', [('int64_t', _it64)])
    gen._cond_goto(iss, bb_set, bb_not_set)
    gen._emit_label(bb_set)
    _sp = gen._coerce_to_type('int64_t', 'MojoSet *', _it64)
    gen._rt_into(_res, 'mojo_set_len', [_sp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_set)
    isl = gen._call_expr('int', 'mojo_is_registered_list', [('int64_t', _it64)])
    gen._cond_goto(isl, bb_list, bb_not_list)
    gen._emit_label(bb_list)
    _lp = gen._coerce_to_type('int64_t', 'MojoList *', _it64)
    gen._rt_into(_res, 'mojo_list_len', [_lp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_list)
    isb = gen._call_expr('int', 'mojo_is_registered_bytes', [('int64_t', _it64)])
    gen._cond_goto(isb, bb_byt, bb_not_byt)
    gen._emit_label(bb_byt)
    _bp = gen._coerce_to_type('int64_t', 'MojoBytes *', _it64)
    gen._rt_into(_res, 'mojo_bytes_len', [_bp])
    gen._goto(bb_after)
    gen._emit_label(bb_not_byt)
    # `mojo_word_is_text` accepts a kind-'p' str box as well as a bare
    # registered word; `mojo_boxed_is_str` rejects every box on purpose (so a
    # float box is not read as text). The text pointer of a str box is its
    # payload, which `mojo_str_box_word` returns (and the word unchanged for
    # anything else).
    ibs = gen._call_expr('int', 'mojo_word_is_text', [('int64_t', _it64)])
    gen._cond_goto(ibs, bb_str, bb_not_str)
    gen._emit_label(bb_str)
    _sp2 = gen._coerce_to_type('int64_t', 'char *', _stxt)
    gen._rt_into(_res, 'mojo_strlen', [_sp2])
    gen._goto(bb_after)
    gen._emit_label(bb_not_str)
    # An INSTANCE of a compiled class: `len(obj)` is the object's own
    # `__len__` (`mojo_len_word`'s struct-word arm), not `mojo_list_len` over
    # a struct pointer — which read the object's first field as a list length
    # (classes/23's `for obj in [b, Word("xy"), Empty()]: total += len(obj)`
    # summed a header word). Every other unrecognised value asks the runtime
    # by kind below (the final arm).
    _its = gen._call_expr('int', 'mojo_is_struct_instance', [('int64_t', _it64)])
    bb_ins = gen._new_bb(); bb_not_ins = gen._new_bb()
    gen._cond_goto(_its, bb_ins, bb_not_ins)
    gen._emit_label(bb_ins)
    gen._rt_into(_res, 'mojo_len_word', [_it64])
    gen._goto(bb_after)
    gen._emit_label(bb_not_ins)
    # Every other unrecognised word: the runtime's kind-aware answer, the
    # same call the dyn-word arm of `_lower_builtin_len` makes. The old
    # final `mojo_list_len` read a list header out of whatever the word
    # addressed -- a SIGSEGV on an unregistered int, a garbage length on a
    # type handle (`len(type(5))`), a boxed container's payload missed --
    # where CPython raises `object of type 'int' has no len()`. No kind
    # this chain recognises reaches the arm (each returned above), and
    # `mojo_len_word` re-asks the same registries plus the box and range
    # kinds, then raises CPython's TypeError for the rest.
    gen._rt_into(_res, 'mojo_len_word', [_it64])
    gen._emit_label(bb_after)
    return _res


def _is_may_hold_str_param(gen, node) -> bool:
    """Is `node` an expression that may hold a STRING in an `int64_t`?

    Two shapes, both carrying the one property the runtime discriminator
    `mojo_cstr_or_int_str` can be safely applied to — a `char *` was really
    observed at one of this value's call sites, so a string is possible:

      * an `IdentExpr` naming a PARAMETER of the enclosing function that Pass
        1.3d left at the `int64_t` default because its call sites disagreed
        (or a local that one of those parameters was assigned to — the same
        property, propagated by `module_gen.py`'s alias/return fixed point);
      * a `CallExpr` to a function whose RETURN value may hold a string.

    The answer must be "yes" only for those: the discriminator asks "is this
    int64_t a boxed `char *`?", which is unsound for a plain integer because
    `[2^31, 2^47)` is pointer-shaped — so `print(2**40)` would hand a bare
    integer to strlen and trade a SIGSEGV for a worse failure. That bound is
    what the set in `_int64_may_hold_str` exists to enforce.

    Keyed by `current_func_name` for the same reason `_container_param_kinds`
    is: a forwarding chain's second hop is a different slot with the same
    shape, so the name alone would be wrong for both."""
    _names = getattr(gen, '_int64_may_hold_str', {})
    if isinstance(node, IdentExpr):
        _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
        _in = _names.get(_cf)
        return bool(_in) and _as_str(node.name) in _in
    if isinstance(node, CallExpr) and isinstance(node.func, IdentExpr):
        _rets = getattr(gen, '_ret_may_hold_str', None)
        return bool(_rets) and _as_str(node.func.name) in _rets
    return False


def _is_may_hold_float_param(gen, node) -> bool:
    """Is `node` a PARAMETER of the enclosing function that may hold a float
    in an `int64_t` — one whose call sites observed a `double` beside an
    integer (`_int64_may_hold_float`, recorded by Pass 1.3d)?

    Only the name form is answered. Every call site that passes a `double` to
    such a slot passes a box (`_box_float_call_args`), so the slot's word is a
    box address or a plain integer, and `mojo_repr_boxed` tells them apart."""
    if isinstance(node, IdentExpr):
        # Key test first, then the set: `.get(_cf)` of a miss is the boxed None
        # word on the self-hosted path, which is truthy and answered `True` for
        # every parameter of every function (`a + 1` lowered to nothing).
        _names = _as_dict(gen._int64_may_hold_float)
        _cf = _as_str(getattr(gen, 'current_func_name', '') or '')
        if _cf not in _names:
            return False
        _in = _as_set(_names[_cf])
        # typed view: `node` is an untyped handle, so `node.name` was a dynamic getattr word
        # and the set membership never matched the recorded `_as_str` spelling
        # (funcs_27: `total(start, ...)` lowered its float-possible `start` as an int).
        _id_n: IdentExpr = _as_ident_node(node)
        return _as_str(_id_n.name) in _in
    return False


def _unbox_float_param_operand(gen, node, ctype: str, val: str) -> tuple[str, str]:
    """A VALUE read of a float-possible parameter used as an operand: the
    word may be a float box, so an operator sees `mojo_box_int` of it. For a
    double box that is the truncated integer (the answer every operator gave
    before the box existed, so no operation is made worse); for an integer it
    is the word itself.

    Only the operand positions of a binary operator come through here.
    `print` keeps the raw word (it asks `mojo_repr_boxed`), and a call
    argument keeps it so a forwarded float still reaches its callee as a box.
    Reading the box as a double is the next step, not this one."""
    if gimple_ctypes.TypeLattice.is_word(ctype) and _is_may_hold_float_param(gen, node):
        return 'int64_t', gen._call_expr('int64_t', 'mojo_box_int', [('int64_t', val)])
    return ctype, val


# The operators whose answer is a double when an operand is one. `+`, `-` and
# `*` select at run time between the integer answer and the double one. `/` is
# separate (`_FLOAT_DIV_OP`): Python's true division is a float whatever the
# operands are, so it has no integer answer to select, and it never reaches
# the integer `/` that traps on a zero divisor. `//` and `%` are left out on
# purpose: their integer forms can trap and their double forms are not C's
# `/`/`%`, so they keep the truncating answer until they get their own arm.
_FLOAT_ARITH_OPS = ('+', '-', '*', '//', '%')
_FLOAT_DIV_OP = '/'
_FLOAT_PARAM_OPS = _FLOAT_ARITH_OPS + (_FLOAT_DIV_OP,)

# The C types an operand of `_float_param_arith` may have: an integer (the
# parameter's word, or a plain int) or a double (a float literal or a double
# expression beside the parameter).
_FLOAT_ARITH_OPERAND_TYPES = ('int', 'int64_t', 'double')


def _is_float_param_op(op: str) -> bool:
    """`op in _FLOAT_PARAM_OPS` as plain comparisons: `in` on a module-level tuple of
    strings is an address compare in the self-hosted compiler, so no operator was ever
    a float-param operator there and `total(start, *nums)` lowered `s += n` as an
    integer add (funcs_27: no `mojo_float_arith_select`)."""
    return (op == '+' or op == '-' or op == '*' or op == '//' or op == '%'
            or op == '/')


def _is_float_arith_operand_type(t: str) -> bool:
    """`t in _FLOAT_ARITH_OPERAND_TYPES`, same reason as `_is_float_param_op`."""
    return t == 'int' or t == 'int64_t' or t == 'double'


def _float_param_arith_applies(gen, op: str, lnode, lt: str, rnode, rt: str) -> bool:
    """Is `lnode op rnode` an arithmetic operation on a float-possible
    parameter, so `_float_param_arith` must answer it? The other operand may be
    an integer (the answer is the integer or the double one, by the box) or a
    double (the answer is always a double)."""
    if not _is_float_param_op(op):
        return False
    if not _is_float_arith_operand_type(lt) or not _is_float_arith_operand_type(rt):
        return False
    return _is_may_hold_float_param(gen, lnode) or _is_may_hold_float_param(gen, rnode)


def _float_operand_as_double(gen, ctype: str, val: str, maybe_box: bool) -> str:
    """An operand of a float-aware arithmetic operator, as a C double. A word
    that may be a float box (`maybe_box`) is read with `mojo_box_double` (a
    double box's double, or a plain integer promoted); a `double` operand is
    already one; any other integer is converted."""
    if maybe_box:
        return _as_str(gen._call_expr('double', 'mojo_box_double', [('int64_t', val)]))
    if gimple_ctypes.TypeLattice.is_double(ctype):
        return _as_str(val)
    # Operands are bare names: a parenthesised operand is `expected expression
    # before '(' token` inside a `__GIMPLE` function.
    return _as_str(gen._cast('double', _as_str(val)))


def _float_param_arith(gen, op: str, lnode, lt: str, lv: str, rnode, rt: str, rv: str) -> str:
    """`lnode op rnode` where an operand is a float-possible parameter: each operand's
    "may be a float box" answer comes from the AST node (`_is_may_hold_float_param`).
    The tagged-generator-word arm, which has no parameter to name, calls
    `_float_param_arith_flags` with its own answers. Two positional functions, not one
    with keyword-only defaults: the self-hosted compiler did not apply the defaults, so
    every plain call read as "neither operand may be a box" and never boxed."""
    _lp = _is_may_hold_float_param(gen, lnode)
    _rp = _is_may_hold_float_param(gen, rnode)
    # A READ-side BOX decides the answer's kind exactly as a float-possible
    # parameter does: `n` read out of a kind-mixed list is an integer VALUE or
    # a double box, and the raw-word int arm added the box's ADDRESS
    # (`total(0, 1, 2, 3)` printed a pointer for its sum, funcs/27). A boxed
    # CONTAINER word is excluded -- it is not arithmetic -- the same exclusion
    # `_kind_arith_operand` makes, and a read of a mixed struct field holds an
    # int or the None box only.
    if _is_float_param_op(op):
        if (not _lp and gen._word_may_be_box(lv)
                and not gen._word_is_boxed_container(lv)
                and not gen._word_is_mixed_field(lv)):
            _lp = True
        if (not _rp and gen._word_may_be_box(rv)
                and not gen._word_is_boxed_container(rv)
                and not gen._word_is_mixed_field(rv)):
            _rp = True
    return _float_param_arith_flags(gen, op, lnode, lt, lv, rnode, rt, rv, _lp, _rp)


def _float_param_arith_flags(gen, op: str, lnode, lt: str, lv: str, rnode, rt: str, rv: str,
                             lp: bool, rp: bool) -> str:
    """`lnode op rnode` where an operand is a float-possible parameter.

    `lp` / `rp` say whether that operand's word may be a float box (from the AST node,
    or, for the tagged-generator-word arm, from the temp's own kind tracking since
    there is no parameter to name).

    Beside an INTEGER the answer is the integer one every operator gave before
    the box existed, or a double box holding the DOUBLE answer when either
    operand is a double box (`f(2.5)` → `x * 2` is 5.0, `f(1)` → `x * 2` is 2).
    Which of the two is the answer is a runtime fact, so both are computed and
    `mojo_float_arith_select` picks. The raw words go to it, not the unboxed
    operands, because the unboxing is what destroys the box.

    Beside a DOUBLE (`x * 2.5`) the answer is a double whatever the parameter
    holds, so it is boxed outright. Nothing traps on this path.

    `/` is always a double (Python's true division), so it is boxed outright
    whatever the other operand is, and its double is computed by
    `mojo_div_double`: gcc -fgimple ICEs on an inline double `/`, and that
    helper raises ZeroDivisionError on a zero divisor. No integer answer is
    computed, so the integer divide never runs."""
    dl = _float_operand_as_double(gen, lt, lv, lp)
    dr = _float_operand_as_double(gen, rt, rv, rp)
    if op == _FLOAT_DIV_OP:
        dres = gen._call_expr('double', 'mojo_div_double',
                              [('double', _as_str(dl)), ('double', _as_str(dr))])
        return gen._call_expr('int64_t', 'mojo_box_from_double', [('double', _as_str(dres))])
    if op == '//' or op == '%':
        # `mojo_div_double` for the quotient (gcc -fgimple ICEs on an inline
        # double `/`, and it raises ZeroDivisionError on a zero divisor), then
        # one operation per statement so every operand is a bare name.
        dq = gen._call_expr('double', 'mojo_div_double',
                            [('double', _as_str(dl)), ('double', _as_str(dr))])
        dfl = gen._call_expr('double', 'floor', [('double', _as_str(dq))])
        if op == '//':
            dres = dfl
        else:
            dprod = gen._binop('double', _as_str(dr), '*', _as_str(dfl))
            dres = gen._binop('double', _as_str(dl), '-', _as_str(dprod))
    else:
        dres = gen._binop('double', _as_str(dl), op, _as_str(dr))
    if gimple_ctypes.TypeLattice.is_double(lt) or gimple_ctypes.TypeLattice.is_double(rt):
        return gen._call_expr('int64_t', 'mojo_box_from_double', [('double', _as_str(dres))])
    # The integer answer reads a maybe-box operand as its integer
    # (`mojo_box_int`), exactly as `_unbox_float_param_operand` does.
    # Both operands of the integer answer must have the SAME C type: a bare
    # literal beside an int64_t word (`a[0] * 2` on a tagged word, a literal
    # right operand) is a GIMPLE "type mismatch in binary expression", so a
    # non-word operand is materialised as an int64_t temp first.
    ilv = (gen._call_expr('int64_t', 'mojo_box_int', [('int64_t', lv)])
           if lp else (lv if gimple_ctypes.TypeLattice.is_word(lt)
                       else gen._to_int64(lt, lv)))
    irv = (gen._call_expr('int64_t', 'mojo_box_int', [('int64_t', rv)])
           if rp else (rv if gimple_ctypes.TypeLattice.is_word(rt)
                       else gen._to_int64(rt, rv)))
    if op == '//':
        ires = gen._rt_call('int64_t', '__mojo_floordiv', [_as_str(ilv), _as_str(irv)])
    else:
        ires = gen._binop('int64_t', _as_str(ilv), op, _as_str(irv))
    return gen._call_expr('int64_t', 'mojo_float_arith_select', [
        ('int64_t', _as_str(lv) if lp else '0'),
        ('int64_t', _as_str(rv) if rp else '0'),
        ('int64_t', _as_str(ires)),
        ('double', _as_str(dres)),
    ])


def _is_float_param_arith(gen, node) -> bool:
    """Is `node` an arithmetic result that `_float_param_arith` may have made a
    double box? Such a value is printed through `mojo_repr_boxed`, which asks
    the box and so prints `5.0` for a double box and `2` for the plain integer.
    Only the direct operand form is answered: a result bound to a name first
    (`y = x * 2`) loses the answer, as a float-possible parameter's copy does."""
    if isinstance(node, gimple_ctypes.BinaryOp) and _is_float_param_op(node.op):
        return (_is_may_hold_float_param(gen, node.left)
                or _is_may_hold_float_param(gen, node.right))
    return False


def float_ret_word_param(ret_type, param_ctype) -> bool:
    """ONE predicate for the float/word boundary contract, asked from BOTH
    sides so the two cannot drift.

    A function whose C return type keeps a raw `double` (`/` and the other
    true-division / float ops make it one whatever the evidence says) while
    an unannotated parameter stays an `int64_t` word is on this contract:
    the word ABI carries a float as its box, so the word a call hands such a
    parameter is a double BOX, and the callee-side mark
    (`emit_funcs._mark_float_ret_word_param`) makes every body read dispatch
    on the box (`mojo_box_double`). The caller-side half is
    `_box_float_call_args`: a `double` argument must travel as that box
    (`mojo_box_from_double`), because a direct call that cast it straight to
    the word slot truncated it to the integer its bits happen to name --
    `sorted(xs, key=neg)` over `[0.9, 0.1, 0.5]` with
    `def neg(x): return -x * 1.0` keyed every element on `(int64_t)0.9 == 0`
    and returned the input order, min and max alike.

    An annotated `float` parameter answers False: its ctype is `double`, not
    a word, and the call passes the raw double the signature keeps. A plain
    integer argument is not this predicate's business -- the box reader
    promotes it, and the unboxed word already is the value."""
    return (gimple_ctypes.TypeLattice.is_double(_as_str(ret_type) or '')
            and gimple_ctypes.TypeLattice.is_word(_as_str(param_ctype) or ''))


def _float_ret_word_param_boxing(gen, callee: str) -> tuple:
    """(`callee`'s C return type, its positional parameter ctypes) when the
    return is a raw `double` -- the parameters `float_ret_word_param` marks --
    and `('', [])` when it is not, or this compile has no signature on record.

    Read from the two tables the emission itself fills (`func_return_types` /
    `func_param_types`, keyed by the callee's name): a definition commits its
    return type to `func_return_types` under its own name, so a call site
    lowered after the definition asks the SAME question the callee-side mark
    answered while emitting it. A synthesized call the evidence walk never
    sees (`sorted(xs, key=neg)`) has no `_int64_may_hold_float` row -- that
    table is filled from OBSERVED call sites -- and this is the caller-side
    answer for it. Presence tests then indexed reads, never
    `.get(...) + is None`: a `.get` miss on the self-hosted path is a truthy
    box."""
    _cbare = _as_str(callee)
    _rets = _as_dict(getattr(gen, 'func_return_types', None) or {})
    if _cbare not in _rets:
        return '', []
    _ret = _as_str(_rets[_cbare])
    if not gimple_ctypes.TypeLattice.is_double(_ret):
        return '', []
    _pts = _as_dict(getattr(gen, 'func_param_types', None) or {})
    if _cbare not in _pts:
        return _ret, []
    return _ret, _as_list(_pts[_cbare])


def _box_float_call_args(gen, callee: str, arg_pairs: list,
                         pnames: list = None, ret_type=None,
                         param_ctypes=None) -> list:
    """Box each `double` argument bound for a parameter that takes a float as
    a BOX, so the int64_t slot receives the box rather than the float's bits
    truncated to the integer they happen to name (`f(2.5)` printed `2`).

    TWO rows put a parameter here, and a `double` argument boxes for either:

    * `_int64_may_hold_float` (`callee`'s call sites OBSERVED a double beside
      an integer, so the slot holds a float at one site and an int at another);
    * the float/word boundary contract (`float_ret_word_param`): the callee's
      C return is a raw `double` and the parameter is its unannotated word --
      the callee-side mark already promises the body reads that word box-aware,
      so a synthesized call the evidence walk never sees (`sorted(xs, key=neg)`)
      must honour the same promise instead of truncating.

    `arg_pairs` is POSITIONAL and already padded to the callee's arity, so
    position `i` is parameter `_func_param_names[callee][i]` and the contract
    row's ctype is `func_param_types[callee][i]`. Every other pair
    passes through unchanged, and a callee with neither row returns the list
    as it came in.

    `pnames` overrides the name lookup for a callee with NO
    `_func_param_names` row -- a lifted closure, whose nested `def` is in no
    function table (`emit_calls._box_lifted_closure_call_args` passes
    `_closure_param_names(ci)`); the same override `_box_param_call_args`
    takes for the same reason.

    `ret_type` / `param_ctypes` override the contract's TWO table lookups
    with the CALL's own resolved signature, where the caller has it (the two
    sites that lower a named call both do). For an OVERLOAD SET the
    name-keyed tables answer the canonical / last-overload definition, which
    is not necessarily the one this call resolved to -- and boxing a double
    for a parameter the RESOLVED definition spells `double` would hand it a
    box word C then converts to the address's decimal, silent garbage where
    the plain call passed the raw double correctly. A caller without the
    record (a lifted closure, a generator start -- names unique to one
    definition) keeps the table answer.

    Every temp this pass builds is recorded in `gen._float_boxed_call_vals`:
    the param boxer runs right after this one at every entry point (the
    pairing is FLOAT FIRST), and a may-hold-float slot that a bool/None
    literal ALSO tagged would otherwise have its box re-boxed by
    `_box_param_call_args` -- `box_word_value`'s never-re-box guard reads a
    word fact the `_rt_call` temp carries neither of, and its int-word arm
    emits `mojo_box_int` of a 'd' box, which answers the truncated integer
    (the top-level `g(1.5); g(True)` printing `1`; the closure path dodged
    it by yielding the may-hold-float row to the tagged evidence, the free-
    function and generator-start paths pair the boxers unconditionally).
    The record is cleared at the head of EVERY call, so it only ever holds
    the call being lowered."""
    _fb = getattr(gen, '_float_boxed_call_vals', None)
    if _fb is None:
        _fb = set()
        gen._float_boxed_call_vals = _fb
    else:
        _fb.clear()
    _callee = _as_str(callee)
    _all_names = _as_dict(gen._int64_may_hold_float)
    _frw_ret, _frw_cts = _float_ret_word_param_boxing(gen, _callee)
    if ret_type is not None:
        _frw_ret = _as_str(ret_type)
    if param_ctypes is not None and len(param_ctypes) > 0:
        _frw_cts = []
        for _pc in param_ctypes:
            _frw_cts.append(_as_str(_pc))
    if _callee not in _all_names and not _frw_cts:
        return arg_pairs
    _names = _as_set(_all_names[_callee]) if _callee in _all_names else set()
    _pnames = (pnames if pnames is not None
               else getattr(gen, '_func_param_names', {}).get(_callee) or [])
    out = []
    for _i, (_at, _av) in enumerate(arg_pairs):
        _pn = _as_str(_pnames[_i]) if _i < len(_pnames) else None
        _may_hold_float = _pn is not None and _pn in _names
        _contract = (_i < len(_frw_cts)
                     and float_ret_word_param(_frw_ret, _frw_cts[_i]))
        if (_may_hold_float or _contract) \
                and gimple_ctypes.TypeLattice.is_double(_as_str(_at)):
            _bv = gen._rt_call('int64_t', 'mojo_box_from_double', [_as_str(_av)])
            _fb.add(_bv)
            out.append(('int64_t', _bv))
        else:
            out.append((_at, _av))
    return out


def attr_dispatch_boxes_floats(gen) -> bool:
    """Does this unit's attribute dispatch carry a float field as a box?

    `_mojo_dispatch_getattr`/`_setattr` move one int64_t word, and `(int64_t)obj->w` made
    1.5 a 1. A Python module compiled alone is where that word crosses files: its importers
    read the fields of a class whose layout only its own compile knows. Both ends ask here,
    and `mojo_box_double` reads a plain integer word as its value, so an end that does not
    box is still read correctly. A whole-closure compile and a Mojo module keep the cast."""
    return (not gen.do_imports
            and _as_str(getattr(gen, '_current_filename', '') or '').endswith('.py'))


def dispatch_read_as(gen, ctype: str, raw: str) -> str:
    """The word `raw` that `_mojo_dispatch_getattr` returned, as a `ctype`."""
    if gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return gen._cast(ctype, raw)
    if gimple_ctypes.TypeLattice.is_double(ctype) and attr_dispatch_boxes_floats(gen):
        return gen._rt_call('double', 'mojo_box_double', [raw])
    t = gen._new_temp(ctype)
    gen._cast_into(f"{t}", ctype, raw)
    return t


def dispatch_store_word(gen, member: str, vtype: str, v: str) -> str:
    """The word that carries `v` to `_mojo_dispatch_setattr` for attribute `member`.

    A float is boxed only for a name some class proves to be a float field: any other
    slot of that name is a plain word, whose readers do not expect a box."""
    if (gimple_ctypes.TypeLattice.is_double(vtype) and attr_dispatch_boxes_floats(gen)
            and _cross_module.float_member(member)):
        return gen._rt_call('int64_t', 'mojo_box_from_double', [v])
    v64 = gen._new_temp('int64_t')
    gen._safe_coerce_emit(vtype, 'int64_t', v, v64)
    return v64


def _keep_tagged_arg(gen, csym: str, index: int, aval: str) -> bool:
    """Does a may-box argument keep its box through `_emit_call`?

    Yes when the callee's parameter is the tagged word. When the callee is not
    known, yes for the caller's OWN `= None` parameter passed on unchanged
    (`def outer(x=None): return inner(x)`): that parameter is the tagged word
    here, and forwarding it to a function with the same default is the common
    case. No otherwise, so a `dict.get` miss handed to a plain pointer slot
    still becomes NULL."""
    _t = _callee_param_is_tagged(gen, csym, index)
    if _t == 1:
        return True
    if _t == 0:
        return False
    # Only a parameter DECLARED `= None`: `_cur_default_none_params` also holds the
    # parameters a call site's bool/None LITERAL tagged, and forwarding one of
    # those (`def _listdir(dirname, dironly): ... _iterdir(dirname, dironly)`,
    # `_listdir(p, False)`) to a generator or other plain-word slot must unbox it.
    _fn = gen._current_func_node
    if _fn is None or aval not in gen._cur_default_none_params:
        return False
    return param_default_is_none(_fn, aval)


def _callee_param_is_tagged(gen, csym: str, index: int) -> int:
    """Is positional parameter `index` of the free function emitted as `csym` the
    tagged word (`def f(x=None)`, `infra_infer.param_boxed_names`)?

    1 yes, 0 no, -1 not known: the callee's definition has not been seen by this
    compile yet (an import cycle compiles the importer first, and the tables are
    built from the functions a compile has seen).

    A call that reaches `_emit_call` without passing `_box_param_call_args`
    (`mod.f(x)` through a module attribute, a call through a wrapper) cannot say
    so itself, and `_emit_call`'s `mojo_unbox_plain` would turn the None box it
    forwards into the integer 0."""
    _bare = gen._csym_bare.get(csym)
    if _bare is None:
        return -1
    _names_row = getattr(gen, '_param_box_names', {}).get(_bare)
    _none_row = (getattr(gen, '_param_none_test_names', None) or {}).get(_bare)
    _pn = getattr(gen, '_func_param_names', {}).get(_bare)
    if _pn is None or (_names_row is None and _none_row is None):
        return -1
    _names = set(_names_row or ())
    _none_names = set(_none_row or ())
    if index < 0 or index >= len(_pn):
        return 0
    if (_as_str(_pn[index]) in _names
            or _as_str(_pn[index]) in _none_names):
        return 1
    # A BIGINT-receiving parameter (`_pv_collect_bigint`) keeps its box too:
    # the word IS an 'I' box at run time, and `mojo_unbox_plain` on it is the
    # low 64 bits of the value — forwarding `cmp2(a, 5)` inside
    # `def fwd(a): return cmp2(a, 5)` truncated its argument to 0 before
    # cmp2 ever saw it. The callee reads the slot as may-be-box, and a plain
    # word argument (kept verbatim here as well) is answered correctly by
    # every reader that asks `mojo_is_boxed`, so no call-site boxing is
    # needed for this class.
    _bt = _as_dict(getattr(gen, '_pv_param_bigint_obs', None) or {})
    if param_value_key(_bare, _as_str(_pn[index])) in _bt:
        return 1
    return 0


def _preserve_tagged_arg_vals(gen, arg_pairs: list, into: set = None) -> None:
    """Record every already-tagged word among `arg_pairs` in
    `gen._tagged_call_arg_vals` (or `into`), so `_emit_call` keeps its box.

    A spread expansion (the vararg binder /
    `_expand_sole_spread_into_fixed_slots`) puts tagged words in slots
    with no aligned AST node; the early returns below used to reset the
    tagged set and lose them, so `_emit_call` unboxed the slot back to
    the bare word (`calc.show3(*args)` printed `0|0|1` for a tagged
    method parameter whose free-function twin printed the boxes)."""
    for _ap in arg_pairs:
        _av = _as_str(_ap[1])
        if gen._word_is_tagged(_av):
            (gen._tagged_call_arg_vals if into is None else into).add(_av)


def _box_param_call_args(gen, callee: str, arg_pairs: list,
                         arg_nodes: list = None,
                         kwargs: list = None,
                         pnames: list = None,
                         boxed_names: set = None,
                         boxed_defaults: dict = None,
                         slot_ctypes: list = None) -> list:
    """Box each argument bound for a PARAMETER whose annotation its body
    contradicts (`infra_infer.param_boxed_names`), so the `int64_t` slot
    receives a tagged word that still says what kind the value is.

    Positional, like `_box_float_call_args`: after the call's own padding,
    slot `i` is the callee parameter `_func_param_names[callee][i]`. The
    per-kind boxing is `box_word_value`, the same function a store into a
    box-holding local uses, so the callee cannot see one spelling from a
    local and another from a call. A callee with no boxed parameter returns
    the pairs unchanged, and a pair with no aligned AST node (a synthesized
    default or a spread expansion) is left alone rather than boxed blind.

    `boxed_names`/`boxed_defaults` are the same two facts for a callee whose
    entries the module-level tables cannot hold under `callee`: a lowered
    generator's `_param_box_names` row is keyed by its `__mgco_<g>_body`
    (whose only parameter is the frame handle), so the construction site
    computes them from the ORIGINAL `FunctionDef` and passes them here
    (`emit_calls._box_generator_start_args`)."""
    gen._tagged_call_arg_vals = set()
    # A `*` spread of a list/tuple display was lowered as its elements, so the pairs line up with
    # the ELEMENT nodes, not with the one spread node.
    if arg_nodes:
        arg_nodes = expand_static_star_call_args(arg_nodes)
    # CONSUME the float boxer's record (see `_box_float_call_args`): snapshot
    # into a local and clear the gen set, so this call's never-re-box skip
    # reads exactly its own floats, and a later param-boxer-only site (a
    # method or ctor call pairs no float boxer) can never match a stale
    # name -- `temp_counter` restarts at 0 in every function, so temp names
    # repeat across functions (`_reset_func` resets the set too; this is the
    # per-pairing half of the same guarantee).
    _fb = getattr(gen, '_float_boxed_call_vals', None)
    _float_boxed: set = set(_fb) if _fb else set()
    if _fb is not None:
        _fb.clear()
    # The tags this call's arguments keep, collected LOCALLY and merged into
    # `gen._tagged_call_arg_vals` only once every argument is boxed. Boxing an
    # argument can emit a runtime call (`mojo_box_from_bool` for a `False`
    # literal), and `_emit_call` consumes and RESETS that shared set at its
    # start: a tag recorded for an earlier argument was dropped, so the earlier
    # argument's box was unboxed at the call (`g(x, False)` forwarding a tagged
    # `x` printed `1`).
    _kept_tags: set = set()
    # The pointer-view identity helpers (`_as_str(e: object) -> str` & co.) exist to put a
    # STATIC type on a value without changing it. Their `e` parameter reads as box-holding
    # (the body returns it as `str` against an `object` annotation), so a call with an
    # argument that is already a `char *` boxed it with `mojo_box_from_str`, and the helper
    # handed back the BOX pointer where the text was meant: `_as_str(list_ptr) in d` then
    # missed a key that was present (a `for w in words` read `mojo_list_get_boxed_tagged`
    # instead of `mojo_list_get_str`).
    if _is_pointer_view_helper(_as_str(callee)):
        return arg_pairs
    _names = set((boxed_names if boxed_names is not None
                  else getattr(gen, '_param_box_names', {}).get(_as_str(callee)))
                 or ())
    # Parameters whose `None` word is the shared None box even though no
    # other fact boxes them (`infra_infer.param_none_box_names`: imported
    # unannotated parameters not used as a reference). They only convert a
    # literal None and keep an already-boxed word; every other argument is
    # passed through unchanged so an unknown-kind body sees the same word.
    _none_box_names = set(
        (getattr(gen, '_param_none_test_names', None) or {}).get(
            _as_str(callee)) or ())
    # A parameter with a `= None` default is tagged by its DEFAULT (param_default_none_names),
    # not always by a call's argument, so an omitted argument must pad its None box even
    # when no call passes a value the callee boxes (`pick(1)` with `second=None`).
    _dflt_map = (boxed_defaults if boxed_defaults is not None else
                 (getattr(gen, '_param_box_defaults', None) or {}).get(
                     _as_str(callee)))
    _dflt_boxed = set(_dflt_map or ())
    if _dflt_boxed:
        _names = _names | _dflt_boxed
    if not _names and not _none_box_names:
        return arg_pairs
    _pnames = (pnames if pnames is not None
               else getattr(gen, '_func_param_names', {}).get(_as_str(callee)) or [])
    _vs = gen._func_vararg_slot.get(_as_str(callee))
    # A VARIADIC callee's name list has the `*args`/`**kwargs` entries removed,
    # so it is one short from the `*args` slot on and every later parameter
    # answers the wrong name — `def configure(name, retries=3, *extra,
    # verbose=False, **options)` had `verbose`'s slot answered None, so its
    # padded `False` was never boxed and the callee printed the integer 0
    # (params/30). Re-index by C slot with the pack's own (nameless) slot.
    if _vs is not None and _pnames:
        _slot_names = []
        for _sj in range(len(_pnames) + 1):
            if _sj == _vs:
                _slot_names.append(None)
            elif _sj < len(_pnames) + (0 if _sj < _vs else 1):
                _slot_names.append(_as_str(_pnames[_sj if _sj < _vs else _sj - 1]))
            else:
                _slot_names.append(None)
        _pnames = _slot_names
    # Positional alignment is the precondition for choosing a parameter by
    # index. A spread has no one node per slot, so it is left alone rather
    # than boxing the wrong argument; a keyword argument is placed at its
    # parameter's slot by NAME below, which is the same table the call's own
    # padding used.
    if arg_nodes is None or len(arg_nodes) > len(arg_pairs):
        _preserve_tagged_arg_vals(gen, arg_pairs)
        return arg_pairs
    for _a in arg_nodes:
        if isinstance(_a, gimple_ctypes.UnaryOp) \
                and _as_str(_a.op) in ('*', '**'):
            # A spread's elements are not one-per-slot, so a callee whose pack
            # slot this compile cannot locate leaves the alignment unknown.
            # With `_func_vararg_slot` known the slots BEFORE the pack are
            # still exactly the leading positional arguments, so they can be
            # boxed — the pack's own slot and everything after it are handled
            # below by skipping the spread pairs (`params/30`'s
            # `configure("g", *[9, 8], **{"x": 1})` padded a bare 0 for
            # `verbose` and printed the integer).
            if _vs is None:
                _preserve_tagged_arg_vals(gen, arg_pairs)
                return arg_pairs
    _by_slot: dict = {}
    for _i in range(len(arg_nodes)):
        # Past the `*args` pack's slot a positional argument is an ELEMENT of
        # the pack, not a parameter's value: mapping it to a slot boxed the
        # wrong parameter (params/30's `configure("c", 1, 2, 3, ...)` mapped
        # the pack element 3 onto `verbose`'s slot). A spread node itself is
        # not a value for a slot either.
        if _vs is not None and _i >= _vs:
            break
        _an = arg_nodes[_i]
        if isinstance(_an, gimple_ctypes.UnaryOp) and _as_str(_an.op) in ('*', '**'):
            continue
        _by_slot[_i] = _an
    for _kw in (kwargs or []):
        _kn = _as_str(_kw[0])
        _kv = _kw[1]
        if isinstance(_kv, gimple_ctypes.UnaryOp) \
                and _as_str(_kv.op) == '**':
            _preserve_tagged_arg_vals(gen, arg_pairs)
            return arg_pairs
        _ki = -1
        for _j in range(len(_pnames)):
            if _as_str(_pnames[_j]) == _kn:
                _ki = _j
                break
        if _ki < 0:
            # A keyword that names no parameter is collected into the callee's
            # `**kwargs` dict, so it is not a positional binding at all:
            # bailing out here left every OTHER keyword of the same call
            # unboxed — `configure("f", verbose=False, z=[])` (params/30)
            # passed the bare `0` for `verbose` and printed the integer.
            if gen._func_kwargs_slot.get(_as_str(callee)) is not None:
                continue
            _preserve_tagged_arg_vals(gen, arg_pairs)
            return arg_pairs
        _by_slot[_ki] = _kv
    out = []
    for _i, _ap in enumerate(arg_pairs):
        _at = _as_str(_ap[0])
        _av = _as_str(_ap[1])
        _pn = _as_str(_pnames[_i]) if _i < len(_pnames) else None
        # A box only fits a slot DECLARED the plain word. `slot_ctypes` is the
        # callee's registered signature for a path whose declaration may differ
        # from this table's answer -- a C++-path generator's `_start` types its
        # parameters from the cpp unit (`bool topdown`, `char * d`), while
        # `param_boxed_names` (which sees the source body) may still flag the
        # parameter. Handing such a slot a box is a pointer where a `_Bool` is
        # read: `g("r", False)` compiled the flag as
        # `mojo_box_from_bool(0)` and `if topdown:` answered True, so a
        # `topdown=False` walk yielded its entries in the wrong order.
        if (slot_ctypes is not None and _i < len(slot_ctypes)
                and _as_str(slot_ctypes[_i])
                and not gimple_ctypes.TypeLattice.is_word(slot_ctypes[_i])):
            out.append((_at, _av))
            continue
        _full_boxed = (_pn is not None and _pn in _names)
        _none_only = ((not _full_boxed) and _pn is not None
                      and _pn in _none_box_names)
        if not _full_boxed and not _none_only:
            out.append((_at, _av))
            continue
        # Membership, not `.get(_i)` + `is None`: a miss is the erased word in the compiled compiler,
        # which `is None` never matches, so an OMITTED argument was treated as an explicit one and
        # its `= None` default was never boxed (classes/07: one `mojo_box_none()` fewer per call).
        _omitted = _i not in _by_slot
        _node = _by_slot[_i] if not _omitted else None
        _is_none_lit = (_node is not None) and bool(gen._is_none_literal(_node))
        if _none_only:
            if _omitted:
                out.append((_at, _av))
                continue
            if _is_none_lit:
                _nv = gen._call_expr('int64_t', 'mojo_box_none', [])
                out.append(('int64_t', _nv))
                _kept_tags.add(_as_str(_nv))
                continue
            # A non-literal int-word argument may ALREADY be the tagged word
            # (a mixed field read, a call result, a forwarded parameter): keep
            # that word's box so a None does not flatten to 0. Every other
            # value keeps the word it had before.
            _arg_is_lit = (_node is not None and isinstance(
                _node,
                (gimple_ctypes.NoneLiteral, gimple_ctypes.BoolLiteral,
                 gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral,
                 gimple_ctypes.StringLiteral,
                 gimple_ctypes.ListExpr, gimple_ctypes.DictExpr,
                 gimple_ctypes.SetExpr, gimple_ctypes.TupleExpr)))
            _arg_is_bool = (_node is not None
                            and bool(gimple_exprtypes.is_python_bool_expr(gen, _node)))
            if (not _arg_is_lit and not _arg_is_bool
                    and gimple_ctypes.TypeLattice.is_int_word_or_bool(_at)):
                out.append((_at, _av))
                _kept_tags.add(_as_str(_av))
                continue
            out.append((_at, _av))
            continue
        if _omitted:
            # The argument was OMITTED and padded with the parameter's
            # declared default. The pad pair is the bare word (0 for `= None`
            # and `= False`), which is the integer, not the value the
            # declaration promised: box the default by its own node, so a
            # `= None` pads the None box and a `= False` the bool box. This is
            # the only arm that can know the default (the caller only has the
            # padded pair, not the AST node).
            _dm = _dflt_map or {}
            _has_pdef = _pn in _dm
            _pdef = _dm[_pn] if _has_pdef else None
            # A spread binder already put a TAGGED word in this slot
            # (`mojo_dict_pop_tagged`'s result, marked by
            # `_pop_spread_param`): the word IS the box the callee
            # reads -- value or default, by kind -- so boxing it again
            # by the default node double-boxes it (a False box's
            # pointer is nonzero, so it read back True; params/30's
            # `verbose=False` under `**{"x": 1}`).
            if gen._word_is_tagged(_av):
                _kept_tags.add(_as_str(_av))
                out.append((_at, _av))
                continue
            if _has_pdef:
                if (_as_str(callee) + '\x1f' + _pn) in _as_dict(gen._param_none_defaults):
                    _bv = gen._call_expr('int64_t', 'mojo_box_none', [])
                    _bt = 'int64_t'
                else:
                    # A kind-tested integer default (`param_default_int_tested_names`:
                    # `lineno=0` validated by `isinstance(lineno, int)`) pads a
                    # kind-'v' box, not `mojo_box_int`'s bare word: box_int hands
                    # the 0 back unchanged, and the bare 0 is the None word the
                    # body's kind test must not read it as. The explicit-argument
                    # arm below already kind-boxes by the same `_param_kind_names`
                    # membership; the pad was the one arm that did not.
                    _kind_names = (getattr(gen, '_param_kind_names', None) or {}).get(
                        _as_str(callee)) or ()
                    _bv, _bt = box_word_value(gen, _pdef, _at, _av,
                                              kind_word=(_pn in _kind_names))
                out.append((_bt, _bv))
                _kept_tags.add(_as_str(_bv))
                continue
            # A spread expansion (the vararg binder /
            # `_expand_sole_spread_into_fixed_slots`) already PUT a tagged
            # word in this slot: no node aligns here and no tagged default
            # boxes it, but the word already is the box the callee reads,
            # so record it or `_emit_call` unboxes it back to the bare
            # word (`g(*[False])` against a tagged `a` printed 0).
            _preserve_tagged_arg_vals(gen, [(_at, _av)], _kept_tags)
            out.append((_at, _av))
            continue
        # A word `_box_float_call_args` ALREADY boxed for this same call (a
        # may-hold-float slot a bool/None literal ALSO tagged -- every entry
        # point pairs the two boxers FLOAT FIRST): it IS the box the callee
        # reads, and `box_word_value` below would re-box it -- the temp
        # carries no word fact the never-re-box guard reads, so the int-word
        # arm emits `mojo_box_int` of a 'd' box, which answers the truncated
        # integer (`g(1.5); g(True)` printed `1`). Keep the pair and record
        # it so `_emit_call` keeps the box and binds it for the `int64_t`
        # slot the definition declares.
        if _av in _float_boxed:
            out.append((_at, _av))
            _kept_tags.add(_av)
            continue
        # A parameter that only tests its argument against `None`
        # (`param_none_test_names`) holds the TAGGED word: a literal `None`
        # must reach it as the shared None box, but any other value (a field
        # read, a local, an integer) is already the word the callee reads and
        # must NOT be de-boxed by `mojo_box_int` -- a mixed field read is the
        # shared None box already, and de-boxing it to its payload (0) made
        # `show_none(d.y)` answer False. Only a literal `None` is converted;
        # everything else passes through.
        _none_tested_params = ((getattr(gen, '_param_none_test_names', None) or {}).get(
            _as_str(callee)) or ())
        _is_none_lit = (_node is not None) and bool(gen._is_none_literal(_node))
        if _pn in _none_tested_params and not _is_none_lit:
            # A non-literal int-word argument for a None-tested parameter may
            # ALREADY be the tagged word (a mixed field read, a call result, a
            # forwarded parameter), and `box_word_value` below would run
            # `mojo_box_int` on it and de-box the None (`d.y` -> 0, answered
            # False). Keep that word as it is. Literal arguments still go
            # through `box_word_value` so a str/float/bool literal receives its
            # own kind box (`label("x")` in `test_method_none_default_boxed`),
            # and an int literal is passed back unchanged by `mojo_box_int`
            # (the integer 0 is not None). A known bool expression is left to
            # the bool-box arm for the same reason.
            _arg_is_lit = (_node is not None and isinstance(
                _node,
                (gimple_ctypes.NoneLiteral, gimple_ctypes.BoolLiteral,
                 gimple_ctypes.IntLiteral, gimple_ctypes.FloatLiteral,
                 gimple_ctypes.StringLiteral,
                 gimple_ctypes.ListExpr, gimple_ctypes.DictExpr,
                 gimple_ctypes.SetExpr, gimple_ctypes.TupleExpr)))
            _arg_is_bool = (_node is not None
                            and bool(gimple_exprtypes.is_python_bool_expr(gen, _node)))
            if (not _arg_is_lit and not _arg_is_bool
                    and gimple_ctypes.TypeLattice.is_int_word_or_bool(_at)):
                out.append((_at, _av))
                _kept_tags.add(_as_str(_av))
                continue
        # The kind-'v' spelling is only for a value that IS an integer: a
        # literal, or a word this compile recorded as one. Boxing an arbitrary
        # word tagged a struct POINTER as an integer and `isinstance(o, Base)`
        # answered False (classes/26's `check(o)` over a list of instances).
        _kind_p = (_pn in ((getattr(gen, '_param_kind_names', None) or {}).get(
            _as_str(callee)) or ()))
        _kind_p = _kind_p and (
            isinstance(_node, (gimple_ctypes.IntLiteral, gimple_ctypes.BoolLiteral))
            or gen._is_none_literal(_node)
            or gen._word_is_int_word(_av))
        _bv, _bt = box_word_value(gen, _node, _at, _av, kind_word=_kind_p)
        out.append((_bt, _bv))
        _kept_tags.add(_as_str(_bv))
    gen._tagged_call_arg_vals.update(_kept_tags)
    return out


def _tag_mixed_list_call_args(gen, callee: str, arg_pairs: list) -> None:
    """Record the slot kind of a list argument bound for a parameter whose
    call sites disagree on its element C type (`module_gen._param_elem_mixed`).

    The callee loops over such a parameter through `mojo_list_get_boxed`, which
    answers by the kind the LIST recorded: a list of strings or of doubles
    built by anything but a literal's `mojo_list_set_kinds` has no row, an
    unrecorded slot reads as 'i', and a `char *` then printed as its address.
    The caller is the only place the element type is statically known, so it
    records it here, as the uniform kind of the whole list. Only the two kinds
    that have no int64_t spelling are recorded; an int list's unrecorded
    slots already read correctly. Emission only — `arg_pairs` is unchanged."""
    _names = getattr(gen, '_param_elem_mixed', {}).get(_as_str(callee))
    if not _names:
        return
    _pnames = getattr(gen, '_func_param_names', {}).get(_as_str(callee)) or []
    for _i, (_at, _av) in enumerate(arg_pairs):
        _pn = _as_str(_pnames[_i]) if _i < len(_pnames) else None
        if _pn is None or _pn not in _names:
            continue
        if (not gimple_ctypes.TypeLattice.is_list(_as_str(gen._get_actual_type(_at, _av)))):
            continue
        _et = _elem_name(gen._elem_types.get(_as_str(_av)))
        _kind = {'char *': 'p', 'double': 'd'}.get(_et)
        # A value that already carries a PER-SLOT kinds row (a heterogeneous
        # literal, or a list copied from one) must never be flattened to one
        # uniform kind: `has(items, needle)` in containers/11 was called with
        # `mojo_list_set_kinds_uniform(items, 'p')` before every call, which
        # turned a mixed `ipnbip` list into an all-str list and made
        # `mojo_list_contains_str` strcmp integer slots -- a SIGSEGV. The
        # uniform annotation is a guess from the PARAMETER's type; a recorded
        # row is fact and wins.
        if (gen._word_has_slot_kinds(_as_str(_av))
                or gen._word_has_slot_kinds(_av)):
            continue
        if _kind:
            gen._emit_call('void', '', 'mojo_list_set_kinds_uniform',
                           [('MojoList *', _as_str(_av)), ('char', "'" + _kind + "'")])


def _note_global_callable_store(gen, gname: str, value_text: str) -> None:
    """A callable (or a dict of callables) stored into a MODULE GLOBAL keeps
    its return type for a later call through that global's name.

    The store boxes the value into an `int64_t` struct field, so the
    per-function tables — which are keyed by the lowered VALUE — cannot
    survive it. These two whole-program tables are keyed by NAME, which is
    what a call through `_root_globals.<name>` still knows, and they are
    never reset. Phase 1.7 already records the literal case
    (`e = lambda: False`, `d = {"k": lambda: False}`) before any function is
    emitted; this covers everything it cannot see — a callable returned by a
    call, and any store that happens inside a function body.

    Called from both module-global store paths (a `global`-declared write and
    a `_toplevel` write), beside the `_dict_val_types`/`_elem_types`
    propagation each already does. A value with no callable return type is a
    no-op, so the common non-callable store costs two dict misses."""
    _rt = gen._callable_ret_types.get(value_text)
    if _rt is None:
        # A bound METHOD stored into a module global: its return type lives in
        # `_bound_method_ret_types` (the per-function table), not
        # `_callable_ret_types`. Both must survive the store into a global,
        # because the call site is often a DIFFERENT function than the one
        # that stored it (`f = None` ... `global f; f = m.truthy` ... `f()`),
        # where the per-function table has already been reset and the
        # whole-program one is the only source. Without this the call fell to
        # the `int64_t` box and a `-> bool` method printed `1` for `True`.
        _rt = gen._bound_method_ret_types.get(value_text)
    if _rt is None:
        # A FACTORY RESULT stored into a module global (`g = mk_str("<")` on
        # the bare-name global-store route): the call-result temp carries no
        # entry in either value-keyed table, so both lookups above miss and
        # the whole-program entry kept the type Phase 1.7 recorded for the
        # global's PREVIOUS value (`g = lambda x: x > 1` -> `_Bool`), which
        # then won at every later call through the name (`g(">")` printed
        # `True` for the returned closure's `<>`). The hop that knows the
        # answer already ran — `carry_callable_ret_from_call`, beside this
        # call in `_note_global_store_types` — and it records by the global's
        # NAME, so fall back to that. A miss there leaves any seeded entry
        # untouched: `_reset_func` seeds these tables from
        # `_global_callable_ret_types` only for names no local binds, which
        # is exactly the `global`-declared route, where the seeded value IS
        # the whole-program one and rewriting it is a no-op.
        _rt = gen._callable_ret_types.get(gname)
    if _rt is None:
        _rt = gen._bound_method_ret_types.get(gname)
    if _rt:
        gen._global_callable_ret_types[gname] = _rt
    _drt = gen._container_callable_ret.get(value_text)
    if _drt is not None:
        gen._global_container_callable_ret[gname] = _drt
    _frn = gen._func_value_names.get(value_text)
    if _frn is None:
        _frn = gen._func_value_names.get(gname)
    if _frn is not None:
        gen._global_func_value_names[gname] = _frn


# The repr/format helpers whose return the CALLER OWNS ON EVERY PATH, so a
# consumer may `free` it as soon as it has copied what it needs out.
#
# This is a table rather than a convention because the ownership is genuinely
# not uniform, and getting it wrong in the direction that looks safe is a crash:
# `free`ing a string literal is a heap corruption, not a leak. Every name here
# was read, body by body, and each one `strdup`s or `malloc`s its buffer
# unconditionally — which is what makes the set closed under the question.
#
# The ones DELIBERATELY ABSENT, each with the arm that makes it unsafe:
#   mojo_repr_bool        `return b ? "True" : "False";` — literals
#   mojo_bool_to_str      `return b ? t : f;`          — literals
#   mojo_repr_float       `return "nan"` / `"inf"` / `"-inf"` on three arms, and a
#                         fresh `strdup(buffer)` on the rest
#   mojo_repr_boxed       its `'d'` arm returns `mojo_repr_float(...)`, which is
#                         one of the three above
#   mojo_cstr_or_int_str  returns the caller's OWN string when the word is not a
#                         string at all; its pooled block has its own release
#                         entry point, `mojo_cstr_or_int_release` (see
#                         `_release_transient_cstr_args`)
# Those five are what the doc's own measurement is about: `print(<container>)`
# leaked 16 B per iteration because the walker arm had no release at all, while
# the `sprintf` arm four lines below it always did.
#
# The GENERATED walkers (`_mojo_repr_list`, `_mojo_repr_dict`, `_mojo_repr_set`,
# `_mojo_repr_none`, `_mojo_repr_pair`, `_mojo_generic_elem_repr`) are in this
# set by construction: each ends in `return strdup(...)` or
# `mojo_str_cat_free(strdup(...), ...)`, and `_mojo_repr_list`'s own body says
# so — "OWNS its return, on EVERY branch".
_OWNED_REPR_FNS = frozenset({
    # the uniform container walkers
    'mojo_repr_list_ints', 'mojo_repr_list_doubles', 'mojo_repr_list_bools',
    'mojo_repr_list_bytes', 'mojo_repr_list_slotkinds', 'mojo_repr_list_kinds',
    'mojo_repr_list_intlists', 'mojo_repr_list_pairs',
    'mojo_repr_list_pairs_b', 'mojo_repr_list_pairs_d', 'mojo_repr_list_pairs_s',
    # the generated per-module walkers
    '_mojo_repr_list', '_mojo_repr_dict', '_mojo_repr_set', '_mojo_repr_none',
    '_mojo_repr_pair', '_mojo_repr_intlists', '_mojo_repr_pairlist',
    '_mojo_generic_elem_repr', '_mojo_dispatch_str',
    # the scalar formatters that malloc unconditionally
    'mojo_str_from_int', 'mojo_repr_int', 'mojo_repr_str', 'mojo_repr_str_or_none', 'mojo_repr_boxed',
    'mojo_bytes_repr', 'mojo_memoryview_repr', 'mojo_func_value_repr', 'mojo_repr_float',
})


# The REPR WALKERS belong in `_FRESH_STRING_RETURNS` too, and they are
# `_OWNED_REPR_FNS` verbatim: every one of them allocates its return on EVERY
# path and none of them can return its own argument, which is the whole
# contract that table states. They were missing, and it cost 12.8 B per call in
# every spelling that asks one of them for a value — `str(xs)`, `repr(xs)`,
# `f"{xs}"`, `'%s' % xs` — because a producer this table does not name is not
# "fresh for whoever consumes it next", so the consumer that frees the
# PREVIOUS value (`_gen_stmt_AssignStmt`'s reassignment free) skipped it and the
# buffer survived the loop. Measured flat after, over a 4x range.
#
# The union is HERE rather than written into the frozenset literal above
# because `_OWNED_REPR_FNS` is defined below it, and it is a union rather than
# a restatement because the walkers were already enumerated body by body for
# `_gen_print`, which frees after its last `mojo_print`. Two lists of the same
# names is exactly the drift the pair is prone to: a walker added to one and
# not the other leaks through the other. The two tables answer different
# questions about one fact — "may the CALLER free it" (print) and "may the NEXT
# CONSUMER free it" (the fresh-value chokepoint) — and the fact is the same
# one, read body by body once.
#
# Deliberately NOT added, and `_OWNED_REPR_FNS` is where the reason for each
# lives: `_mojo_dispatch_repr`, `mojo_repr_bool`, `mojo_bool_to_str` and
# `mojo_repr_boxed` each return a string LITERAL on at least one arm
# (`return "None"`, `b ? "True" : "False"`, ...) where a `free` is heap
# corruption rather than a leak.
_FRESH_STRING_RETURNS = _FRESH_STRING_RETURNS | _OWNED_REPR_FNS


def _own_repr(gen, fn: str, value: str, out: list) -> str:
    """Record `value` for release after the print that consumes it, when `fn`
    is one whose return the caller owns on EVERY path (`_OWNED_REPR_FNS`).

    Deferred rather than freed inline because `mojo_print` is emitted per
    argument with the separator and newline print calls between them, and the
    release is owed only after the LAST of those has copied out of the buffer.
    Same shape, and the same reason, as `_cstr_held` a few lines below: `print`
    copies out of each argument in turn and nothing else refers to the buffer
    in between, so holding several at once is safe and freeing one early is
    not.

    Returns `value` so the call sites read as `rv = _own_repr(gen, fn, rv, _owned)`.
    """
    if fn in _OWNED_REPR_FNS:
        out.append(value)
    return value


def _repr_owned_by_callee(gen, struct_name: str) -> bool:
    """True when `struct_name`'s plain `__repr__` is PROVEN to return a string
    the caller owns: every `return` of its body was a fresh allocation, so the
    repr shim frees it (`_repr_shim_tail`), and a caller that frees the result
    is not freeing static or field storage.

    The proof is `gen._repr_returns_fresh`, which `_gen_stmt_ReturnStmt` ANDs
    down as the body is emitted. Two guards keep a call site from trusting a
    verdict that is not final: a `__repr__` not yet emitted has no entry (the
    call site may come before the method, since methods are emitted in module
    order), and the method currently being emitted is still open, so its
    entry says nothing yet (a `__repr__` that prints its own struct).
    """
    _key = f"{struct_name}___repr__"
    if _as_str(getattr(gen, 'current_func_name', None)) == _key:
        return False
    return bool(gen._repr_returns_fresh.get(_key, False))


def struct_repr_owned_call(gen, struct_name: str, ctype: str, cval: str, prefer):
    """`char *` expression for `str(x)` / `repr(x)` of a struct value whose
    result the caller OWNS and must release, or None when the struct is not one
    this compile registered a field table for (the caller then keeps its own
    fallback).

    Two answers, tried in order, both noted fresh (`_note_fresh_result`) so a
    consumer that reads the value once (`len`, `+`, an f-string cat) frees it,
    the same as a fresh container operand:

    - The user dunder (`user_dunder_repr_call`, the lookup `repr()` and `str()`
      share). Its result is owned only when `__repr__` is proven to return a
      fresh string (`_repr_owned_by_callee`); a `__str__` or an unproven
      `__repr__` is shared and is NOT noted fresh.
    - `_mojo_dispatch_repr_owned`, the owned twin of `_mojo_dispatch_repr`: a
      reflected struct's dump is a fresh buffer and its NULL and shared arms
      are copied. The shared `_mojo_dispatch_repr` itself is not owned (its
      `repr(x)` caller has no release point for its static arms), so it stays
      as it is for the callers that do not free.
    """
    _pown = (user_dunder_repr_owner(gen, struct_name, prefer) == '__repr__'
             and _repr_owned_by_callee(gen, struct_name))
    _dcall = user_dunder_repr_call(gen, struct_name, ctype, cval, prefer,
                                   owned=_pown)
    if _dcall is not None:
        if _pown:
            gen._note_fresh_result(_dcall)
        return _dcall
    if struct_name not in gen.struct_field_types:
        return None
    _vp = gen._cast('void *', cval)
    _rcall = gen._call_expr('char *', '_mojo_dispatch_repr_owned', [('void *', _vp)])
    gen._note_fresh_result(_rcall)
    return _rcall


def _peek_returns_niche_word(gen, struct_name: str) -> bool:
    """True when `<struct>.peek`'s registered C return type is the nullable
    pointer WORD that lowers `Optional[Pointer[...]]`.

    The return type is what distinguishes the niche from a user method: the
    peekable iterator's `peek` registers as `int64_t *` (an Optional[Pointer]
    lowers to a nullable pointer word), while a user's `peek() -> Int`
    registers as `int64_t`. The receiver's struct merely DEFINING `peek` says
    nothing — the stdlib `_PeekableIterator` defines the niche method itself,
    which is how a receiver test made `print(it.peek())` print the address
    again (CODEGEN_peek_result_prints_raw_address).
    """
    _sym = gen._struct_method_csym(struct_name, 'peek', '')
    _rt = gen.func_return_types.get(_sym)
    return isinstance(_rt, str) and gimple_ctypes.TypeLattice.ends_with_star(_rt)


def _peek_is_user_method(gen, call) -> bool:
    """True when a zero-argument `<obj>.peek()` call is a USER method, not the
    peekable iterator's `Optional[Pointer]` niche that `_gen_print` describes.

    The niche is recognised by the method NAME alone, which made a user class
    with its own `peek()` print `Optional(Some)` for its int result. The
    method's registered return type settles it: a pointer word is the niche, an
    integer word is the user's method (see `_peek_returns_niche_word`). When the
    receiver type is not resolvable here (a boxed module global, an untyped
    container element), fall back to the call's own lowered C type, and only
    then to "any struct in the program has a non-niche `peek`" — a program that
    uses `peekable` alone must not be poisoned by a `peek` it does not call.
    """
    fn = getattr(call, 'func', None)
    if not isinstance(fn, gimple_ctypes.MemberExpr):
        return False
    obj = fn.obj
    if isinstance(obj, gimple_ctypes.IdentExpr):
        rt = gen._type_of(_as_str(obj.name))
        if isinstance(rt, str) and gimple_ctypes.TypeLattice.ends_in_star(rt):
            sn = rt[:-2]
            if 'peek' in gen._struct_method_names.get(sn, ()):
                return not _peek_returns_niche_word(gen, sn)
            return False
    try:
        _crt = gen._quick_type(call)
    except Exception:
        _crt = None
    if isinstance(_crt, str) and _crt:
        return not gimple_ctypes.TypeLattice.ends_with_star(_crt)
    for _s, _ms in gen._struct_method_names.items():
        if 'peek' in _ms and not _peek_returns_niche_word(gen, _s):
            return True
    return False


def _splice_known_arity_spreads(args: list) -> list:
    """Expand `*<list or tuple literal>` arguments of a print call into their
    elements, so `print(*[1, 2, 3])` is `print(1, 2, 3)`.

    CPython unpacks the starred container into separate positional arguments,
    and `print` then joins them with `sep` and ends the line once. Left as one
    argument, the literal was packed into a single MojoList and printed by its
    repr (`[1, 2, 3]`), which is not what the reference prints (`1 2 3`).

    Only a literal operand has a known arity here, so only a `ListExpr` or
    `TupleExpr` spread is spliced; a spread of a name or call keeps its
    single-argument shape, as before. Nested spreads inside the literal are
    spliced by the same recursion. Every element is still lowered once, and
    `_gen_print` lowers all its arguments before the first write, so the order
    of side effects matches CPython's."""
    out: list = []
    for _a in args:
        if (isinstance(_a, gimple_ctypes.UnaryOp)
                and ggc._ggc_as_str(_a.op) == '*'
                and isinstance(_a.operand, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr))):
            out.extend(_splice_known_arity_spreads(_a.operand.elements))
        else:
            out.append(_a)
    return out


def _gen_print(gen, args: list, kwargs: list = None):
    args = _splice_known_arity_spreads(args)
    # print(..., file=sys.stderr): kwargs used to be silently dropped
    # entirely (the file= expression was never even inspected), so every
    # print(..., file=sys.stderr) — the standard error-reporting idiom
    # throughout this codebase's own source — always printed to stdout
    # AND, once self-hosted, crashed evaluating `sys.stderr` generically
    # (mojo_obj_getattr's stub). Detected here by AST shape at compile
    # time; see _is_sys_stderr.
    print_fn = 'mojo_print'
    sep_node = None
    end_node = None
    # Whether `end=` was given, as a plain int: `_emit_end` below captures this
    # state in its closure env, and there `end_node is None` on the None-or-node
    # local compared the stored None BOX against `mojo_box_word(mojo_box_none())`
    # (== 0), true only while the box was not a registered box -- i.e. by accident.
    _end_given: int = 0
    _sep_given: int = 0
    if kwargs:
        for kw_name, kw_val in kwargs:
            # The keyword NAME goes through the same same-module `str` view as
            # `_gen_stmt_ExprStmt`'s kwarg maps (emit_calls `_ggc_as_str`). In
            # the self-hosted compiled path a raw name keeps the erased word
            # type of a `(str, Expr)` tuple element, so `kw_name == 'file'` /
            # `'end'` / `'sep'` would miss and `file=sys.stderr` would print to
            # stdout with `end=`/`sep=` dropped. The reference path's names are
            # already `str`, so this is the identity there.
            kw_name = ggc._ggc_as_str(kw_name)
            if kw_name == 'file' and gen._is_sys_stderr(kw_val):
                print_fn = 'mojo_print_stderr'
            elif kw_name == 'end' and not gen._is_none_literal(kw_val):
                # print(..., end=X): the string printed AFTER the arguments
                # instead of the newline. It was never read, so
                # `print("x", end="")` always ended the line. `end=None` means
                # the default newline in CPython, so it is left as no end_node.
                end_node = kw_val
                _end_given = 1
            elif kw_name == 'sep':
                # print(..., sep=X): the string placed BETWEEN arguments.
                # It was silently dropped before, so every `print(indent,
                # text, sep="")` (Tools/cases_generator/analyzer.py's
                # Properties.dump) printed a spurious default ' ' between
                # its arguments. CPython's default is ' '; a None literal
                # means the text "None".
                sep_node = kw_val
                _sep_given = 0 if gen._is_none_literal(kw_val) else 1

    # Inline string-literal call arguments (e.g. `mojo_print (" ")`) are not
    # valid in __GIMPLE — every literal must go through the _slit_ pool and
    # be loaded into a char* temp first (see _intern_string's docstring).
    # print()'s own separator/end/empty literals previously violated this
    # directly, which silently "worked" for top-level code (compiled as
    # plain C, where inline literals are fine) but corrupted the argument
    # at runtime for any struct method (always emitted as raw __GIMPLE) —
    # confirmed via a genuinely minimal repro (any struct method calling
    # print() with 2+ args segfaults; single-arg print was unaffected
    # since it skips the separator/uses only the pooled user string).
    def _emit_literal_print(escaped: str, print_fn: str):
        slit = gen._intern_string(escaped)
        t = gen._new_val('char *', slit)
        gen._rt_void(print_fn, [t])

    # The text that ends the call: the `end=` string, else the newline.
    def _emit_end(print_fn: str):
        if _end_given == 0:
            _emit_literal_print('\\n', print_fn)
            return
        _et, _ev = gen.lower_expr(end_node)
        if not gimple_ctypes.TypeLattice.is_cstr(_et):
            _ev = gen._call_expr('char *', 'mojo_str_word_fresh',
                                 [('int64_t', gen._to_int64(_et, _ev))])
        gen._rt_void(print_fn, [_ev])

    if not args:
        if _end_given != 0:
            _emit_end(print_fn)
        else:
            # Bare `print()` is a newline, not an empty write: the previous
            # empty string made `print("x", end="")` followed by `print()`
            # emit "x" with no line break at all (strings/21). Non-empty
            # print() calls reach _emit_end, which already prints '\n'.
            _emit_literal_print('\\n', print_fn)
        return
    # The `sep=` keyword's string: (None, False) when no sep was given, else
    # (the text value, whether it is a FRESH copy this print owns and must
    # free). Shared by the sole-spread branch below and the static argument
    # loop. `sep=None` is CPython's default ' ' (builtin print tests
    # `sep == Py_None` and falls back to the default), so it resolves like an
    # absent sep. It was lowered as the word 0 and printed as "0" between the
    # arguments (`print(4, 5, sep=None)` gave `405`).
    def _resolve_sep_var():
        if _sep_given == 0:
            return None, False
        _st, _sv = gen.lower_expr(sep_node)
        if gimple_ctypes.TypeLattice.is_cstr(_st):
            return _sv, False
        # A word (an int, a None, a bool): str() through the runtime's word
        # spelling — the same call the f-string parts use. The result is a
        # FRESH copy the caller owns (`mojo_str_word_fresh`); release it after
        # the trailing newline print, because every inter-argument print reads
        # it in between.
        _sv = gen._call_expr('char *', 'mojo_str_word_fresh',
                             [('int64_t', gen._to_int64(_st, _sv))])
        gen._note_fresh_result(_sv)
        return _sv, True

    # A run-time-sized `*` spread (`print(*xs)`, `print(a, *xs, b)`) is
    # printed element by element in the argument loop below (`_rt_spread_idx`).
    # Through the module object `ggc` (imported at the top of this file), not a
    # function-local `from ... import`: the self-hosted C compiler saw the local
    # alias as an undeclared function (implicit declaration, then a conflicting
    # prototype), and a module-level from-import would be a circular import.
    # A spread argument expands through the shared call-arg lowering:
    # a literal/tuple-slot spread is already one pair per element there
    # (`print(*[1, 2])` printed the LIST `[1, 2]` when each source arg was
    # lowered on its own), while an unknown-arity container stays one
    # 'star' pair; its elements are printed at run time by
    # `_emit_runtime_spread` (see `_rt_spread_idx`), not by the arms below.
    # `part_nodes` stays index-aligned with `parts` for the static-type
    # and node-shape checks below: the element node for a literal
    # element, the spread node itself for a tuple-slot element.
    # One argument at a time, so each pair's source is known exactly: two
    # tuple spreads in a row (`print(*t, *u, x)`) are not told apart by the
    # kinds alone.
    _pairs_p: list = []
    _kinds_p: list = []
    part_nodes = []
    for _a in args:
        _lcap_p = ggc.lower_call_arg_pairs(gen, [_a])
        _els_p = None
        if (isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*'
                and isinstance(_a.operand, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr))):
            _els_p = _a.operand.elements
        for _pn_i in range(len(_lcap_p[0])):
            _pairs_p.append(_lcap_p[0][_pn_i])
            _kinds_p.append(_lcap_p[1][_pn_i])
            part_nodes.append(_a if _els_p is None else _els_p[_pn_i])
    parts = []
    for _ppi in range(len(_pairs_p)):
        _pa = _pairs_p[_ppi]
        _anode = part_nodes[_ppi] if _ppi < len(part_nodes) else args[-1]
        # A struct-bound `except ... as e` exception INSTANCE: `print(e)` /
        # `str(e)` is the message, not the object's address. CPython's
        # BaseException.__str__ answers args[0], which the class's own
        # `__init__` handed to `Exception.__init__` and which that call
        # recorded in the runtime msg slot (see _lower_method_call). Printing
        # the `LimitError *` receiver fell into the generic `%s` path and
        # printed a pointer (flow/17).
        if (isinstance(_anode, gimple_ctypes.IdentExpr)
                and _anode.name in getattr(gen, '_exc_obj_names', ())):
            at, av = 'char *', gen._call_expr('char *', 'mojo_exc_msg_get', [])
        else:
            at, av = _pa[0], _pa[1]
        parts.append(ggc._box_escaping_dict_slot_read(gen, _anode, at, av))
    # The STATIC type of each printed expression, for the dispatch below.
    # Needed because a boolean's C type is often a plain `int`: a BoolLiteral
    # lowers to int, and any/all/isinstance lower to `int` on purpose (they
    # are C ints). Only the static type knows the value is a bool, and
    # without it every `print(True)`, `print(b)` (b = True),
    # `print(any(xs))` and `print(isinstance(v, T))` printed `1`/`0`.
    # `_quick_type` is best-effort by contract, so a node it cannot type
    # falls back to the lowered C type rather than failing the print.
    arg_static = []
    for _a in part_nodes:
        # A spread node standing for tuple-slot elements: `_quick_type`
        # answers the CONTAINER's type, which routed each element into
        # the list-repr arm on an int temp (segfault). No static type —
        # the lowered pair type below dispatch is per-element correct.
        if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
            arg_static.append('')
            continue
        try:
            arg_static.append(gen._quick_type(_a))
        except Exception:
            arg_static.append('')
    # A dict/list-get result stored in a plain local is boxed generically
    # as int64_t at the C level even when the real value is a string —
    # _lower_IdentExpr's plain-local-read path returns the *declared*
    # var_types entry, not the tracked real type (_actual_types), unlike
    # e.g. _lower_method_call's receiver resolution. Without re-resolving
    # here, print() on such a value picked the int format specifier and
    # printed the raw boxed pointer as a decimal address instead of the
    # string content. Found via py_tokenize's own multi-line-string cache
    # (`string_cache[placeholder]`, a MojoDict[str, str]) — `print()`ing
    # a restored docstring value printed its address, and any Token built
    # from it carried that same wrong value into `.value`.
    resolved_parts = []
    # A `*` spread that survived static splicing has a run-time length: its
    # elements are printed by `_emit_runtime_spread` in the argument loop, not
    # by the per-argument arms. The pair's KIND says so, not its node: an
    # element spliced out of a tuple of known length keeps the spread as its
    # node, and `t = (1, 2, 3); print(*t)` iterated the int 1.
    _rt_spread_idx = [_i for _i, _k in enumerate(_kinds_p) if _k == 'star']
    # `(word, boxed text)` pairs whose release is owed once the WHOLE print
    # has been emitted, because the argument loop below no longer prints the
    # discriminator's answer as it goes (see the `_is_may_hold_str_param`
    # arm). `mojo_cstr_or_int_str` returns a string BORROWED (the very same
    # address) but hands back an integer as a pooled heap block the caller
    # now owns -- `mojo_cstr_or_int_release`'s contract, and doc/MEMORY.html
    # "Transient keys". Holding several at once is fine: `mojo_print` copies
    # out of each, and the block is still owned by nobody else in between.
    _cstr_held: list = []
    # `(fn, value)` pairs whose buffer the CALLER owns and releases after the
    # last `print_fn` call below — the repr walkers, which all `strdup` their
    # result and which nothing freed. 16.4 B per printed container, measured
    # flat over a 4x loop range; see
    # the repr-walker ownership family (print, str, repr, f-string, %-format)
    # and `_OWNED_REPR_FNS` above for which helpers may be released and which
    # three may not (each has a `return "<literal>"` arm, where a `free` is
    # heap corruption rather than a leak).
    _owned_reprs: list = []
    # `(word, repr)` pairs from `_repr_boxed_container`: its str arm returns
    # the borrowed string value itself (must not be freed), every other arm
    # returns a fresh buffer. Release only when the word is not a boxed str.
    _owned_boxed_reprs: list = []
    for _pi, (atype, aval) in enumerate(parts):
        if _pi in _rt_spread_idx:
            resolved_parts.append((atype, aval))
            continue
        # A PEP 750 Template / Interpolation value: `print(t)` is its
        # `Template(strings=..., interpolations=...)` repr and
        # `print(i)` an `Interpolation(...)` one. Neither type is a word
        # this dispatch knows — a template pointer read as int64_t printed
        # its address as a decimal (`-620293504` for `print(t)`) — so both
        # are answered by their runtime reprs before any kind dispatch.
        # Both helpers return a fresh heap string, released with the other
        # owned reprs after the print.
        if gimple_ctypes.TypeLattice.is_tstr_template(atype):
            _tr = gen._call_expr('char *', 'mojo_template_repr',
                                 [('MojoTStrTemplate *', aval)])
            _owned_reprs.append(_tr)
            resolved_parts.append(('char *', _tr))
            continue
        if gimple_ctypes.TypeLattice.is_tstr_interpolation(atype):
            _ir = gen._call_expr('char *', 'mojo_interpolation_repr',
                                 [('MojoTStrInterpolation *', aval)])
            _owned_reprs.append(_ir)
            resolved_parts.append(('char *', _ir))
            continue
        # A value this codegen KNOWS is a Python bool is printed True/False
        # before any kind-dispatch arm below: `print(verbose)` on a parameter
        # whose declared default is `False` reached the runtime container
        # dispatch (its word may be a container) and came out as the integer
        # 0 (params/30). The known-bool answer is more specific than any
        # runtime guess, and it is the same `is_python_bool_expr` predicate the
        # emission loop below and the dict/list stores already consult.
        if (_pi < len(part_nodes)
                and (gimple_ctypes.TypeLattice.is_int_word(atype)
                     or gimple_ctypes.TypeLattice.is_bool(atype))
                and gimple_exprtypes.is_python_bool_expr(gen, part_nodes[_pi])):
            if gen._word_may_be_box(_as_str(aval)):
                # A box-holding parameter (a bool default is one): the value
                # arrives as a tag box, and the box's kind spells True/False.
                resolved_parts.append(
                    ('char *', gen._call_expr('char *', 'mojo_repr_boxed',
                                             [('int64_t', aval)])))
                continue
            _bv = gen._new_temp('_Bool')
            gen._cast_into(_bv, '_Bool', aval)
            resolved_parts.append(
                ('char *', gen._call_expr('char *', 'mojo_repr_bool',
                                         [('_Bool', _bv)])))
            continue
        if (gimple_ctypes.TypeLattice.is_int_word(atype)
                and gen._word_is_refs_none(aval)):
            # A refs-only word: the bare 0 IS None (stage 5c rule 1), so the
            # generic int spelling would print `0` where CPython prints
            # `None`. `mojo_word_str_or_none` returns a FRESH heap string
            # (release it with the repr walkers' plain `free`).
            _rn = gen._call_expr('char *', 'mojo_word_str_or_none',
                                 [('int64_t', aval)])
            resolved_parts.append(('char *', _rn))
            _owned_reprs.append(_rn)
            continue
        if gimple_ctypes.TypeLattice.is_int_word(atype):
            _arg_node = part_nodes[_pi] if _pi < len(part_nodes) else None
            if gen._word_is_struct_union(_as_str(aval)):
                # A STRUCT-UNION word (see `_struct_union_str`): a raw struct
                # pointer or the shared None box. The dyn arm below would hand
                # the pointer to `mojo_cstr_or_int_str`, which spells a pointer
                # as its decimal address (`print(r)` for `r = node(kind)`).
                # Both of the helper's arms allocate, so the buffer is released
                # with the other repr buffers after the last print.
                _su_sv = _struct_union_str(gen, aval)
                _owned_reprs.append(_su_sv)
                resolved_parts.append(('char *', _su_sv))
                continue
            if (_arg_node is not None and isinstance(_arg_node, gimple_ctypes.IdentExpr)
                    and _as_str(_arg_node.name) in mixed_value_locals(gen)):
                # A name rebound between a container and a scalar: its word
                # changes kind with each store, so repr by runtime kind (the
                # same discrimination `_stringify` uses). The str arm of
                # `_repr_boxed_container` borrows the value; every other arm
                # allocates, so release conditionally after the print.
                _word = aval
                aval = _repr_boxed_container(gen, _word)
                atype = 'char *'
                _owned_boxed_reprs.append((_word, aval))
                resolved_parts.append((atype, aval))
                continue
            if gen._word_is_boxed_container(aval):
                # A call to a function whose returns disagree on container
                # kind: the result IS a container, but which one is a runtime
                # fact. Dispatch on the registries rather than reading it as
                # whichever kind `_actual_types` happened to record.
                aval = _repr_boxed_container(gen, aval)
                atype = 'char *'
                resolved_parts.append((atype, aval))
                continue
            # A PARAMETER whose call sites DISAGREE, one of them a string.
            # `_scalar_obs` leaves such a slot at the `int64_t` default (see
            # `module_gen.py`'s Pass 1.3d application loop, which records it in
            # `_int64_may_hold_str` at the same moment it declines to resolve
            # it), and `_actual_types` has nothing to say about it: the value
            # was never seen type-erased at any earlier point in THIS
            # function. The two available wrong answers are a raw
            # `(char *)bits` cast — `mojo_print (strlen(1))`, SIGSEGV — and
            # formatting the bits as a decimal, which prints the pointer and
            # exits 0. Neither is correct, and which one you get is not
            # something the caller can reason about.
            #
            # Ask the runtime's own discriminator instead. GATED on
            # `_int64_may_hold_str`, because that set is the only sound input:
            # a `char *` was actually observed at one call site, so a string is
            # possible. An arbitrary int64_t is not a sound input — a value in
            # `[2^31, 2^47)` is pointer-SHAPED, so `print(2**40)` would hand a
            # bare integer to strlen and trade this for a worse failure.
            # A PARAMETER whose call sites observed a float beside an integer
            # (`_int64_may_hold_float`): the word is a box or a plain integer,
            # and `mojo_repr_boxed` is the one call that answers both — the
            # same answer the `_boxed_vals` arm below gives a heterogeneous
            # list slot. Routed through `_own_repr` because the box's
            # `mojo_repr_boxed` result is a fresh buffer on every path.
            if _pi < len(part_nodes) and (_is_may_hold_float_param(gen, part_nodes[_pi])
                                    or _is_float_param_arith(gen, part_nodes[_pi])
                                    or gen._word_is_tagged(aval)):
                _rv = _own_repr(gen, 'mojo_repr_boxed',
                                gen._call_expr('char *', 'mojo_repr_boxed',
                                               [('int64_t', aval)]), _owned_reprs)
                resolved_parts.append(('char *', _rv))
                continue

            # A call result of unknown kind may be a boxed dict-slot value.
            # ...but a call this codegen KNOWS answers a Python bool is not of
            # unknown kind: `print(bool(x))` must say True/False, and routing
            # it through the word discriminator printed the integer 1
            # (params/33). The bool arm of the emission loop below spells it.
            if (_pi < len(part_nodes) and isinstance(part_nodes[_pi], gimple_ctypes.CallExpr)
                    and gimple_ctypes.TypeLattice.is_int_word(atype)
                    and not gimple_exprtypes.is_python_bool_expr(gen, part_nodes[_pi])):
                _stat_i = arg_static[_pi] if _pi < len(arg_static) else ''
                _is_opt_ptr_niche = (isinstance(_stat_i, str)
                                     and _stat_i.startswith('Optional[')
                                     and 'Pointer[' in _stat_i)
                if not _is_opt_ptr_niche:
                    # Fallback: `peek()` on a peekable iterator returns
                    # Optional[Pointer[...]] (a nullable pointer word) but the
                    # static type may be erased/unavailable here.
                    _call_arg = part_nodes[_pi]
                    _cfunc = getattr(_call_arg, 'func', None)
                    if (isinstance(_cfunc, gimple_ctypes.MemberExpr)
                            and _as_str(getattr(_cfunc, 'member', '')) == 'peek'
                            and not getattr(_call_arg, 'args', None)
                            and not getattr(_call_arg, 'kwargs', None)
                            and not _peek_is_user_method(gen, _call_arg)):
                        _is_opt_ptr_niche = True
                if _is_opt_ptr_niche:
                    # Optional[Pointer[...]] is lowered as a nullable pointer
                    # word (0 = None). `mojo_cstr_or_int_str` would format the
                    # pointer as a raw integer address; describe the Optional
                    # instead (CODEGEN_peek_result_prints_raw_address).
                    bb_some = gen._new_bb()
                    bb_none = gen._new_bb()
                    bb_done = gen._new_bb()
                    _res = gen._new_temp('char *')
                    _cond = gen._new_temp('_Bool')
                    gen._binop_into(_cond, f"{aval}", '!=', '0')
                    gen._cond_goto(_cond, bb_some, bb_none)
                    gen._emit_label(bb_some)
                    _some_lit = gen._intern_string('Optional(Some)')
                    _some_t = gen._new_val('char *', _some_lit)
                    gen._copy(_res, _some_t)
                    gen._goto(bb_done)
                    gen._emit_label(bb_none)
                    _none_lit = gen._intern_string('Optional(None)')
                    _none_t = gen._new_val('char *', _none_lit)
                    gen._copy(_res, _none_t)
                    gen._emit_label(bb_done)
                    resolved_parts.append(('char *', _res))
                    continue
                _rfn: str = 'mojo_cstr_or_int_str'
                if _proven_plain_number(gen, aval):
                    _rfn = 'mojo_str_from_int'
                _rv = gen._call_expr('char *', _rfn, [('int64_t', aval)])
                _cstr_held.append((aval, _rv))
                resolved_parts.append(('char *', _rv))
                continue
            if (_pi < len(part_nodes) and _is_may_hold_str_param(gen, part_nodes[_pi])) or gen._word_is_dyn(aval) \
                    or (_pi < len(part_nodes) and isinstance(part_nodes[_pi], IdentExpr)
                        and _as_str(part_nodes[_pi].name) in gen._dyn_word_locals):
                _rv = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', aval)])
                # CONVERT, do not print. This branch used to emit
                # `print_fn` here and `continue` WITHOUT appending to
                # `resolved_parts`, so a print with a second argument came
                # out with the two SWAPPED and the `' '` separator
                # attached to the wrong one: `print(x, y)` in a lambda
                # called `b(1, "two")` printed `two1`. Every other arm of
                # this loop only rewrites the pair and lets the ONE loop
                # below print it in order; this one has to do the same, and
                # the release the boxed integer's pooled block needs
                # becomes a deferred pair (below) instead of a call made
                # between two arguments.
                _cstr_held.append((aval, _rv))
                resolved_parts.append(('char *', _rv))
                continue
            real = gen._get_actual_type(atype, aval)
            if gimple_ctypes.TypeLattice.is_cstr(real):
                aval = gen._cast('char *', f"{aval}")
                atype = 'char *'
            elif gimple_ctypes.TypeLattice.is_dict(real):
                dp = gen._coerce_to_type('int64_t', 'MojoDict *', aval)
                rv = _own_repr(gen, '_mojo_repr_dict',
                               gen._call_expr('char *', '_mojo_repr_dict',
                                              [('MojoDict *', dp)]), _owned_reprs)
                aval = rv
                atype = 'char *'
            elif (gimple_ctypes.TypeLattice.is_set(real) or gimple_ctypes.TypeLattice.is_list(real)):
                lp = gen._cast(real, f"{aval}")
                if gimple_ctypes.TypeLattice.is_list(real):
                    fn, fn_args = gen._list_repr_call(aval, lp)
                else:
                    fn, fn_args = '_mojo_repr_set', [(real, lp)]
                rv = _own_repr(gen, fn, gen._call_expr('char *', fn, fn_args),
                               _owned_reprs)
                aval = rv
                atype = 'char *'
        # An in-TU iterator-factory wrapper (`z = enumerate(x)` /
        # `take(x, n)` / ... after the lift): the value is a LAZY iterator
        # struct, and this codebase's print contract for the old
        # materialized pair-list model is the element list itself —
        # consume it here and let the `MojoList *` arm of the emission
        # loop below repr the materialized result (for enumerate that is
        # the pair-aware `mojo_repr_list_pairs`, the measured baseline
        # spelling). The module-global read-back arrives boxed (int64_t)
        # with the wrapper pointer in `_actual_types`, so resolve the
        # actual type first. Before this, a directly-typed wrapper local
        # fell to the generic numeric path and printed nothing, and the
        # boxed global printed the raw pointer (measured: test_gimple_
        # runner's gimple_enumerate_value_printed /
        # gimple_global_from_enumerate_call).
        _wct = None
        if isinstance(atype, str) and gimple_ctypes.TypeLattice.ends_in_star(atype) \
                and atype[:-2] in getattr(gen, '_intu_prereg_structs', ()):
            _wct = atype
        else:
            _wact = gen._get_actual_type(atype, aval)
            if isinstance(_wact, str) and gimple_ctypes.TypeLattice.ends_in_star(_wact) \
                    and _wact[:-2] in getattr(gen, '_intu_prereg_structs', ()):
                _wct = _wact
                aval = gen._cast(_wact, f"{aval}")
        if _wct is not None and gen._struct_defines_method(
                _wct[:-2], '__next__'):
            _wout = gen._materialize_in_tu_wrapper(_wct[:-2], aval)
            resolved_parts.append(('MojoList *', _wout))
            continue
        # A user struct value: `print(x)` is `print(str(x))`, which is the
        # struct's `__str__`, else its `__repr__` (the same lookup `str(x)`
        # uses). With neither, CPython's `str(x)` falls back to `repr(x)`, and
        # this compile's answer to that is the reflection-generated
        # `_mojo_repr_<S>`: the field dump for a `@dataclass`, or the
        # `<module.Name object at 0x...>` spelling for a plain class. This arm
        # did not exist, so `print(p)` printed the object's ADDRESS as a
        # decimal while `str(p)` / `repr(p)` were right — and a `@dataclass`
        # has no `__str__` at all, so it could never reach the dunder arm.
        if isinstance(atype, str) and gimple_ctypes.TypeLattice.ends_in_star(atype) and not gimple_ctypes.TypeLattice.is_voidp(atype):
            _psn = gimple_exprtypes._struct_name_of(atype)
            if _psn in gen.struct_field_types:
                _pprefer = ('__str__', '__repr__')
                # The print owns the dunder's result only when the dunder is
                # `__repr__` and its body is proven to return fresh strings
                # (`_repr_owned_by_callee`). Otherwise the result is shared,
                # and nothing here may free it.
                _pown = (user_dunder_repr_owner(gen, _psn, _pprefer) == '__repr__'
                         and _repr_owned_by_callee(gen, _psn))
                _pcall = user_dunder_repr_call(gen, _psn, atype, aval,
                                               _pprefer, owned=_pown)
                if _pcall is not None:
                    if _pown:
                        # Freed after the last `mojo_print` that copies it.
                        _owned_reprs.append(_pcall)
                    resolved_parts.append(('char *', _pcall))
                    continue
                # No dunder: the generated dump, which allocates on every arm
                # (field dump, user-`__repr__` copy, `None` and the plain-class
                # `<module.Name object at 0x...>` spelling all `strdup`), so
                # the print owns it and frees it with the other repr buffers.
                _pdump = gimple_exprtypes.struct_repr_dump_struct(gen, atype)
                if _pdump:
                    _pdv = gen._cast(f'{_pdump} *', f"{aval}")
                    _pv = gen._call_expr('char *', f'_mojo_repr_{_pdump}',
                                         [(f'{_pdump} *', _pdv)])
                    _owned_reprs.append(_pv)
                    resolved_parts.append(('char *', _pv))
                    continue
        resolved_parts.append((atype, aval))
    parts = resolved_parts
    # Printed arguments that are FRESH temps whose only consumer is this
    # print (`print(s[1:4])`, `print(str(12))`, an f-string's final cat, a
    # `str.replace` result, a list literal, ...): owed a free once the last
    # `mojo_print` has copied out of them. Judged HERE, on the resolved
    # parts index-aligned with `args`, with the same predicate every other
    # consumer uses (`is_fresh_container_operand`): the node must be an
    # expression that PRODUCES the value (never a name -- `t = s[1:4];
    # print(t)` keeps its owner) and the value must still be in
    # `_fresh_vals`. Values already owed a different release are excluded:
    # the pooled transients in `_cstr_held` (released with
    # `mojo_cstr_or_int_release`, never `free`d) and the repr buffers in
    # `_owned_reprs` / `_owned_boxed_reprs` (freed below; some of those
    # arms REPLACED `aval` with the repr temp, which is in `_fresh_vals`
    # because the repr walkers are in `_FRESH_STRING_RETURNS`, and freeing
    # it here too would be a double free). The frees themselves are emitted
    # after the argument loop, before `_emit_end` -- after the LAST print
    # that reads each value, separators included.
    _fresh_print_args = []
    for _fp_i in range(len(parts)):
        if _fp_i >= len(part_nodes):
            break
        _fpt = parts[_fp_i][0]
        _fpv = _as_str(parts[_fp_i][1])
        _fp_skip = False
        for _sk_i in range(len(_cstr_held)):
            if _fpv == _as_str(_cstr_held[_sk_i][0]) or _fpv == _as_str(_cstr_held[_sk_i][1]):
                _fp_skip = True
        for _sk_i in range(len(_owned_boxed_reprs)):
            if _fpv == _as_str(_owned_boxed_reprs[_sk_i][1]):
                _fp_skip = True
        for _sk_i in range(len(_owned_reprs)):
            if _fpv == _as_str(_owned_reprs[_sk_i]):
                _fp_skip = True
        if _fp_skip:
            continue
        if not is_fresh_container_operand(gen, part_nodes[_fp_i], _fpv):
            continue
        _fp_dup = False
        for _dp_i in range(len(_fresh_print_args)):
            if _fpv == _fresh_print_args[_dp_i][1]:
                _fp_dup = True
        if not _fp_dup:
            _fresh_print_args.append((_fpt, _fpv))
    # The `sep=` keyword's string, resolved ONCE before the argument loop
    # (the loop prints it between every pair of arguments). The default
    # (no sep given) keeps printing the ' ' literal it always did.
    sep_var, _sep_owned = _resolve_sep_var()
    # Run-time spreads (see `_rt_spread_idx`). `_rt_printed` is a run-time int:
    # nonzero once any element or argument has been printed. A separator goes
    # before an item only when something was printed before it, so an empty
    # spread leaves no separator behind, and `print(*xs, a)` with an empty `xs`
    # prints just `a`.
    _rt_printed = None
    if _rt_spread_idx:
        _rt_printed = gen._new_temp('int64_t')
        gen._copy(_rt_printed, '0')

    def _print_sep():
        if _sep_given != 0:
            gen._rt_void(print_fn, [sep_var])
        else:
            _emit_literal_print(' ', print_fn)

    def _sep_if_printed():
        _sc = gen._new_temp('_Bool')
        gen._binop_into(_sc, _rt_printed, '!=', '0')
        _sc_y = gen._new_bb()
        _sc_n = gen._new_bb()
        gen._cond_goto(_sc, _sc_y, _sc_n)
        gen._emit_label(_sc_y)
        _print_sep()
        gen._emit_label(_sc_n)

    def _emit_runtime_spread(i: int, atype: str, aval: str):
        # `print(*xs)`: the list's length is only known now. Nothing is printed
        # for an empty list; otherwise the separator owed before this item, the
        # elements (spelled one by one by `mojo_str_spread_list`, joined by the
        # sep), and the flag set for whatever follows.
        _sp_lst = gen._materialize_as_list(atype, aval)
        _sp_n = gen._call_expr('int64_t', 'mojo_list_len', [('MojoList *', _sp_lst)])
        _sp_nz = gen._new_temp('_Bool')
        gen._binop_into(_sp_nz, _sp_n, '>', '0')
        _sp_go = gen._new_bb()
        _sp_skip = gen._new_bb()
        gen._cond_goto(_sp_nz, _sp_go, _sp_skip)
        gen._emit_label(_sp_go)
        if i > 0:
            _sep_if_printed()
        _sp_sep = sep_var
        if _sep_given == 0:
            _sp_sep = gen._new_val('char *', gen._intern_string(' '))
        _sp_txt = gen._call_expr('char *', 'mojo_str_spread_list',
                                 [('MojoList *', _sp_lst), ('const char *', _sp_sep)])
        gen._rt_void(print_fn, [f"{_sp_txt}"])
        gen._rt_void('free', [f"{_sp_txt}"])
        gen._copy(_rt_printed, '1')
        gen._emit_label(_sp_skip)

    for i, (atype, aval) in enumerate(parts):
        if i in _rt_spread_idx:
            _emit_runtime_spread(i, atype, aval)
            continue
        if _rt_spread_idx:
            if i > 0:
                _sep_if_printed()
            gen._copy(_rt_printed, '1')
        _stat = arg_static[i] if i < len(arg_static) else ''
        # A name recorded as holding a bool (`b = True`): its own static type
        # is the `int` that BoolLiteral lowers to, so the check above cannot
        # see it. Only `print` consults this set — through the one shared
        # predicate, which a dict store now uses too, so the two cannot
        # disagree about the same value (they did: `print(b)` said True while
        # `{'k': b}` printed `{'k': 1}`).
        if not gimple_ctypes.TypeLattice.is_bool(_stat) and part_nodes and i < len(part_nodes):
            if gimple_exprtypes.is_python_bool_expr(gen, part_nodes[i]):
                _stat = '_Bool'
        if i < len(part_nodes) and gen._is_none_literal(part_nodes[i]):
            # A literal None lowers to the word 0, which the numeric arm
            # below prints as "0". Python's str(None) is "None" — and the
            # existing NULL-arm of mojo_print already says "None" for a
            # container miss, so make the literal agree with it.
            _emit_literal_print('None', print_fn)
        elif gimple_ctypes.TypeLattice.is_cstr(atype):
            # BEFORE the bool arm: a bool-valued argument was already turned
            # into its TEXT by the resolution loop above (`resolved_parts`),
            # and re-applying `mojo_repr_bool` to that heap pointer printed
            # `False` as `True` (min/bool_print's `print(r)`), because a
            # non-null pointer is truthy.
            gen._rt_void(print_fn, [f"{aval}"])
        elif gimple_ctypes.TypeLattice.is_bool(atype) or (gimple_ctypes.TypeLattice.is_bool(_stat) and (gimple_ctypes.TypeLattice.is_int_word(atype) or gimple_ctypes.TypeLattice.is_cstr(atype) or gimple_ctypes.TypeLattice.is_c_long(atype))):
            # Python prints True/False; the generic numeric path below would
            # sprintf a _Bool with "%d" and print 1. Also reached for
            # `_Bool`-typed locals, which is how a comparison or a
            # builtin-returning bool (any/all/isinstance/in) reaches here.
            rv = gen._call_expr('char *', 'mojo_repr_bool',
                                [('_Bool', gen._to_int64(atype, aval))])
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_int_word(atype) and gen._word_may_be_box(aval):
            # A slot read out of a heterogeneous list at a NON-constant index
            # is a BOX when its runtime kind is a float: a heap cell, because
            # a float has no int64_t spelling and the generic `%ld` path
            # below would print the box's own address. `mojo_repr_boxed`
            # answers both cases in one call, so no branch is needed, and for
            # a value that is not a box it is the same integer text (and the
            # same allocation) the generic path produces.
            rv = gen._call_expr('char *', 'mojo_repr_boxed', [('int64_t', aval)])
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_float(atype):
            # The whole float class (`__fp16`, `__bf16`, `float`, `double`),
            # not a hand-listed subset: `__bf16` (the scalar-erased
            # `SIMD[bfloat16, N]` lane) was missing from the enumeration and
            # fell through to the integer formatter, printing its bits.
            dv = aval if gimple_ctypes.TypeLattice.is_double(atype) else gen._cast('double', f"{aval}")
            rv = gen._call_expr('char *', 'mojo_repr_float', [('double', dv)])
            gen._rt_void(print_fn, [f"{rv}"])
        elif _float8_dtype.float8_spelling_of_ctype(atype) is not None:
            # A scalar of a float8 dtype has no rule for anything but being
            # held (mojo.middle.float8_dtype); its representation IS a
            # double, so print it as a float rather than falling through to
            # the generic integer formatter and reading the bits as an int.
            dv = gen._cast('double', f"{aval}")
            rv = gen._call_expr('char *', 'mojo_repr_float', [('double', dv)])
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_list(atype):
            # print(a_list) previously fell to the generic numeric
            # sprintf path below via printf_fmt('MojoList *'), printing
            # the raw boxed pointer as a decimal address — Python prints
            # a real `[elem, ...]` repr. Reuse the reflection-generated
            # list repr rather than a separate formatter.
            _lf, _largs = gen._list_repr_call(aval)
            rv = _own_repr(gen, _lf, gen._call_expr('char *', _lf, _largs),
                           _owned_reprs)
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_dict(atype):
            rv = _own_repr(gen, '_mojo_repr_dict',
                           gen._call_expr('char *', '_mojo_repr_dict',
                                          [('MojoDict *', aval)]), _owned_reprs)
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_bytes(atype):
            rv = _own_repr(gen, 'mojo_bytes_repr',
                           gen._call_expr('char *', 'mojo_bytes_repr',
                                          [('MojoBytes *', aval)]), _owned_reprs)
            gen._rt_void(print_fn, [f"{rv}"])
        elif gimple_ctypes.TypeLattice.is_set(atype):
            # print({1, 2}) with no boxing involved (a set LITERAL's lowered
            # type is statically MojoSet *, so it never reaches the boxed
            # int64_t re-typing branch above that already calls
            # _mojo_repr_set) fell all the way to the generic numeric path
            # below and printed the set's own ADDRESS -- len() and iteration
            # on the very same value were already correct, so this was
            # purely a missing dispatch arm, not a missing repr helper.
            rv = _own_repr(gen, '_mojo_repr_set',
                           gen._call_expr('char *', '_mojo_repr_set',
                                          [('MojoSet *', aval)]), _owned_reprs)
            gen._rt_void(print_fn, [f"{rv}"])
        elif (gimple_ctypes.TypeLattice.is_bytes(_stat) or gimple_ctypes.TypeLattice.is_set(_stat) or gimple_ctypes.TypeLattice.is_dict(_stat) or gimple_ctypes.TypeLattice.is_list(_stat)) \
                and not (gimple_ctypes.TypeLattice.is_bytes(atype) or gimple_ctypes.TypeLattice.is_list(atype) or gimple_ctypes.TypeLattice.is_cstr(atype) or gimple_ctypes.TypeLattice.is_dict(atype) or gimple_ctypes.TypeLattice.is_set(atype)):
            # A container-typed call result whose LOWERED type is `void *`:
            # `zip(...)` returns void* on purpose (see _lower_builtin_zip_n's
            # comment on why it must not claim a pair element type), so print
            # had no container branch to take and fell to the numeric path,
            # printing the list's ADDRESS. The static type knows what it is,
            # so route on that.
            if gimple_ctypes.TypeLattice.is_dict(_stat):
                _dp = gen._coerce_to_type(atype if gimple_ctypes.TypeLattice.is_int_word_or_voidp(atype) else 'int64_t',
                                          'MojoDict *', aval)
                rv = _own_repr(gen, '_mojo_repr_dict',
                               gen._call_expr('char *', '_mojo_repr_dict',
                                              [('MojoDict *', _dp)]), _owned_reprs)
            else:
                _lp = gen._coerce_to_type(atype if gimple_ctypes.TypeLattice.is_int_word_or_voidp(atype) else 'int64_t',
                                          _stat, aval)
                if gimple_ctypes.TypeLattice.is_list(_stat):
                    _fn, _fargs = gen._list_repr_call(aval, _lp)
                else:
                    _fn, _fargs = '_mojo_repr_set', [(_stat, _lp)]
                rv = _own_repr(gen, _fn, gen._call_expr('char *', _fn, _fargs),
                               _owned_reprs)
            gen._rt_void(print_fn, [f"{rv}"])
        elif aval in getattr(gen, '_func_value_names', ()):
            # A FUNCTION OBJECT. `TypeLattice.printf_fmt` has no format for a
            # pointer, so this used to reach the generic path below and
            # `sprintf(..., "%d", (void *)fn)` — undefined behaviour on a
            # 64-bit target, which is where the decimal address
            # (`print(step)` -> 74387272) came from. CPython prints
            # `<function step at 0x...>`: the NAME is the part that was
            # missing, and the address was never wrong. A builtin name used
            # as a value is the same word with a handle's identity, which the
            # runtime spells `<class 'int'>` (`mojo_func_value_repr`).
            _fname = gen._func_value_names[aval]
            _ft = gen._new_val('char *', gen._intern_string(_fname))
            _fp = gen._new_temp('void *')
            _fs = gen._new_temp('char *')
            gen._cast_into(_fp, 'void *', f"{aval}")
            build.assign(gen, f'{_fp}', f'(void *)(intptr_t)(int64_t){_fp}')
            gen._rt_into(_fs, 'mojo_func_value_repr', [_fp, _ft])
            gen._rt_void(print_fn, [_fs])
        else:
            _opt_ptr_niche_emit = False
            if isinstance(_stat, str) and _stat.startswith('Optional[') and 'Pointer[' in _stat:
                _opt_ptr_niche_emit = True
            if not _opt_ptr_niche_emit and part_nodes and i < len(part_nodes):
                _earg = part_nodes[i]
                if isinstance(_earg, gimple_ctypes.CallExpr):
                    _efunc = getattr(_earg, 'func', None)
                    if (isinstance(_efunc, gimple_ctypes.MemberExpr)
                            and _as_str(getattr(_efunc, 'member', '')) == 'peek'
                            and not getattr(_earg, 'args', None)
                            and not getattr(_earg, 'kwargs', None)
                            and not _peek_is_user_method(gen, _earg)):
                        _opt_ptr_niche_emit = True
            if _opt_ptr_niche_emit and (gimple_ctypes.TypeLattice.is_int_word(atype) or (isinstance(atype, str) and gimple_ctypes.TypeLattice.ends_with_star(atype))):
                bb_some = gen._new_bb()
                bb_none = gen._new_bb()
                bb_done = gen._new_bb()
                _cond = gen._new_temp('_Bool')
                gen._binop_into(_cond, f'({aval})', '!=', '0')
                gen._cond_goto(_cond, bb_some, bb_none)
                gen._emit_label(bb_some)
                _some_lit = gen._intern_string('Optional(Some)')
                _some_t = gen._new_val('char *', _some_lit)
                gen._rt_void(print_fn, [_some_t])
                gen._goto(bb_done)
                gen._emit_label(bb_none)
                _none_lit = gen._intern_string('Optional(None)')
                _none_t = gen._new_val('char *', _none_lit)
                gen._rt_void(print_fn, [_none_t])
                gen._goto(bb_done)
                gen._emit_label(bb_done)
            elif gimple_ctypes.TypeLattice.is_int_word(atype) \
                    and _proven_plain_number(gen, aval):
                rv = gen._call_expr('char *', 'mojo_str_from_int', [('int64_t', aval)])
                gen._rt_void(print_fn, [f"{rv}"])
                gen._emit_call('void', '', 'free', [('char *', rv)])
            elif gimple_ctypes.TypeLattice.is_int_word(atype):
                # A word of unknown kind (e.g. boxed dict-slot value, or a string
                # pointer held in an int64_t): render via the runtime's generic
                # discriminator so None/bool/float kinds and string pointers print
                # correctly. For a plain integer it returns the same decimal text.
                rv = gen._call_expr('char *', 'mojo_cstr_or_int_str', [('int64_t', aval)])
                gen._rt_void(print_fn, [f"{rv}"])
                gen._emit_call('void', '', 'mojo_cstr_or_int_release',
                               [('int64_t', aval), ('char *', rv)])
            else:
                t = gen._new_temp('char *')
                vp = gen._new_temp('void *')
                # The format string is itself an inline literal in a call
                # argument position — same __GIMPLE restriction as the
                # separator/newline literals above, so pool it too.
                fmt_slit = gen._intern_string(gimple_ctypes.TypeLattice.printf_fmt(atype))
                fmt_t = gen._new_val('char *', fmt_slit)
                gen._rt_into(vp, 'malloc', ['256'])
                build.assign(gen, f'{t}', f'(char *) {vp}')
                gen._rt_void('sprintf', [t, fmt_t, f"{aval}"])
                gen._rt_void(print_fn, [t])
                gen._rt_void('free', [t])
        if not _rt_spread_idx and i < len(parts) - 1:
            _print_sep()
    # `_repr_boxed_container` borrows a boxed str but allocates every other
    # repr; free only the allocated arms (the runtime discriminator is the
    # same one the helper used).
    for _ob_i in range(len(_owned_boxed_reprs)):
        _obw = _owned_boxed_reprs[_ob_i][0]
        _obr = _owned_boxed_reprs[_ob_i][1]
        _obis = gen._call_expr('int', 'mojo_boxed_is_str', [('int64_t', _obw)])
        _ob_free = gen._new_bb()
        _ob_done = gen._new_bb()
        gen._cond_goto(_obis, _ob_done, _ob_free)
        gen._emit_label(_ob_free)
        gen._rt_void('free', [_obr])
        gen._emit_label(_ob_done)
    # Index-walk, not a two-element for-target unpack: that boxes both slots
    # on the self-hosted path (`_lower_fnptr_call_value`'s own comment gives
    # the rule for the same shape).
    for _ch_i in range(len(_cstr_held)):
        gen._emit_call('void', '', 'mojo_cstr_or_int_release',
                       [('int64_t', _cstr_held[_ch_i][0]),
                        ('char *', _cstr_held[_ch_i][1])])
    # …and the repr walkers' own buffers, by the plain `free` the `sprintf`
    # arm above has always done for its own. AFTER the newline print, not
    # before it: the newline is the last thing `mojo_print` reads, and the
    # separator prints in between read the previous argument's buffer too.
    for _or_i in range(len(_owned_reprs)):
        gen._rt_void('free', [f"{_owned_reprs[_or_i]}"])
    # The printed arguments' own fresh temps (snapshotted above, after the
    # resolution loop): every `mojo_print` that read one -- argument,
    # separator and repr prints alike -- is emitted by now, and
    # `mojo_print` copies out of its argument and never stores the pointer,
    # so the free is safe here (before `_emit_end`, whose newline/literal
    # reads none of them). Re-checked against the release lists as they
    # stand NOW (the emission loop appended repr temps to `_owned_reprs`)
    # and against `_fresh_vals` itself, so a value claimed or already
    # released by an emission arm is never freed a second time; the
    # `sep=` temp, already freed after `_emit_end` when `_sep_owned`, is
    # likewise left to that release.
    for _fp_i in range(len(_fresh_print_args)):
        _fpt = _fresh_print_args[_fp_i][0]
        _fpv = _as_str(_fresh_print_args[_fp_i][1])
        if _fpv not in gen._fresh_vals:
            continue
        if sep_var is not None and _sep_owned and _fpv == _as_str(sep_var):
            continue
        _fp_skip = False
        for _sk_i in range(len(_cstr_held)):
            if _fpv == _as_str(_cstr_held[_sk_i][0]) or _fpv == _as_str(_cstr_held[_sk_i][1]):
                _fp_skip = True
        for _sk_i in range(len(_owned_boxed_reprs)):
            if _fpv == _as_str(_owned_boxed_reprs[_sk_i][1]):
                _fp_skip = True
        for _sk_i in range(len(_owned_reprs)):
            if _fpv == _as_str(_owned_reprs[_sk_i]):
                _fp_skip = True
        if not _fp_skip:
            free_fresh_container(gen, _fpv, _fpt)
    _emit_end(print_fn)
    if _sep_owned:
        gen._rt_void('free', [f"{sep_var}"])


# The stdlib module that owns the zero-arg GPU target queries. The fold
# below is keyed on the IMPORT SITE as well as the name: a user's own
# zero-arg `is_gpu()` must keep its real value.
_GPU_TARGET_QUERY_MODULE = 'std.sys.info'


def _defining_module_of(gen, module: str, name: str) -> str:
    """The module that DEFINES top-level `name` when `from <module> import name`
    names a package that only re-exports it (`std.sys` re-exporting
    `is_nvidia_gpu` from `std.sys.info`). Falls back to `module` when the re-export
    walk finds no home, so a name the walk cannot place keeps its import spelling."""
    import mojo.middle.funcs_shared as _fn
    home = _fn._find_symbol_home_module(gen, module, name, 'fn', want_abs=True)
    return home if home else module


def _comptime_call_probe(gen, name: str, argvals: list) -> list:
    """Fold a call to an *imported* function at compile time (elaborate.py extracts
    the source, comptime.evaluate runs it as cached machine code): `[1, value]`, or
    `[0, 0]` when the call is not foldable.

    The answer is a flagged pair, not an int-or-None, because compiled `None` and a
    folded 0 are the same word."""
    if not argvals and _is_gpu_target_query_false(name):
        _imported_from = (gen.imported_symbols.get(name) or {}).get('module')
        # The re-export walk (`_defining_module_of`) needs import-home state
        # an isolated instance unit does not carry, so there it falls back
        # to the import spelling itself — and `std.sys` IS the package
        # whose `__init__` re-exports exactly these queries from
        # `std.sys.info`, so the fallback spelling identifies the same
        # defining module. A walk that DID place the name in some other
        # module still wins over the shortcut.
        if _imported_from is not None and _defining_module_of(gen, _imported_from, name) in (
                _GPU_TARGET_QUERY_MODULE, 'std.sys'):
            return [1, 0]
    cache = getattr(gen, '_comptime_call_hook_cache', None)
    if cache is None:
        cache = {}
        gen._comptime_call_hook_cache = cache
    key = (name, tuple(argvals))
    if key in cache:
        return cache[key]
    src_path = gen._imported_fn_sources.get(name)
    if not src_path:
        return [0, 0]
    try:
        # importlib (NOT a bare `import` statement): gen_module's
        # find_imports AST-walk collects every ImportStmt at any
        # nesting depth and would inline elaborate.py/comptime.py
        # into the self-host closure — compiler-core sources that
        # were never GIMPLE-clean. import_module is invisible to
        # that walk while resolving identically at runtime.
        import importlib as _importlib
        _elab = _importlib.import_module('elaborate')
        _comptime = _importlib.import_module('comptime')
        module_src = open(src_path).read()
        fn_src = _elab.extract_fn_source(module_src, name)
        if fn_src:
            value = int(_comptime.evaluate(fn_src, name, argvals))
            cache[key] = [1, value]
            return cache[key]
    except Exception:
        gimple_ctypes._debug_note('comptime evaluation failed', name)
    cache[key] = [0, 0]
    return cache[key]


def _comptime_call_hook(gen):
    """The call hook for comptime_eval.eval_const_int: `value`, or None when the call
    does not fold (see `_comptime_call_probe`).

    The hook is the one genuinely backend-specific piece of comptime folding,
    which is why it is a parameter of the shared evaluator rather than part
    of it — a backend with no import elaborator (the formal arm64 path) omits
    it and simply does not fold calls."""
    def hook(name, argvals):
        r = _comptime_call_probe(gen, name, argvals)
        if r[0] == 0:
            return None
        return r[1]
    return hook


def _comptime_call_hook_flagged(gen):
    """The same hook answering `[ok, value]`, for `eval_const_int_flagged`."""
    def hook(name, argvals):
        return _comptime_call_probe(gen, name, argvals)
    return hook


# The stdlib's zero-arg GPU target queries (std/sys/info.mojo), answered
# False by this backend: the gimple build compiles C for the host's gcc, so
# the target triple is a CPU triple and no GPU-triple query can be true.
# `is_gpu` is the or of the three architectures; the `_is_sm_*` family is
# nvidia-triple-derived (`_is_nvidia_gpu_any[...]` over the sm_ archs) and
# the `_is_amd_*` family the amdgpu-arch check, so they fold with their
# architectures. Without the fold a CPU build's
# `comptime if is_nvidia_gpu(): ... elif is_amd_gpu(): ...` cannot resolve:
# the queries are imported calls the hook's source-extraction route cannot
# evaluate, the condition stays CONST_UNKNOWN, and the comptime-if emits
# every arm. The dead GPU bodies are then lowered as live code: the one that
# carried a progressing bracket call was refused by the
# elaborated-instantiation guard (the original stdlib-syntax red,
# test/math/test_math.mojo through std/math/math.mojo's rsqrt/recip/exp2/log
# arms), and even without that guard every one of them is code a CPU build
# must not emit. The `has_*` device-capability queries are NOT here: they ask
# about a runtime accelerator, not the target triple.
_GPU_TARGET_QUERY_FALSE = frozenset((
    'is_nvidia_gpu', 'is_amd_gpu', 'is_apple_gpu', 'is_gpu',
))
_GPU_TARGET_QUERY_PREFIXES = ('_is_sm_', '_is_amd_')


def _is_gpu_target_query_false(name) -> bool:
    """A zero-arg compile-target GPU query the gimple (host-CPU) build
    answers False."""
    return (name in _GPU_TARGET_QUERY_FALSE
            or name.startswith(_GPU_TARGET_QUERY_PREFIXES))


def is_gpu_target_query_condition(node) -> bool:
    """Is `node` a zero-arg GPU target query call (`is_amd_gpu()`)? Such a call is a
    host constant, so an `if` on it is a compile-time branch even when it is written
    as a plain `if` (std/_gpu/intrinsics.mojo's `get_ib_sts`). The hook still decides
    whether the call really is the stdlib's query: an unconfirmed one stays unknown and
    is emitted as the runtime branch it always was."""
    return (isinstance(node, gimple_ctypes.CallExpr) and isinstance(node.func, gimple_ctypes.IdentExpr)
            and not node.args and not node.kwargs and _is_gpu_target_query_false(node.func.name))


def _conformance_trait_bases_from_source(gen):
    extra = getattr(gen, '_conformance_trait_bases_text', None)
    if extra is not None:
        return extra
    extra = {}
    try:
        src = getattr(gen, '_source_text', '') or ''
        if not src:
            fn = getattr(gen, '_current_filename', '') or ''
            if fn:
                with open(fn) as f:
                    src = f.read()
        if src:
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
                extra[name] = blist
            for m in re.finditer(r'^\s*trait\s+([A-Za-z_]\w*)\b', src, re.MULTILINE):
                extra.setdefault(m.group(1), [])
    except Exception:
        extra = {}
    try:
        gen._conformance_trait_bases_text = extra
    except Exception:
        pass
    return extra


def _comptime_conformance_map(gen) -> dict:
    """The declared `{decl: [base, ...]}` map this generator knows, merged from
    the struct bases, trait bases, the instantiation's extra bases and the
    trait declarations read from the source text. The ONE builder every
    comptime conformance question reads (`_conforms_to_pred`, and
    `conforms_to_closed` for diagnostics)."""
    sb = getattr(gen, '_struct_bases', None) or {}
    tb = getattr(gen, '_trait_bases', None) or {}
    ex = getattr(gen, '_conformance_bases_extra', None) or {}
    tbt = _conformance_trait_bases_from_source(gen) or {}
    bases = dict(ex)
    bases.update(sb)
    bases.update(tb)
    for k, v in tbt.items():
        if v or k not in bases:
            bases[k] = v
    return bases


def _imported_struct_def(gen, name):
    """The StructDef of a struct this module IMPORTS by name (`from M import N
    [as name]`) from the defining module's own parsed source, or None when
    `name` is not such an import. Imported structs are absent from
    `_struct_bases` in the single-translation-unit path (`do_imports` off), so
    a condition about `String` could never see its declared conformances.
    The home is found through re-exports (`_find_symbol_home_module`), the
    same walk every other struct resolution uses."""
    edge = (getattr(gen, '_top_from_import_homes', None) or {}).get(name)
    if not edge:
        return None
    module, orig = edge
    try:
        # want_abs: the spelling `_find_imported_struct` can PARSE from here.
        # The relative spelling (`.string`) is only meaningful inside the
        # re-exporting module.
        home = gen._find_symbol_home_module(module, orig, 'struct', want_abs=True)
        return gen._find_imported_struct(home, orig) if home else None
    except Exception:
        return None


def _struct_def_node(gen, name):
    """The StructDef a comptime fold can read for NAME: this module's own
    struct, else an imported one, else None."""
    sd = (getattr(gen, '_struct_def_nodes', None) or {}).get(name)
    return sd if sd is not None else _imported_struct_def(gen, name)


def _imported_struct_bases(gen, name):
    sd = _imported_struct_def(gen, name)
    if sd is None:
        return None
    return list(getattr(sd, 'bases', None) or [])


def _per_file_base_structdefs(gen, own_stmts):
    """The base StructDefs a PER-FILE unit's inheritance merge needs but the
    unit's own `all_struct_defs` does not carry, plus the method provenance
    the forwarder emission needs. Returns `(pool, definers, homes)`.

    Per file (`do_imports=False`) a unit sees only its own statements, so
    `class Sub(Box)` whose `Box` lives in another file has no StructDef to
    merge from: `Sub` loses every field and method of its base — `Sub(3)`
    runs no `__init__` and `b.read()` raises (the bug doc
    CODEGEN_perfile_subclass_of_imported_class.md is deleted with the fix;
    pin: test_codegen_perfile_subclass_of_imported_class.py). This walks the
    import graph from the unit's own statements: for each StructDef's bases,
    a base name resolves first as a StructDef in the SAME module's statements (a local base —
    already in the merge's by-name map, so never pooled, but followed for
    recursion), then through the module's top-level `from M import N [as L]`
    edges via `_find_symbol_home_pair` (re-export chains included) to the
    DEFINING module, whose parsed source supplies the StructDef. The
    worklist continues into every pooled StructDef, so a chain that crosses
    files (C(B) where B(A) is defined in yet another file) reaches A too.

    `pool` feeds `_merge_struct_inheritance`'s `base_pool`; the graft it
    produces is the merge's normal same-unit graft, so the subclass's
    layout and method list come out exactly as a same-file inheritance
    would. `definers` maps `id(method node)` -> `(home module ref, defining
    struct name)` for every method of every pooled StructDef: a grafted
    method's BODY is written against its home module's scope (its globals,
    its functions, its classes), so the importer must not recompile it —
    it forwards to the definer's own symbol, and this map is what names
    that symbol's two halves (see module_gen's method emission loop).
    `homes` maps `id(StructDef)` -> the home module ref of each pooled
    entry, for the caller's materialization pass (a pooled base must carry
    the definer's typedef and method externs in this TU for the forwarder
    to have something to call).

    Scope limits, measured decisions (the bug doc is deleted with the fix;
    these limits are the record):
      * `.py` homes only — a `.mojo` home is not probed here; its bases
        keep the pre-fix behaviour (no merge) until a `.mojo` probe is
        measured, because grafting a `.mojo` base's methods would strand
        them the same way an unmerged base does;
      * generic classes (`bracket_params`) are skipped — their instantiations
        go through the elaboration machinery, not the raw merge;
      * a home that does not parse supplies nothing (`_find_imported_struct`
        answers None) and is skipped.

    First definition wins for a name already seen (the merge's own pool
    rule): a StructDef is pooled and queued at most once, so a diamond or
    a cycle terminates.
    """
    pool: list = []
    definers: dict = {}
    homes: dict = {}
    seen: set = set()
    for _st0 in (own_stmts or []):
        if isinstance(_st0, StructDef):
            seen.add(id(_st0))
    # Worklist entries: (home module ref, the home's statements, StructDef).
    # The home ref '' names the unit being compiled: its own statements are
    # the entry's, and a base resolved there is a LOCAL struct the merge's
    # by-name map already carries — never pooled, but followed for recursion.
    work: list = []
    for _st0 in (own_stmts or []):
        if isinstance(_st0, StructDef):
            work.append(('', own_stmts, _st0))
    while work:
        _home, _stmts, _sdef = work.pop()
        for _bn0 in (getattr(_sdef, 'bases', None) or []):
            _bn = _as_str(_bn0)
            if not _bn:
                continue
            _found = None
            _fhome = _home
            _fstmts = _stmts
            # 1. A StructDef in this entry's own statements.
            for _st1 in _stmts:
                if isinstance(_st1, StructDef) and _as_str(_st1.name) == _bn:
                    _found = _st1
                    break
            if _found is None:
                # 2. The entry module's top-level from-import edges, walked
                # to the DEFINING module through re-exports.
                for _st2 in _stmts:
                    if not isinstance(_st2, FromImportStmt) \
                            or getattr(_st2, 'wildcard', False):
                        continue
                    for _fip in (getattr(_st2, 'name_alias_strs', None) or []):
                        _orig = _as_str(gimple_ctypes._fi_name(_fip))
                        _alias = _as_str(gimple_ctypes._fi_alias(_fip) or _orig)
                        if not _orig or _alias != _bn:
                            continue
                        _ref = _as_str(_st2.module)
                        if not _ref:
                            continue
                        if _ref.startswith('.'):
                            # The same absolutizing `_find_symbol_home_pair`'s
                            # own walk does for a relative hop; the base is
                            # the entry's home, or the unit's module name for
                            # the unit's own statements.
                            try:
                                _ref = gen._abs_module(_ref, _home or gen.module_name)
                            except Exception:
                                _ref = _ref.lstrip('.')
                        try:
                            _pair = _gfs._find_symbol_home_pair(
                                gen, _ref, _orig, 'struct', 0, True)
                        except Exception:
                            _pair = ()
                        if not _pair:
                            continue
                        _hm = _as_str(_pair[0])
                        _hn = _as_str(_pair[1])
                        if not _hm or not _hn:
                            continue
                        # `.py` homes only (the doc's scope limit): the path
                        # check is on the RESOLVED file, so a `.mojo` home
                        # never reaches the pool.
                        _hp = gen._parsed_import(_hm)[0] or ''
                        if not _hp.endswith('.py'):
                            continue
                        _sd2 = gen._find_imported_struct(_hm, _hn)
                        if not _sd2:
                            continue
                        _found = _sd2
                        _fhome = _hm
                        _fstmts = gen._parsed_import(_hm)[2] or []
                        break
                    if _found is not None:
                        break
            if _found is None:
                continue
            # A generic class: its fields/methods reference its type
            # parameters abstractly; the elaboration machinery (not the raw
            # merge) owns its instantiations.
            if getattr(_found, 'bracket_params', None):
                continue
            _fid = id(_found)
            if _fid in seen:
                continue
            seen.add(_fid)
            if _fhome:
                # A FOREIGN home: the merge's by-name map does not carry it
                # (the unit's own statements never parsed it), so it joins
                # the pool — and its methods join the definer map, read
                # BEFORE the merge grafts (the pool entries' method lists
                # are still their own declared ones at this point).
                pool.append(_found)
                homes[id(_found)] = _fhome
                _fname = _as_str(_found.name)
                for _fm in (getattr(_found, 'methods', None) or []):
                    _fmid = id(_fm)
                    if _fmid not in definers:
                        definers[_fmid] = (_fhome, _fname)
            work.append((_fhome, _fstmts, _found))
    return pool, definers, homes


def _struct_deinit_trivial(gen, name):
    """Whether NAME's destructor is trivial, as True / False, or None when this
    module cannot see the struct or the rule does not decide it.

    The rule is `ownership_check._struct_def_is_trivial`, the one the
    move-lifetime pass already applies: a user `__deinit__` (or a user copy or
    move constructor) makes the destructor non-trivial, and a struct whose
    fields are all trivially register-passable is trivial. Only the decided
    answers are returned; an undecided field stays None."""
    sd = _struct_def_node(gen, name)
    if sd is None:
        return None
    from ownership_check import _struct_def_is_trivial
    try:
        verdict = _struct_def_is_trivial(sd, {name: sd})
    except Exception:
        return None
    return verdict if isinstance(verdict, bool) else None


def _conforms_to_pred(gen):
    """Predicate for comptime `conforms_to(T, Trait)` folding, or None.

    Never None merely because this module declares no structs or traits:
    `comptime_eval.conforms_to` also answers the builtin-scalar cases (the
    compiler-synthesized `TrivialRegisterPassable` and the traits it derives),
    and a module whose only structs are the builtins — the doc's synthetic
    `maybe[Int]` module is one — must still be able to fold
    `conforms_to(Int, TrivialRegisterPassable)`.

    An imported struct's declared bases and destructor triviality are read
    from its home module the first time a fold names it (lazily: the home is
    parsed only when a question asks)."""
    try:
        bases = _comptime_conformance_map(gen)
    except Exception:
        return None
    return comptime_eval.ConformancePredicate(
        bases,
        declare_missing=lambda n: _imported_struct_bases(gen, n),
        deinit_trivial=lambda n: _struct_deinit_trivial(gen, n))


def _eval_const_int(gen, node) -> int | None:
    """Evaluate an expression as a compile-time integer, or return None.

    Folding rules are shared with the formal arm64 backend
    (mojo/middle/comptime.py); this wrapper supplies the gimple path's
    binding table and its compile-time-call hook."""
    return comptime_eval.eval_const_int(node, gen._comptime_vals,
                                          _comptime_call_hook(gen),
                                          conforms_to_pred=_conforms_to_pred(gen))


def _eval_const_int_flagged(gen, node) -> list:
    """`_eval_const_int` as `[ok, value]`; `*` / `**` decline a result past 2**63 (strict=1).
    The compiled int is 64 bits wide, so an intermediate bignum arrives as a box whose word
    is an address (min_big_int_bitwise: `-(2 ** 100) - 1` folded to `-514547898721LL`).

    `ok` is 1 when the expression folds. Compiled, a declined fold (None) and a folded
    0 are the same word, so a caller that must tell them apart reads the flag."""
    return comptime_eval.eval_const_int_flagged(node, gen._comptime_vals,
                                                _comptime_call_hook_flagged(gen),
                                                _conforms_to_pred(gen), 1)


def _eval_const_bool_state(gen, node) -> int:
    """comptime_eval.CONST_TRUE / CONST_FALSE / CONST_UNKNOWN -- the spelling
    every branching caller uses, because a `bool | None` spelling collapses
    None into False once compiled (see comptime.CONST_UNKNOWN)."""
    return comptime_eval.eval_const_bool_state(node, gen._comptime_vals,
                                               _comptime_call_hook(gen),
                                               conforms_to_pred=_conforms_to_pred(gen))

def _split_top_level_comma(s: str) -> list[str]:
    """Split s by top-level commas only (bracket-aware), stripped.

    `fire_compiler.target_slots` under the name this package's callers use
    (including `GimpleGen._split_top_level_comma`, which forwards here), and an
    alias rather than a second implementation. This copy tracked `(`/`[` but
    not `{`, and kept the empty slot a trailing comma produces — so the 1-tuple
    target `'(a,)'`, whose comma is the ONLY thing distinguishing it from a
    parenthesised single name, reached every one of this package's ~14 readers
    as a two-element list with a variable named `''` in it. fire_compiler.py
    owns the target representation (see its "Unpacking-target
    representation" section) and this is where the empty-slot rule is paid
    for once."""
    return target_slots(s)

# Per-part parse results for `_dedup_variadic_externs`, keyed by the part's
# exact text: (concrete, variadic) function names, or None-absent.
#
# The function is called ONCE PER `gen_module_impl` with the CUMULATIVE
# `parts` list — the generated C of every module compiled so far ANYWHERE in
# the transitive tree, because `_module_stmts` and the preamble accumulation
# are shared by reference into every `temp_gen`. So without this cache the
# same parts are re-split and re-parsed at every one of the N levels: O(N^2)
# in emitted text, which is the same per-level-rescan-the-cumulative-total
# shape as the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are in the same commit).
# documents for the AST-walking consumers, just measured in C fragments
# instead of AST nodes. That doc ruled this site "out of scope" on 08-18 and
# 08-25 because it is not an `imported_stmts` AST consumer; a 2026-09-26
# re-profile of a 160-module struct chain put it at 34% of the run (12.97s of
# 38.6s, with its nested `_is_extern_decl` called 11,188,407 times), which is
# 4x the largest AST consumer still standing — so the unit of work does not
# change the complexity class, and this is now the top remaining site.
#
# Process-global rather than per-gen, for two reasons. There is no gen
# instance to hang it on (this is a free function reached through a
# `self._dedup_variadic_externs` shim), and the cached value is a pure
# function of the key — the full text of the part — with nothing time-
# dependent in it, so unlike the `_field_scan_var_cache` /
# `_calls_in_stmts_cache` family it needs no write-invalidation at all. Same
# shape as `_WALK_FIELD_NAMES_CACHE`. Lookup is cheap rather than merely
# correct because CPython caches a str's hash on the object, and `parts`
# holds the SAME str objects across levels (they are appended, never
# re-joined), so a repeat level pays a hash-cache hit per part and nothing
# more.
#
# Phase 8 (2026-09-30) added the SECOND half of the fix, the one Phase 7's
# own "What is left, precisely" section said was the only remaining way to
# go: the entry for a part's own OUTPUT TEXT is now DERIVED from the entries
# of the parts that produced it (`_record_output_parse`), instead of being
# re-parsed byte by byte the first time the parent level lays hands on it.
# Before, the corpus was scanned once per distinct TEXT, and one of those
# texts is every module's whole output blob — whose parse is exactly the
# union of its own parts' parses — so half of all parse volume was spent
# re-deriving, from scratch, something the child had just derived. Phase 7's
# cache could not absorb it (every blob is a distinct text the moment it is
# born) and a shared running `concrete` set cannot replace it (a superset of
# any one level's corpus; see below). The derivation is guarded by a
# `_record_output_parse`-local boundary check and is the ONLY thing in this
# file that writes an entry it did not parse itself.
_DEDUP_EXTERN_PARTS_CACHE: dict = {}

def _text_after_last(s: str, sep: str) -> str:
    """`s[s.rfind(sep) + 1:]` — the text after the last `sep`, or all of `s`
    when there is none.

    Exists because that slice, written inline on a value this codegen had
    typed `int64_t`, did not survive self-compilation: `str.rfind` lowers to
    `mojo_str_rfind` only for a `char *` RECEIVER (`emit_methods.py`'s
    str-method table keys on the resolved receiver ctype), so on an
    `int64_t` one it fell through to the declared-but-unimplemented extern and
    the emitted assignment handed back the RECEIVER POINTER where an index
    belonged. `a[a.rfind(';') + 1:]` then became `a + (a + 1)`, and the
    self-hosted compiler, reading its own `extern`-declaration parts with
    that, walked off into unmapped memory on the very first `--dump-full`:
    SIGBUS inside `_dedup_variadic_externs__boundaries_preserve_parse`, exit
    -10, a zero-byte `.ci`. The one thing that made it findable at all is
    that `_parse_part(part: str)` — the SAME scanning one level up — has a
    `str`-annotated parameter and therefore lowers; this helper is that same
    mechanism, applied to the one caller that had no annotation to use. (The
    marker GCC's stub emits is deliberately not quoted verbatim here: it ends
    up in this docstring's own string literal, where a later grep for
    unimplemented calls in generated C would find it.)

    The `i < 0` branch is the `rfind == -1` case Python's slice already
    handles (`s[-1 + 1:]` is all of `s`), stated rather than relied on.
    """
    i = s.rfind(sep)
    if i < 0:
        return s
    return s[i + 1:]

def _dedup_variadic_externs(parts: list[str]) -> str:
    """Join the preamble, dropping a variadic `extern T name (...);` import
    declaration when a CONCRETE prototype for the same function is also present
    (e.g. an elaborated instantiation forward-declares `get_defined_int (void)`
    while the import-decl pass emits `(...)`, which GCC reports as conflicting
    types). The concrete prototype wins.

    Per-part parse results are memoized process-globally
    (`_DEDUP_EXTERN_PARTS_CACHE`), and the entry for the text this function
    RETURNS is published there too (`_record_output_parse`), so the parent
    level — which inlines exactly this text as one of its own parts — reads
    the child's parse instead of rescanning the child's whole output blob.

    Deliberately plain string scanning (`.split`/`.find`/`.rfind`), NOT
    regex `.finditer()`/`.findall()` — this codegen has no lowering for
    either shape of for-loop (finditer needs a compile-time-known
    module-level pattern var; findall has no lowering at all, confirmed
    directly: `for w in pat.findall(s): ...` emits `mojo_unsupported_iter`
    even outside self-hosting), so a loop here over either would silently
    run zero times once this file compiles itself."""
    def _is_extern_decl(stmt: str) -> bool:
        # A genuine `extern ...;` declaration always has "extern" as the
        # first token of ONE of its (possibly preprocessor-guard-
        # prefixed) lines — checking the fragment for the bare
        # SUBSTRING "extern" is not enough: a `#line N "path/to/
        # test_external_call.mojo"` directive immediately followed by
        # an ordinary function CALL statement (e.g. `std_testing___
        # init___assert_false (_t5)`) also contains "extern" — as a
        # substring of "external" in the source filename — which wrongly
        # classified that CALL as a concrete prototype for
        # `std_testing___init___assert_false`, causing the REAL
        # variadic extern declarations for it to be dropped everywhere
        # ("implicit declaration of function" once compiled). Real
        # regression, found via compile_stdlib.py's
        # test/ffi/test_external_call.mojo.
        #
        # Necessary-condition short-circuit FIRST: all three accepted line
        # shapes below contain the substring `extern`, so a fragment
        # without it cannot satisfy any of them. Proves equivalent, and
        # skips the `.split('\n')` + per-line strip/compare for the
        # overwhelming majority of fragments (every statement of every
        # emitted function body). `not in` on a str is lowered on the
        # self-hosted path (cpp_async.py's `',' not in stmt.name`).
        if 'extern' not in stmt:
            return False
        for line in stmt.split('\n'):
            line = line.strip()
            if line == 'extern' or line.startswith('extern ') or line.startswith('extern"'):
                return True
        return False

    def _fragment_names(stmt: str) -> list:
        """The extern name ONE `;`-delimited fragment contributes, as
        `[concrete_name, variadic_name]` — either may be '' (none; a LIST of two
        strings and not a tuple holding `None`s, because a tuple's slots box on the
        self-hosted path and `c_name is not None` then held for a garbage word, which
        `_str_hash` SIGSEGV'd on), and a
        fragment never contributes both (they are disjoint by construction).

        A name is `concrete` when its parameter list is neither `...` nor
        empty, and `variadic` when it is exactly `...` — the two lists are
        disjoint by construction, and an empty parameter list is in neither
        (the old first pass skipped it via `params not in ('...', '')`; the
        old second pass skipped it via `params != '...'`, so it never
        decided anything either way).

        Factored out of `_parse_part` (which applies it to each fragment of
        a part) because `_boundaries_preserve_parse` needs to compare a
        MERGED fragment's contribution against the two it replaced — same
        per-fragment reading, one function, so the two cannot drift.
        """
        if not _is_extern_decl(stmt):
            return ['', '']
        paren = stmt.find('(')
        if paren < 0:
            return ['', '']
        close = stmt.rfind(')')
        if close < paren:
            return ['', '']
        params = stmt[paren + 1:close].strip()
        head_toks = stmt[:paren].strip().split()
        if not head_toks:
            return ['', '']
        # `[len(...) - 1]`, not `[-1]`: a negative index on the erased result of
        # `.split()` read the slot before the list (0xffffffff) self-hosted.
        name = _as_str(head_toks[len(head_toks) - 1]).lstrip('*')
        if params == '...':
            return ['', name]
        if params != '':
            return [name, '']
        return ['', '']

    def _parse_part(part: str) -> tuple:
        """One part's extern declarations, as (concrete, variadic) name lists.

        A PURE function of `part`'s own text — it reads no gen state, no
        module globals, nothing but its argument — which is exactly what
        makes `_DEDUP_EXTERN_PARTS_CACHE` sound. Split out of the two passes
        below so a part is split/parsed ONCE rather than once per pass, and
        (with the cache) once per `gen_module` level rather than once per
        level per pass; see that dict's own comment for why the repetition
        across levels was the expensive part.

        Whole-part short-circuit: a part with no `extern` substring at all
        can contribute no name (every accepted fragment shape contains it —
        see `_is_extern_decl`), so the `.split(';')` — which materializes
        one new str per statement, tens of thousands of them for a
        multi-megabyte imported-module blob — is skipped entirely. Same
        reasoning, one level up.
        """
        if 'extern' not in part:
            return ([], [])
        # `_pp_*`, not `concrete`/`variadic`: the ENCLOSING function binds
        # `concrete = set()` below, and first-declaration-wins gave this closure's
        # list that SET's type (self-hosted), so the 'list' it returned was a
        # MojoSet whose slot words (0xffffffff) were then hashed as strings.
        _pp_concrete = []
        _pp_variadic = []
        for stmt in part.split(';'):
            _fnm = _fragment_names(stmt)
            c_name = _as_str(_fnm[0])
            v_name = _as_str(_fnm[1])
            if c_name != '':
                _pp_concrete.append(c_name)
            if v_name != '':
                _pp_variadic.append(v_name)
        return _pp_concrete, _pp_variadic

    def _boundaries_preserve_parse(joined: list) -> bool:
        """Does `'\\n'.join(joined)` parse as the concatenation of the parts'
        own parses?

        The join changes exactly one thing: where a `;`-delimited fragment
        of the joined text SPANS parts. A fragment that starts in part `i`'s
        trailing text (`fa`, i.e. after its last `;`) runs on until the next
        `;` anywhere in the joined text — which is in the first following
        part that has one at all, so a run can straddle three or more parts,
        and an EMPTY part does NOT end it (it has no `;` either; the join's
        own newline passes straight through). Everything else parses
        exactly as it did in its own part.

        For each such run the merged fragment is read with the same
        `_fragment_names` the parts themselves were parsed with, and it must
        carry exactly the names the run's pieces carried separately. That is
        a direct comparison on the only thing the parse feeds (a name set),
        not a hand-derived argument about paren/`rfind` positions — which is
        the point, because the shapes that break the derivation are not
        guessable: `extern int late (int` names nothing on its own (no
        closing paren) yet completes into a concrete `late` when the next
        part supplies the `)`, and two pieces each naming a different
        function cannot both survive, since a fragment carries at most one
        concrete and one variadic name.

        Cheap skip first, provably free: a run whose pieces contain no
        `extern` substring at all. The merged fragment's lines are the
        pieces' lines, so it cannot be an extern declaration and names
        nothing at all (see `_is_extern_decl`) — same reasoning
        `_parse_part` uses to skip a whole part. A part that ends in `;`
        starts no run: its trailing fragment is a whole fragment of the
        joined text.
        """
        n = len(joined)
        i = 0
        while i < n:
            a = joined[i]
            # `_text_after_last`, not the inline slice: `a` comes out of an
            # unannotated `list`, so it is `int64_t`, and `str.rfind` has no
            # lowering for an `int64_t` receiver — the inline form compiled
            # itself into a stubbed call that returned the pointer and made
            # the whole self-hosted compiler SIGBUS. See the helper.
            fa = _text_after_last(a, ';')
            if fa == '' or i == n - 1:
                i += 1
                continue
            frags = [fa]
            j = i + 1
            while j < n:
                b = joined[j]
                fb_end = b.find(';')
                if fb_end < 0:
                    frags.append(b)
                    j += 1
                    continue
                frags.append(b[:fb_end])
                break
            sides_c = []
            sides_v = []
            any_extern = False
            for frag in frags:
                if 'extern' not in frag:
                    continue
                any_extern = True
                _fnm = _fragment_names(frag)
                c_name = _as_str(_fnm[0])
                v_name = _as_str(_fnm[1])
                if c_name != '':
                    sides_c.append(c_name)
                if v_name != '':
                    sides_v.append(v_name)
            if any_extern:
                merged = frags[0]
                for k in range(1, len(frags)):
                    merged = merged + '\n' + frags[k]
                _mnm = _fragment_names(merged)
                m_c = _as_str(_mnm[0])
                m_v = _as_str(_mnm[1])
                # EVERY piece's name must be exactly the merged
                # fragment's, and a merged fragment with no name must have
                # had none. Checking the first piece alone is not enough:
                # `extern int a (int)` + `extern int a (int)` +
                # `extern "C" ... b (...)` (no `;` anywhere) is ONE
                # fragment whose `find('(')`/`rfind(')')` span all three,
                # naming `a` and swallowing `b` — equal to the first piece,
                # different from the union.
                if m_c == '':
                    if len(sides_c) > 0:
                        return False
                elif len(sides_c) == 0:
                    return False
                else:
                    for k in range(len(sides_c)):
                        if sides_c[k] != m_c:
                            return False
                if m_v == '':
                    if len(sides_v) > 0:
                        return False
                elif len(sides_v) == 0:
                    return False
                else:
                    for k in range(len(sides_v)):
                        if sides_v[k] != m_v:
                            return False
            i = j
        return True

    def _record_output_parse(out: str, out_parts: list,
                             variadic_by_out_part: list) -> None:
        """Publish `_DEDUP_EXTERN_PARTS_CACHE[out]` for the text JUST
        returned, with the parse its parts' own entries imply.

        `out` is `'\n'.join(out_parts)`, so the parse of `out` is the
        concatenation of the parses of `out_parts` — whose entries the caller
        has just read — exactly when no run of parts merges into one
        `;`-delimited fragment that changes what it names, which is what
        `_boundaries_preserve_parse` decides by direct comparison.

        The condition is checked rather than assumed, and when it fails
        nothing is published (the parent level then parses the text itself,
        exactly as it did before this existed).

        Every part of `out_parts` is already in the cache by the time this
        runs (the caller read or filled its entry in the main pass), so
        `entry` below is never absent; a missing one would be a programming
        error here, not a case to paper over.

        **Both components of the published value are LISTS, always** — the
        same shape `_parse_part` returns, so the memo has exactly one value
        shape however an entry got there. That is not cosmetic: the two
        consumers iterate these components with a `for` loop, and the
        compiled backend's `for x in <boxed>` lowering dispatches on the
        RUNTIME type of the iterable and handles only a registered dict or
        list (emit_loops.py:984-995). Anything else — a `set` included —
        takes the `mojo_unsupported_iter` arm, which PRINTS and then runs
        the body ZERO times (`runtime/fire_runtime.c:6331`). A derived
        entry holding the caller's `concrete` set therefore made the first
        level that read it fold nothing into its own `concrete`, take the
        `if not concrete:` arm, and drop NOTHING for the rest of the compile:
        in the self-hosted `mojoc` that is a silent no-op of the entire
        function, so conflicting variadic/concrete `extern` declarations
        survived into every artifact the binary produced (this is what broke
        the `selfhost` step). So the union is built here, from the parts'
        own entries, rather than handed over from the caller: one producer,
        one shape, and the by-reference "provably exact" contract that
        carried the wrong type is gone rather than patched.

        The names go in first-seen order (part order, then order within a
        part), deduplicated through a local set. Order is not observable —
        every consumer only adds to a set or tests membership — but a
        fixed one keeps the memo's contents reproducible run to run.
        """
        if not _boundaries_preserve_parse(out_parts):
            return
        # Index, then `_as_list`, as the main pass does: a cached pair unpacked
        # by `a, b = entry` (or iterated directly) boxes its slots on the
        # self-hosted path. The published name collection is a LIST, as
        # `_parse_part`'s entries are: the reader iterates `entry[0]`, and the
        # self-hosted path cannot iterate a value that is sometimes a list and
        # sometimes a set -- it read a published SET's slot words (0xffffffff)
        # as string pointers.
        out_concrete = []
        seen = set()
        for p in out_parts:
            entry = _DEDUP_EXTERN_PARTS_CACHE.get(p)
            for name in _as_list(entry[0]):
                name = _as_str(name)
                if name not in seen:
                    seen.add(name)
                    out_concrete.append(name)
        out_variadic = []
        for vl in variadic_by_out_part:
            for name in vl:
                out_variadic.append(name)
        _DEDUP_EXTERN_PARTS_CACHE[out] = (out_concrete, out_variadic)


    # ONE pass over `parts`, not two. The old shape scanned every fragment
    # twice — once to build `concrete`, once to decide each part's fate —
    # re-deriving `paren`/`close`/`params`/`name` the second time, and it
    # could not be collapsed into one pass only because `concrete` is not
    # complete until every part has been read. Collecting each part's
    # `variadic` names alongside its `concrete` names makes the drop test a
    # membership question that can be asked afterwards, so the parse is
    # shared instead of repeated. Same predicate, same inputs, same
    # decision: a part is dropped iff one of its variadic names is in the
    # tree-wide `concrete` set.
    #
    # A part's entry is read from `_DEDUP_EXTERN_PARTS_CACHE` — including,
    # now, the entry `_record_output_parse` published for a CHILD module's
    # whole output blob when this level is that blob's first reader, which
    # is why the per-level parse volume is the bytes THIS level added rather
    # than the cumulative corpus. What is NOT done here is a process-wide
    # running `concrete` set across levels: it is a strict SUPERSET of any
    # one level's corpus (a sibling's names, and a dropped part's names,
    # live in it but not in this level's `parts`), and a superset drops
    # parts the per-level computation keeps — a silent output change. The
    # same reasoning rejected it on 2026-09-26.
    concrete = set()
    variadic_by_part = []
    for p in parts:
        # `parts: list[str]` (the signature) makes `p` a `char *` read straight off
        # the list slot. An untyped `list` read each element as a BOXED word and
        # `_as_str(box)` keyed the cache by the box, never the text (KeyError, NULL
        # key, on the first program: `result = None`, "module generation failed").
        # Presence test, not `.get(p)` + `is None`: a miss is the boxed None word.
        if p not in _DEDUP_EXTERN_PARTS_CACHE:
            _DEDUP_EXTERN_PARTS_CACHE[p] = _parse_part(p)
        entry = _DEDUP_EXTERN_PARTS_CACHE[p]
        # Index, then `_as_list`: a cached `(concrete, variadic)` pair unpacked
        # by `a, b = entry` boxes both slots on the self-hosted path, and
        # `for name in part_concrete` was then "'for' loop over unsupported
        # iterable type int64_t" -- the dedup silently never ran.
        part_concrete = _as_list(entry[0])
        part_variadic = _as_list(entry[1])
        for name in part_concrete:
            concrete.add(_as_str(name))
        variadic_by_part.append(part_variadic)
    if not concrete:
        out = '\n'.join(parts)
        _record_output_parse(out, parts, variadic_by_part)
        return out
    kept = []
    kept_variadic = []
    for i in range(len(parts)):
        drop = False
        for name in variadic_by_part[i]:
            if name in concrete:
                drop = True
                break
        if not drop:
            kept.append(parts[i])
            kept_variadic.append(variadic_by_part[i])
    out = '\n'.join(kept)
    _record_output_parse(out, kept, kept_variadic)
    return out


# ── Phase 3 (doc/OWNERSHIP_MODEL.md) codegen wiring — TODO item 1 ──────────
#
# Scope, deliberately narrow (see the doc's TODO checklist): only emits a
# real `mojo_*_free` for a local container this function PROVABLY, solely,
# permanently owns (ownership_destruct.py's analysis — escape analysis
# composed with definite-assignment, both validated against a 664-file real
# Modular stdlib sweep before this wiring existed), and ONLY for a function
# containing no `try`/`except` and no nested `def`/`async def`/`lambda`
# anywhere in its body. Both exclusions sidestep open, unresolved problems
# rather than guess at them: a `try`/`except` here would need the free to
# survive `mojo_raise`'s raw `longjmp` unwind (it currently would NOT —
# see doc/OWNERSHIP_MODEL.md's exception-handling cross-cutting section),
# and a nested closure's capture could extend a binding's real lifetime
# past this function's own return (the async/coroutine cross-cutting
# section, still just a design TODO, not implemented). Loop-body-scoped
# containers are also out of scope for now — not because of a codegen
# limitation, but because ownership_destruct.py's own escape analysis
# only ever credits a name assigned via a SINGLE static assignment in the
# whole function (its rule 2), which a loop-body assignment never is.







_OWNED_FREE_RUNTIME_FN = {
    'MojoDict *': 'mojo_dict_free',
    'MojoList *': 'mojo_list_free',
    'MojoSet *': 'mojo_set_free',
}

# doc/OWNERSHIP_MODEL.md's exception-handling option 2 (TODO item 3): a
# cleanup thunk pushed right after a candidate's single constructing
# assignment, cancelled (without invoking) at the exact free call
# `_emit_owned_local_frees` already emits below. `mojo_raise`'s longjmp
# skips that free call entirely on any exception path reached before a
# candidate's owning return/fallthrough runs — this is what lets
# `mojo_raise` (runtime/fire_runtime.c) still free it in that case.
_OWNED_PUSH_RUNTIME_FN = {
    'MojoDict *': 'mojo_cleanup_push_dict',
    'MojoList *': 'mojo_cleanup_push_list',
    'MojoSet *': 'mojo_cleanup_push_set',
}


def _owned_free_runtime_fn(ctype) -> str:
    """`_OWNED_FREE_RUNTIME_FN.get(ctype)`, but as an explicit if/elif
    chain rather than a dict `.get()` — self-hosted codegen has no
    mechanism that tracks a MODULE-LEVEL dict LITERAL's VALUE type
    (`_global_dict_val_types` exists but is never populated anywhere;
    confirmed by grep), so `.get()` on one of these small string->string
    tables returned its result mislabeled as a generic `int64_t`, and
    interpolating that into an f-string (`f"  {runtime_fn} ({name});"`)
    printed the raw pointer decimal instead of the function name
    (`4346281880 (items);` instead of `mojo_list_free (items);` — a
    real, reproducible `make bootstrap` divergence). An explicit
    if/elif's each branch returns a STRING LITERAL directly, which is
    always correctly typed."""
    if gimple_ctypes.TypeLattice.is_dict(ctype):
        return 'mojo_dict_free'
    if gimple_ctypes.TypeLattice.is_list(ctype):
        return 'mojo_list_free'
    if gimple_ctypes.TypeLattice.is_set(ctype):
        return 'mojo_set_free'
    return ''


def _owned_push_runtime_fn(ctype) -> str:
    """`_OWNED_PUSH_RUNTIME_FN.get(ctype)` — see `_owned_free_runtime_fn`
    for why this can't be a dict `.get()` call under self-hosting."""
    if gimple_ctypes.TypeLattice.is_dict(ctype):
        return 'mojo_cleanup_push_dict'
    if gimple_ctypes.TypeLattice.is_list(ctype):
        return 'mojo_cleanup_push_list'
    if gimple_ctypes.TypeLattice.is_set(ctype):
        return 'mojo_cleanup_push_set'
    return ''


def _struct_ptr_owned(gen, name: str, ctype) -> bool:
    """`name` is a local bound to a struct instance this function owns: its C
    type is a pointer to a struct the analysis vetted AND it passed the
    declaration gate (`maybe_push_owned_local` pushed it). The second condition
    matters: a candidate that never went through the gate — whatever its type —
    must never be freed just because it is a candidate."""
    if ctype is None or not gimple_ctypes.TypeLattice.ends_in_star(ctype):
        return False
    base = ctype[:-2].strip()
    if not gimple_ctypes.TypeLattice.is_cstr(ctype) and (base not in gen._analysis_structs or base not in gen.struct_field_types):
        return False
    return name in gen._owned_free_pushed


def _owned_stack_push_runtime_fn(ctype) -> str:
    """The cleanup-stack push for a STACK-homed container of `ctype` (the
    `_STACK` kinds tear down buffers only, never `free()` the struct); an
    explicit if-chain for the same self-hosting reason as
    `_owned_free_runtime_fn`."""
    if gimple_ctypes.TypeLattice.is_dict(ctype):
        return 'mojo_cleanup_push_dict_stack'
    if gimple_ctypes.TypeLattice.is_list(ctype):
        return 'mojo_cleanup_push_list_stack'
    if gimple_ctypes.TypeLattice.is_set(ctype):
        return 'mojo_cleanup_push_set_stack'
    return ''


def _literal_ctor_ctype(node) -> str | None:
    """`node` is a container LITERAL (list/dict/set display, any contents) ->
    its ctype, else None. `dict()`/`list()`/`set()` calls are not literals:
    with no arguments they are the empty-constructor case, with arguments
    they take other lowering paths that do not honour a storage request."""
    if isinstance(node, DictExpr):
        return 'MojoDict *'
    if isinstance(node, ListExpr):
        return 'MojoList *'
    if isinstance(node, SetExpr):
        return 'MojoSet *'
    return None


def emit_container_new(gen, t: str, ctype: str) -> None:
    """Emit the allocation of a container LITERAL into temp `t`: an `_init` of
    the stack storage `maybe_stack_alloc_owned_ctor` reserved for this exact
    statement if one is pending for `ctype`, else the usual heap
    `mojo_*_new()`. The request is consumed here, at literal ENTRY (before the
    elements are lowered), so a nested literal never takes the outer one's
    storage."""
    st = gen._literal_storage
    if st != '' and gen._literal_storage_ctype == ctype:
        gen._literal_storage = ''
        gen._rt_void(f"{_owned_stack_init_fn(ctype)}", [f"&{st}"])
        build.assign(gen, f'{t}', f'&{st}')
        return
    if gimple_ctypes.TypeLattice.is_dict(ctype):
        gen._rt_into(t, 'mojo_dict_new', [])
    elif gimple_ctypes.TypeLattice.is_set(ctype):
        gen._rt_into(t, 'mojo_set_new', [])
    else:
        gen._rt_into(t, 'mojo_list_new', [])


def _drop_owned_candidate(gen, name: str) -> None:
    """`name` stops being owned: not a function-level candidate and not armed
    for its loop body, so no allocation, push or free is ever emitted for it."""
    gen._owned_free_candidates.discard(name)
    gen._scope_armed.discard(name)


def _container_keys_safe(gen, name: str, ctype) -> bool:
    """A dict or set owns its key/element strings, so it may be torn down at
    scope exit only if no key it handed out by iteration can outlive it
    (ownership_destruct.key_views_consumed). Any other type is unaffected."""
    if not gimple_ctypes.TypeLattice.is_dict(ctype) and not gimple_ctypes.TypeLattice.is_set(ctype):
        return True
    return _key_views_ok(gen._cur_func_body, name)


def maybe_push_owned_local(gen, name: str, value=None) -> None:
    """Call once, right after lowering ANY statement whose sole target is
    the plain identifier `name` (a `VarDecl` or a single-target
    `AssignStmt`) — see the two call sites in gimple_gen_stmts.py's
    central `gen_stmt` dispatcher. A no-op unless `name` is one of the
    enclosing function's Phase-3 owned-free candidates (`begin_function`)
    and hasn't already been pushed this function. Single static assignment
    (ownership_destruct.py's rule 2) means a real candidate's constructing
    assignment is reached at most once per invocation, so the "already
    pushed" guard should never actually trigger — it exists so a future
    relaxation of that analysis fails closed (skips the push, today's
    pre-existing exception-path leak) rather than double-pushing the same
    pointer onto the cleanup stack."""
    # Direct attribute access (not `getattr(gen, ..., default)`): the
    # field is unconditionally declared in `GimpleGen.__init__` now, and
    # `getattr()` on a self-hosted struct goes through the GENERIC
    # dynamic-dispatch path (`_mojo_dispatch_getattr`), which returns an
    # opaque value with no element-type metadata — the plain attribute
    # read below is what lets `_field_elem_types` (set once, in
    # `begin_function`) actually reach this set's elements as `char *`
    # instead of defaulting them to `int64_t` (see `begin_function`'s
    # own docstring for the full story and the segfault this caused).
    candidates = gen._owned_free_candidates
    if name not in candidates and name not in gen._scope_armed:
        return
    pushed = gen._owned_free_pushed
    if name in pushed:
        return
    # A CAPTURING LAMBDA bound to this name: the value is a `MojoBoundMethod`
    # plus the environment its constructor allocated with it, and the two are
    # one allocation unit. It is not a container, so it does not go through the
    # freshness/`var_types` machinery below — `_closure_vals` is the record
    # that the value really is one (the non-capturing lambda case, which is a
    # bare static function pointer and allocates nothing, never appears there).
    if gen._decl_rhs_val != '' and gen._decl_rhs_val in gen._closure_vals:
        gen._closure_vals.discard(gen._decl_rhs_val)
        if not _lambda_owned(gen._cur_func_body, name):
            _drop_owned_candidate(gen, name)
            return
        gen._owned_closure_names.add(name)
        gen._rt_void('mojo_cleanup_push_closure', [name])
        pushed.add(name)
        if name in gen._scope_armed:
            _scope_register(gen, name, 'mojo_closure_free')
        return
    # A FRESH CLOSURE returned by a vetted call: the same single-owner shape
    # as the capturing lambda above, but the value comes back through a
    # CALLEE (`var f = make_counter(r)`; the callee passed `returns_fresh_closure`
    # and `_lower_call` credited its result temp into `_fresh_closure_vals`),
    # so the ownership question is the caller-side usage one
    # (`_call_value_owned`) and the free path is identical: `mojo_closure_free`
    # tears down the bound method, the environment, and the `{mut}` boxes the
    # environment holds — the escaping half of the closure-env leak: a
    # returned `{mut}`-capturing closure whose env, boxes and bound method were
    # never freed. If the value
    # escaped the usage (an alias, a capture, a second holder) fail closed:
    # nothing is freed, today's leak, never a wrong free.
    if gen._decl_rhs_val != '' and gen._decl_rhs_val in gen._fresh_closure_vals:
        gen._fresh_closure_vals.discard(gen._decl_rhs_val)
        if not _call_value_owned(gen._cur_func_body, name):
            _drop_owned_candidate(gen, name)
            return
        gen._owned_closure_names.add(name)
        gen._rt_void('mojo_cleanup_push_closure', [name])
        pushed.add(name)
        if name in gen._scope_armed:
            _scope_register(gen, name, 'mojo_closure_free')
        return
    # A declaration whose value is not a container display (a call, a slice, a
    # comprehension, a `+`) only MAY have built a fresh container — the
    # analysis credited the name on that "maybe". Ownership is kept only when
    # the value is provably fresh HERE: a producer expression whose lowered
    # value is a temp a fresh-returning action created and nothing has claimed.
    # Anything else (a call returning a stored container, an alias) means the
    # name does not own its value, so it stops being a candidate at this
    # declaration and nothing about it is ever freed.
    # A declaration whose value is a container the runtime built and that
    # SOLELY owns its string elements (see `_OWNS_STR_ELEMS`); decided once,
    # here, where the value is still the temp the producing call returned.
    owns_str_elems = False
    if value is not None and not _is_ctor_display(value):
        rhs = gen._decl_rhs_val
        if rhs == '' or not is_fresh_container_operand(gen, value, rhs):
            candidates.discard(name)
            return
        gen._fresh_vals.discard(rhs)
        # The NAME inherits the property, because the free is emitted for the
        # name at the scope exit, long after the temp is gone.
        if rhs in gen._owned_str_elem_vals:
            gen._owned_str_elem_vals.discard(rhs)
            if not _list_elements_ok(gen._cur_func_body, name):
                # The list owns its strings, but the program may hand an
                # element pointer out (`kept.append(parts[0])`), and the
                # element free would then dangle. Fail closed to the plain
                # `mojo_list_free`: a few bytes leak instead.
                owns_str_elems = False
            else:
                owns_str_elems = True
                gen._owned_str_elem_names.add(name)
        # A fresh STRING is owned only if no method call on it can hand back
        # the receiver itself (`t = s.strip()` may alias `s`): see
        # ownership_destruct.receiver_results_consumed.
        if gimple_ctypes.TypeLattice.is_cstr(gimple_ctypes._var_of(gen, name)) and not _string_uses_ok(gen._cur_func_body, name):
            candidates.discard(name)
            gen._owned_str_elem_names.discard(name)
            return
    ctype = _elem_name(gen.var_types.get(name))
    if not _container_keys_safe(gen, name, ctype):
        _drop_owned_candidate(gen, name)
        return
    # A non-empty literal was lowered with a stack-storage request
    # (`maybe_stack_alloc_owned_ctor`): consumed -> the value lives in that
    # storage and is torn down with `_destroy`; still pending -> nothing took
    # it, the value is an ordinary heap allocation and the request is dropped.
    on_stack = False
    if gen._literal_storage_ctype != '':
        on_stack = gen._literal_storage == '' and gen._literal_storage_ctype == ctype
        gen._literal_storage = ''
        gen._literal_storage_ctype = ''
    if on_stack:
        gen._owned_stack_allocated.add(name)
        push_fn = _owned_stack_push_runtime_fn(ctype)
        free_fn = _owned_destroy_runtime_fn(ctype)
        if push_fn == '' and ctype is not None and gimple_ctypes.TypeLattice.ends_in_star(ctype):
            # A stack-homed struct instance has nothing to tear down (no
            # buffers of its own are owned through it) and nothing to unwind:
            # record the name as handled and register no free.
            pushed.add(name)
            if name in gen._scope_armed:
                _scope_register(gen, name, '')
    else:
        if owns_str_elems and gimple_ctypes.TypeLattice.is_list(ctype):
            push_fn = 'mojo_cleanup_push_list_strs'
            free_fn = 'mojo_list_free_owned_strs'
        else:
            push_fn = _owned_push_runtime_fn(ctype)
            free_fn = _owned_free_runtime_fn(ctype)
        if push_fn == '' and ctype is not None and gimple_ctypes.TypeLattice.ends_in_star(ctype):
            # A struct instance (a constructor call of a vetted struct): a plain
            # heap block, torn down with free() and, on an exception, by a PTR
            # thunk. Vetting is the analysis table; here only its C type is
            # checked, because `_lower_call` marks only vetted constructors
            # fresh, which the declaration gate above already required.
            _base = ctype[:-2].strip()
            if (_base in gen._analysis_structs and _base in gen.struct_field_types) or gimple_ctypes.TypeLattice.is_cstr(ctype):
                # A struct instance or a heap string: a plain malloc block.
                push_fn = 'mojo_cleanup_push_ptr'
                free_fn = 'free'
    if push_fn:
        # `_cname(name)`, not `name`: `_declare_var` renames a local whose Mojo
        # name is a C keyword (`var unsigned = ...` in the stdlib's
        # test_range.mojo -> `_unsigned`) and records that in `_c_names`, so
        # every ordinary read/write goes through the renamed identifier. The
        # cleanup push is emitted from the OWNERSHIP analysis, which works in
        # Mojo-level names and never consulted `_c_names` — so it wrote
        # `mojo_cleanup_push_list (unsigned);`, and GCC read `unsigned` as the
        # type keyword: "expected expression before 'unsigned'". The free at
        # `_emit_owned_local_frees` below had the identical bug on the same
        # name.
        gen._rt_void(f"{push_fn}", [f"{gen._cname(name)}"])
        pushed.add(name)
        if name in gen._scope_armed:
            _scope_register(gen, name, free_fn)


def _emit_owned_local_frees(gen):
    """Emits a `mojo_*_free(name);` call for every name in
    `gen._owned_free_candidates` whose C type is currently known (via
    `gen.var_types`) to be one of the three boxed container types — called
    once per `return` statement (gimple_gen_stmts.py's
    `_gen_stmt_ReturnStmt`) and once more for a function's natural
    fallthrough exit (gimple_gen_funcs.py's `gen_func`), so a function
    with N return points gets its eligible locals freed on all N of them,
    consistent with `ownership_destruct.py`'s definite-assignment
    guarantee (assigned, and never escaped, on every path to every exit).
    A candidate whose type isn't resolved to one of the three container
    types by the time this runs (e.g. codegen hadn't reached its
    constructing assignment yet, or it inferred to something else) is
    silently skipped — this is a memory-usage improvement layered on top
    of an already-working compiler, never a step that may itself turn a
    correct program incorrect, so any uncertainty here resolves to "don't
    free" (today's pre-existing leak), not "free anyway"."""
    # sorted(): `_owned_free_candidates` is a plain Python `set` (from
    # ownership_destruct.py), whose iteration order depends on hash-seed
    # randomization — iterating it directly here made the ORDER of
    # emitted free calls (for a function with 2+ candidates) vary between
    # otherwise-identical process invocations. This is exactly the class
    # of bug `make bootstrap`'s byte-identity check exists to catch, and
    # it did: stage1-vs-stage2 `fire.ci` differed with this bug present.
    # A fixed, deterministic order is required output, not a style choice.
    # Direct attribute access — see `maybe_push_owned_local`'s identical
    # note just above for why `getattr(gen, ..., default)` must not be
    # used here.
    stack_allocated = gen._owned_stack_allocated
    freed = 0
    # Box names are not candidates: they are malloc'd in the prologue, before
    # `begin_function` rebuilds the candidate sets, so they are registered in
    # their own set and read here alongside them (see `_emit_mut_local_box_allocs`).
    for name in sorted(gen._owned_free_candidates | gen._owned_box_names):
        ctype = _elem_name(gen.var_types.get(name))
        # A stack-allocated candidate (Phase 6) must be torn down via
        # `_destroy` (buffer-only), never `_free` — the struct itself
        # lives in this function's own stack frame, not on the heap; see
        # this file's "Phase 6" section.
        if name in stack_allocated:
            runtime_fn = _owned_destroy_runtime_fn(ctype)
        elif name in gen._owned_closure_names:
            # A bound method and the environment it owns (see mojo_closure_free).
            runtime_fn = 'mojo_closure_free'
        elif name in gen._owned_env_names:
            # A nested `def`'s environment: a plain malloc block and NO bound
            # method, so a bare `free` -- see `register_nested_env_free`.
            runtime_fn = 'free'
        elif name in gen._owned_box_names:
            # A {mut}-captured local's heap box: a plain malloc block, freed
            # when `_no_closure_escapes` proved nothing built here outlives
            # the call -- see `_emit_mut_local_box_allocs`.
            runtime_fn = 'free'
        elif name in gen._owned_str_elem_names and gimple_ctypes.TypeLattice.is_list(ctype):
            # Decided at the DECLARATION, where the value was still the temp a
            # `_OWNS_STR_ELEMS` function returned; re-derived here from
            # `var_types` it would be indistinguishable from any other list,
            # and the wrong free either leaks the strings or frees borrowed
            # ones.
            runtime_fn = 'mojo_list_free_owned_strs'
        else:
            runtime_fn = _owned_free_runtime_fn(ctype)
            if runtime_fn == '' and _struct_ptr_owned(gen, name, ctype):
                runtime_fn = 'free'
        if runtime_fn:
            # `_cname(name)`, for the same reason as the cleanup push in
            # `_maybe_push_owned_local` — a keyword-named local is declared
            # under a renamed identifier and must be freed under it too.
            gen._rt_void(f"{runtime_fn}", [f"{gen._cname(name)}"])
            freed += 1
    # Block-scoped candidates still live at this exit (a `return` inside a
    # loop body, after the declaration): the same free, the same cancel.
    freed += _emit_scope_frees(gen, 0)
    # Cancel exactly the thunks this free just handled inline, so
    # mojo_raise's unwind (if this exact return/fallthrough is later
    # re-executed... it can't be, but see below) never double-frees them.
    # `freed` here always equals the number of this function's OWN
    # still-live pushes at this point: anything a callee itself pushed is
    # already cancelled by the time it returns (same invariant, applied
    # recursively), and this function has no try of its own to interleave
    # a nested checkpoint with (see `_is_free_eligible_function`) — so the
    # top `freed` entries on the global cleanup stack are provably these
    # candidates' own, in any order, cancel-by-count is exact rather than
    # merely conservative.
    if freed:
        gen._rt_void('mojo_cleanup_cancel_n', [f"{freed}"])


# ── Block-scoped destruction (doc/MEMORY.html §7.1) ─────────────────────────
#
# `ownership_destruct.analyze_scoped_locals` names the locals that a LOOP BODY
# owns: assigned once, from a constructor, as a direct child statement of the
# body, never escaping, and mentioned nowhere outside the body from that
# declaration on. Because the declaration is straight-line inside one block,
# every path that reaches the end of the body, or a `break`/`continue`/
# `return` lexically after it, has executed it — so the free needs no
# definite-assignment proof, only these three emission points:
#
#   1. the end of the body           -> `gen_loop_body` (falls through)
#   2. `break`/`continue`            -> `emit_loop_exit_frees`
#   3. `return` anywhere inside      -> `_emit_owned_local_frees`
#
# and an exception is covered by the same cleanup-thunk stack the function-
# level candidates use (a push at the declaration, a cancel at the free).
#
# FAIL-CLOSED by construction. A name is only freed if `gen_loop_body` ARMED it
# — i.e. lowered the very body it is declared in — so a loop lowering that has
# not been routed through `gen_loop_body` (the regex-scan helpers, the
# compile-time-unrolled comprehension loop) simply keeps today's behaviour: the
# container leaks, nothing is freed twice. `break`/`continue` free only the
# entries whose recorded loop depth equals the current `len(gen.loop_stack)`, so
# a `break` in an unhooked inner loop can never free an enclosing loop's locals.
# What `gen._scope_live*` records per declared name is the free function chosen
# AT THE DECLARATION (matching the thunk that was pushed), not re-derived at the
# exit from `var_types`, so the push and its cancel cannot disagree.

def _reset_scope_state(gen) -> None:
    """Per-function block-scope state. `_scope_live*` are parallel lists (name,
    loop depth at the declaration, free function or '' when nothing was
    pushed) in declaration order; `_scope_armed` is the set of names whose
    declaring body is being lowered right now."""
    gen._literal_storage = ''
    gen._literal_storage_ctype = ''
    # NOT `gen._cur_func_body`: that is the AST body BEING LOWERED, owned by
    # `_reset_func` (and by `begin_function`), not per-candidate-set state. Its
    # only two `reset_no_candidates` callers each call `_reset_func` on the
    # body they are about to lower immediately before, so resetting it here
    # did nothing but throw away the one piece of information the ownership
    # analysis needs about the function in progress -- a struct method's own
    # body became `[]`, which every "how is this local USED?" question then
    # answered vacuously, i.e. "no mention, so nothing can hold it, free it".
    gen._scoped_free_candidates = set()
    # The owned string accumulators (see `str_accumulator_store`). Per function,
    # so a lifted closure or a struct method starts with none, and the parent's
    # set is restored on the way out (emit_loops' lifted-closure save block).
    gen._str_accumulators = set()
    # The exception objects a handler fall-through may free (see
    # `mojo_exc_free` in runtime/fire_runtime.c). Per function, like the
    # accumulators above: names a handler binds only as a sanctioned read,
    # and the ids of handlers that bind no name at all.
    gen._exc_free_names = set()
    gen._exc_free_bare = []
    gen._scope_armed = set()
    gen._scope_live = []
    gen._scope_live_depth = []
    gen._scope_live_fn = []
    # Per-FUNCTION ownership state, reset here and NOT in `_reset_func`:
    # a lifted closure runs `_reset_func` in the middle of its parent, and the
    # parent's entries have to survive that intact (they are what the parent's
    # own scope exit frees). `_owned_str_elem_vals` is a table of temps but
    # belongs to the same decision as `_owned_str_elem_names` — a push and its
    # cancel must not disagree — so it moves with it.
    gen._owned_str_elem_names = set()
    gen._owned_str_elem_vals = set()
    gen._owned_closure_names = set()
    gen._owned_env_names = set()
    # See `begin_function`'s note: self-hosting cannot infer a set/list
    # field's element type from an assignment, only from this table.
    _fet = gen._field_elem_types.setdefault('GimpleGen', {})
    _fet['_scoped_free_candidates'] = 'char *'
    _fet['_str_accumulators'] = 'char *'
    _fet['_exc_free_names'] = 'char *'
    _fet['_exc_free_bare'] = 'char *'
    _fet['_scope_armed'] = 'char *'
    _fet['_scope_live'] = 'char *'
    _fet['_scope_live_fn'] = 'char *'
    _fet['_owned_str_elem_names'] = 'char *'
    _fet['_owned_str_elem_vals'] = 'char *'
    _fet['_owned_closure_names'] = 'char *'
    _fet['_owned_env_names'] = 'char *'
    _fet['_fresh_vals'] = 'char *'
    _fet['_fresh_str_tmps'] = 'char *'
    # Which of the above are SETS (the rest are lists): see `_set_elem_fields`.
    for _sf in ('_scoped_free_candidates', '_scope_armed', '_owned_str_elem_names',
                '_owned_str_elem_vals', '_owned_closure_names', '_owned_env_names',
                '_fresh_vals', '_fresh_str_tmps', '_exc_free_names'):
        gen._set_elem_fields.add(_sf)


def _scope_register(gen, name: str, fn: str) -> None:
    """Record that `name` is now live in the enclosing loop body, to be freed by
    `fn` (a runtime free/destroy function name) at every exit of that body."""
    gen._scope_live.append(name)
    gen._scope_live_depth.append(len(gen.loop_stack))
    gen._scope_live_fn.append(fn)


def _emit_scope_frees(gen, lo: int) -> int:
    """Emit the free of every live entry from index `lo` to the end (newest
    first) and return how many frees were emitted — the caller adds the
    matching `mojo_cleanup_cancel_n`. An entry whose declaration pushed no
    thunk has fn '' and is skipped, so frees and cancels always pair."""
    n = 0
    i = len(gen._scope_live) - 1
    while i >= lo:
        fn = gen._scope_live_fn[i]
        if fn != '':
            gen._rt_void(f"{fn}", [f"{gen._cname(gen._scope_live[i])}"])
            n += 1
        i -= 1
    return n


def _emit_scope_end(gen, mark: int) -> None:
    """Close a loop body: free what it declared (unless the body already ended
    in a jump/return, in which case every exit was handled where it happened)
    and forget those entries."""
    if len(gen._scope_live) <= mark:
        return
    if not gen._last_was_terminal:
        n = _emit_scope_frees(gen, mark)
        if n:
            gen._rt_void('mojo_cleanup_cancel_n', [f"{n}"])
    truncate_scope_live(gen, mark)


def truncate_scope_live(gen, mark: int) -> None:
    """Forget every scope registration made after `mark` WITHOUT emitting
    its free. `_emit_scope_end` is the normal close (it emits the frees
    first); a transactional lowering that rolls back its emitted lines uses
    this, because the registrations it made went with those lines."""
    gen._scope_live = gen._scope_live[:mark]
    gen._scope_live_depth = gen._scope_live_depth[:mark]
    gen._scope_live_fn = gen._scope_live_fn[:mark]


def gen_loop_body(gen, body: list) -> None:
    """THE way to lower the statements of a `for`/`while` body. Every loop
    lowering routes through here so block-scoped locals have exactly one place
    where their scope opens and closes (a body that declares none costs one
    set lookup)."""
    scoped = gen._scoped_free_candidates
    if not scoped:
        _bscope = _open_block_scope(gen)
        for s in body:
            gen.gen_stmt(s)
        _close_block_scope(gen, _bscope)
        return
    names: list = []
    for s in body:
        nm = _scope_decl_name(s)
        if nm != '' and nm in scoped:
            names.append(nm)
    mark = len(gen._scope_live)
    for nm in names:
        gen._scope_armed.add(nm)
        # A body can be lowered more than once (the dict-vs-list dynamic
        # dispatch lowers it once per arm): each lowering is its own emission
        # of the declaration, with its own storage, push and free.
        gen._owned_free_pushed.discard(nm)
        gen._owned_stack_allocated.discard(nm)
    _bscope = _open_block_scope(gen)
    for s in body:
        gen.gen_stmt(s)
    _close_block_scope(gen, _bscope)
    _emit_scope_end(gen, mark)
    for nm in names:
        gen._scope_armed.discard(nm)


def emit_loop_exit_frees(gen) -> None:
    """Call from `break`/`continue` lowering, before the jump: free the locals
    declared directly in the loop body being left (the entries recorded at the
    current loop depth, which are always the newest ones)."""
    if not gen._scope_live or gen._last_was_terminal:
        return
    cur = len(gen.loop_stack)
    end = len(gen._scope_live)
    lo = end
    while lo > 0 and gen._scope_live_depth[lo - 1] == cur:
        lo -= 1
    if lo == end:
        return
    n = _emit_scope_frees(gen, lo)
    if n:
        gen._rt_void('mojo_cleanup_cancel_n', [f"{n}"])


# ── Phase 6 (doc/OWNERSHIP_MODEL.md) — stack allocation ─────────────────
#
# Scope, deliberately narrow (directed to start here, ahead of Phases 4-5,
# 2026-09-15): only a Phase-3 candidate whose single constructing
# assignment is an EMPTY container literal/call (`{}`, `[]`, `set()`,
# bare `dict()`/`list()`/`set()` with no args) gets stack-allocated. This
# sidesteps reusing `_lower_dict_literal`/`_lower_list_literal`/
# `_lower_set_literal`'s much more involved non-empty-population logic
# (element-type inference, spread handling, per-element append dispatch)
# entirely — an empty container needs no population at all, just an
# `_init` call, and every subsequent statement that fills it in
# (`d[k] = v`, `lst.append(x)`) already works identically against a
# stack-backed `MojoDict *`/`MojoList *` as it does against a heap one,
# since those go through the exact same runtime setter calls either way.
# A non-empty-literal candidate (e.g. `l: List[Int] = [1]`, a real
# ownership_destruct.py-validated stdlib example) is simply NOT stack-
# allocated in this v0 — it keeps today's exact heap alloc + `mojo_*_free`
# behavior, tracked via `_owned_stack_allocated` staying empty for it, so
# nothing here can ever leak or double-free a case it doesn't explicitly
# handle: the "did this get stack-allocated" question always has a
# concrete, per-name answer, never an assumption.
#
# Verified safe to take `&<local struct>` here at all (this project's own
# history has a real precedent for `-fgimple` REJECTING address-taken
# locals — see `_seed_addressed_locals`/`general-mut-closure-capture-fix`
# in memory): confirmed empirically via `gcc -fgimple -fsyntax-only` that
# an ordinary, non-`__GIMPLE`-tagged function accepts this exact pattern
# (`MojoDict __d_storage; MojoDict * d; d = &__d_storage;`) while the
# identical code marked `__GIMPLE` does not. Phase-3 candidates only ever
# live in plain top-level functions — `_is_free_eligible_function`
# excludes any function containing a nested `def`/`lambda`/being itself
# `async`/a generator, and `gen_func`'s own top-level function header
# emission never applies the `__GIMPLE` tag at all (only struct methods
# and a few synthesized helpers do, via `gimple_gen_funcs.py`'s
# `_gen_struct_method`/`gimple_module_gen.py`'s `_alloc_<sn>` — neither of
# which Phase 3 ever computes candidates for; see `reset_no_candidates`
# above) — so this is unconditionally safe for every candidate this
# module can ever produce, not just the cases actually tested.

_OWNED_STACK_KIND = {
    'MojoDict *': ('mojo_dict_init', 'MojoDict'),
    'MojoList *': ('mojo_list_init', 'MojoList'),
    'MojoSet *':  ('mojo_set_init',  'MojoSet'),
}

def _owned_stack_init_fn(ctype: str) -> str:
    """`_OWNED_STACK_KIND[ctype][0]` as a `str`. Indexed and `_as_str`'d rather
    than unpacked from the dict's tuple value: the unpack boxes both slots once
    self-hosted, so the storage declaration printed the address of the struct
    name (`4344599392 _owned_storage1_items;`)."""
    return _as_str(_as_list(_OWNED_STACK_KIND[ctype])[0])


def _owned_stack_struct(ctype: str) -> str:
    """`_OWNED_STACK_KIND[ctype][1]` as a `str` — see `_owned_stack_init_fn`."""
    return _as_str(_as_list(_OWNED_STACK_KIND[ctype])[1])


def ann_container_ctype(gen, ann):
    """The container ctype a binding statement's OWN annotation names, when
    it names one of the three owned-stack container kinds; else None.

    `var s: Set[Int] = {}` — the annotation is the ground truth about what
    `s` is, and an EMPTY `{}` is evidence for no kind at all (an empty dict,
    list and set are equally "nothing"), so the destination's declared kind
    is what both the storage decision (`maybe_stack_alloc_owned_ctor` below)
    and the coercion (`gimple_ctypes.reify_empty_container_literal`) have to
    build. Resolving the annotation to `MojoDict *` because the literal's own
    default lowering is a dict is what made `s.add(i)` a silent no-op on a
    `MojoDict` header and the variable print `{}` forever. A non-container
    annotation, or one this codegen cannot resolve, answers None and leaves
    every existing decision exactly as it was.

    Lives here, beside the `_OWNED_STACK_KIND` table whose keys it is
    restricted to, because that table is the whole answer: the question is
    only ever "is this annotation one of the three container kinds this
    feature stack-allocates?", and both consumers (the storage decision and
    the `AssignStmt` ctype override) ask it from different modules."""
    if not isinstance(ann, str) or not ann:
        return None
    try:
        _ct = gen._resolve_type(ann)
    except Exception:
        return None
    return _ct if _ct in _OWNED_STACK_KIND else None


_OWNED_DESTROY_RUNTIME_FN = {
    'MojoDict *': 'mojo_dict_destroy',
    'MojoList *': 'mojo_list_destroy',
    'MojoSet *':  'mojo_set_destroy',
}


def _owned_destroy_runtime_fn(ctype) -> str:
    """`_OWNED_DESTROY_RUNTIME_FN.get(ctype)` — see `_owned_free_
    runtime_fn`'s docstring for why this can't be a dict `.get()` call
    under self-hosting."""
    if gimple_ctypes.TypeLattice.is_dict(ctype):
        return 'mojo_dict_destroy'
    if gimple_ctypes.TypeLattice.is_list(ctype):
        return 'mojo_list_destroy'
    if gimple_ctypes.TypeLattice.is_set(ctype):
        return 'mojo_set_destroy'
    return ''

_OWNED_STACK_PUSH_RUNTIME_FN = {
    'MojoDict *': 'mojo_cleanup_push_dict_stack',
    'MojoList *': 'mojo_cleanup_push_list_stack',
    'MojoSet *':  'mojo_cleanup_push_set_stack',
}




def _vetted_struct_ctor_name(gen, value) -> str:
    """`S` when `value` is a constructor call `S(...)` of a struct the ownership
    analysis vetted (its `__init__` retains nothing, no base class) and whose
    layout codegen knows; '' otherwise.

    `S` is resolved through `gen._struct_import_aliases` FIRST, exactly as
    `_lower_call` resolves it, because this reservation is frame storage for
    the instance THAT constructor builds and the two have to name the same
    struct. A name reached through an alias (`Alias = mod.Thing`, or
    `from mod import Thing as Alias`) resolves to the aliased struct here and
    to the same one in the constructor; resolving it in only one of the two
    emits a reservation nothing ever initialises, typed after a struct the
    function does not build — and when the alias happens to be spelled like a
    struct type in the same translation unit (`Lit` for both
    `mojo/middle/offload.py`'s local alias and `ast_rewriter.py`'s class),
    the local shadows the type and gcc rejects the declaration outright
    (`expected ';' before '_owned_storage2_node'`)."""
    if not (isinstance(value, CallExpr) and isinstance(value.func, IdentExpr)):
        return ''
    sname = _struct_import_alias(gen, _as_str(value.func.name))
    if sname in gen._analysis_structs and sname in gen.struct_field_types \
            and sname not in gen._dict_subclass_structs \
            and sname not in gen._list_subclass_structs:
        # The dict/list-subclass exclusions: their hidden `_data` backing
        # container is allocated by `_alloc_<S>` (heap), which the frame-
        # storage reservation below bypasses — a stack-homed subclass
        # instance would carry a NULL (or leaked) backing store. Keep them
        # on the ordinary heap-ctor path, exactly as dict subclasses are.
        return sname
    return ''


def maybe_stack_alloc_owned_ctor(gen, name: str, value, ann=None) -> bool:
    """Call from gimple_gen_stmts.py's central `gen_stmt` dispatcher
    BEFORE lowering a `VarDecl`/single-target `AssignStmt` normally (a
    plain identifier `name` bound to `value`) — returns True if it fully
    handled the statement (stack-allocated `name`), in which case the
    caller must SKIP its own normal lowering of this statement entirely;
    False means "not applicable, lower it normally" (not a candidate, not
    an empty-constructor shape, or — belt-and-suspenders — already
    handled, which single static assignment should make impossible).

    `ann` is the binding statement's OWN type annotation, and BOTH of the
    things this path decides from it exist because this path handles the
    statement WHOLE: the two ordinary statement paths in
    gimple_gen_stmts.py never see a binding this function claims.

    * The CONTAINER KIND. `_empty_ctor_ctype` answers `MojoDict *` for every
      `{}` because `{}` is a dict DISPLAY — the right answer for a display,
      the wrong one for `var s: Set[Int] = {}`, where the storage allocated
      here, the C type the variable is declared with, and the runtime
      push/destroy pair all followed the display: `s.add(i)` became a no-op
      against a `MojoDict` header and `print(s)` said `{}` no matter what
      was added. An empty literal is evidence for NO kind, so the
      declaration's own annotation decides (`ann_container_ctype` above) —
      the same premise `reify_empty_container_literal` is built on for the
      non-stack-allocated path.

    * The ELEMENT TYPE (`_annotation_container_elem_type` in
      mojo/middle/stmts_shared.py). So `kept: List[String] = []` — the shape
      that IS stack-allocated, because `[]` is an empty constructor — lost
      the one piece of type information its own annotation carried, and a
      list filled only from a callee read back as ints
      (CODEGEN_list_of_string_read_as_int_when_filled_in_a_callee,
      closed and removed with the annotation-seeding fix)."""
    # Direct attribute access — see `maybe_push_owned_local`'s note.
    candidates = gen._owned_free_candidates
    if name not in candidates and name not in gen._scope_armed:
        return False
    pushed = gen._owned_free_pushed
    if name in pushed:
        return False
    ctype = _empty_ctor_ctype(value)
    _ann_ct = ann_container_ctype(gen, ann) if ctype is not None else None
    if _ann_ct is not None:
        ctype = _ann_ct
    _kind = ctype if ctype is not None else _literal_ctor_ctype(value)
    if _kind is not None and not _container_keys_safe(gen, name, _kind):
        _drop_owned_candidate(gen, name)
        return False
    if ctype is None:
        # A NON-EMPTY literal (`[1, 2, i]`, `{"a": 1}`, `{1, 2}`) keeps its own
        # element-type inference and per-element population, so it is not
        # lowered here; instead this reserves stack storage and posts a
        # request that the literal's own lowering consumes at entry
        # (`emit_container_new`), turning its `mojo_*_new()` into an `_init` of
        # this storage. `maybe_push_owned_local` runs right after the
        # statement and finishes the job — or, if the request was never
        # consumed (some other lowering path took the value), falls back to the
        # ordinary heap candidate. Returns False: the caller lowers normally.
        lit = _literal_ctor_ctype(value)
        if lit is None:
            # A constructor call of a vetted struct: reserve frame storage for
            # the instance the same way (consumed by `_lower_struct_constructor`).
            _sname = _vetted_struct_ctor_name(gen, value)
            if _sname == '':
                return False
            gen.temp_counter += 1
            gen.decls.append(f"  {_sname} _owned_storage{gen.temp_counter}_{name};")
            gen._literal_storage = f'_owned_storage{gen.temp_counter}_{name}'
            gen._literal_storage_ctype = f"{_sname} *"
            return False
        _struct = _owned_stack_struct(lit)
        gen.temp_counter += 1
        gen.decls.append(f"  {_struct} _owned_storage{gen.temp_counter}_{name};")
        gen._literal_storage = f'_owned_storage{gen.temp_counter}_{name}'
        gen._literal_storage_ctype = lit
        return False
    init_fn = _owned_stack_init_fn(ctype)
    struct_name = _owned_stack_struct(ctype)
    gen.temp_counter += 1
    storage = f'_owned_storage{gen.temp_counter}_{name}'
    gen.decls.append(f"  {struct_name} {storage};")
    gen._rt_void(f"{init_fn}", [f"&{storage}"])
    gen._declare_var(name, ctype,
                     _annotation_container_elem_type(gen, ann, ctype))
    build.assign(gen, f'{gen._write_dest(name)}', f'&{storage}')
    push_fn = _OWNED_STACK_PUSH_RUNTIME_FN[ctype]
    gen._rt_void(f"{push_fn}", [f"{gen._cname(name)}"])
    pushed.add(name)
    gen._owned_stack_allocated.add(name)
    if name in gen._scope_armed:
        _scope_register(gen, name, _owned_destroy_runtime_fn(ctype))
    return True


# ── Public entry points — the ONLY things gimple_gen_funcs.py/
# gimple_gen_stmts.py should call for this feature. Everything above this
# line (the eligibility check, the candidate analysis, the runtime-
# function table, `gen._owned_free_candidates` as the storage attribute)
# is a private implementation detail of THIS module; a caller needing a
# behavior change here should never need to know that attribute name or
# reach past these public entry points. Keeping the whole feature's logic
# in this one file (this section plus the private helpers just above it) —
# not spread across the two codegen files that merely call in at the two
# points they naturally own (a function's start, and each return
# statement) — is deliberate, per doc/OWNERSHIP_MODEL.md's engineering
# standard for this project's own code, not just the Mojo semantics it
# implements.

def begin_function(gen, fn) -> None:
    """Call once, in gimple_gen_funcs.py's `gen_func`, before lowering
    `fn`'s body. Must run before any statement is lowered, since
    `emit_return_frees` below needs the result available at every
    `return` encountered DURING that lowering, not just after it.

    The `_field_elem_types` line below is LOAD-BEARING, not stylistic.
    `_owned_free_candidates` is assigned here from a value returned by a
    long call chain (`ownership_destruct.py`'s `_FuncFacts.candidates()`
    -> `analyze_function()` -> `_definitely_assigned()` ->
    `_compute_owned_free_candidates()`), and every hop in that chain now
    has its OUTER return type correctly annotated `-> set` — but this
    self-hosted compiler has no general mechanism that carries a
    container's ELEMENT type across a `self.field = <call result>`
    assignment (`_field_elem_types`, the mechanism that WOULD carry it,
    is only ever populated by `.append()`/`.add()` call sites that
    already know they're writing through a tracked struct field — see
    gimple_gen_methods.py — never by a plain assignment). Left unset,
    every later read of this field (`_emit_owned_local_frees`'s
    `sorted(gen._owned_free_candidates)` loop) defaulted its elements to
    the generic `int64_t` fallback and segfaulted downstream (`gen.
    var_types.get(name)` handed a raw boxed pointer mislabeled as an
    int to a string-keyed dict lookup — confirmed via lldb: `strcmp`
    with a NULL operand inside `mojo_dict_get_int`). `_owned_free_
    candidates`'s elements are ALWAYS local-variable-name strings, an
    invariant of `ownership_destruct.py`'s own algorithm (never anything
    else), so hardcoding this one field's element type here — the exact
    established pattern `.append()`'s own propagation already uses,
    just triggered manually instead of automatically at the one
    assignment site automatic propagation can't reach — is correct
    permanently, not a one-off workaround for today's specific bug."""
    gen._owned_free_candidates = (_compute_owned_free_candidates(fn, gen._analysis_funcs, gen._analysis_structs)
                                  | _compute_closure_candidates(fn))
    gen._field_elem_types.setdefault('GimpleGen', {})['_owned_free_candidates'] = 'char *'
    gen._owned_free_pushed = set()
    gen._owned_stack_allocated = set()
    _reset_scope_state(gen)
    gen._str_accumulators = _compute_str_accumulators(fn)
    gen._exc_free_names = _compute_exc_free_names(fn)
    gen._exc_free_bare = _compute_exc_free_bare(fn)
    gen._cur_func_body = fn.body
    gen._int_keyed_dicts = _compute_int_keyed_dicts(fn)
    gen._scoped_free_candidates = _compute_scoped_free_candidates(fn, gen._owned_free_candidates, gen._analysis_funcs, gen._analysis_structs)
    # A lambda local declared in a LOOP BODY is owned by the body, on the same
    # terms as a container local there (`analyze_scoped_locals`' credit: its one
    # binding is a direct child statement of the body and the name is mentioned
    # nowhere outside it), so the same arming and the same three exit points
    # apply. Computed from the same body, so the two sets cannot disagree.
    gen._scoped_free_candidates = (gen._scoped_free_candidates
                                   | _compute_scoped_closure_candidates(fn, gen._owned_free_candidates)
                                   | _compute_scoped_fresh_closure_candidates(fn, gen._fresh_closure_returning))


def reset_no_candidates(gen) -> None:
    """Call once, before lowering any OTHER function-like body that shares
    `gen.gen_stmt`'s statement dispatcher (and therefore
    `_gen_stmt_ReturnStmt`/`emit_return_frees`) but that this feature
    doesn't (yet) analyze — currently `gimple_gen_funcs.py`'s
    `_gen_struct_method` and `_gen_toplevel`. Without this, `emit_return_
    frees` runs against WHATEVER `_owned_free_candidates`/`_owned_free_
    pushed` a PREVIOUSLY processed ordinary function (the one and only
    thing that calls `begin_function`) left behind — a real, confirmed
    bug found 2026-09-15 investigating Phase 6: a struct method sharing a
    local's bare NAME with an unrelated free function's genuine Phase-3
    candidate got that stale candidate's `mojo_*_free` silently spliced
    into ITS OWN return, freeing a value that had just escaped via
    `self.field = local` two lines earlier — confirmed via `lldb`/
    `MallocScribble` as a real, reproducible use-after-free (segfault),
    not just a theoretical risk. `reset_no_candidates` is intentionally
    the ONLY option here (as opposed to running the real analysis on
    method/toplevel bodies) — Phase 3 doesn't support methods yet (see
    `_is_free_eligible_function`'s docstring), so the safe, correct
    behavior for them today is exactly zero candidates, not stale ones."""
    gen._owned_free_candidates = set()
    gen._owned_free_pushed = set()
    gen._owned_stack_allocated = set()
    gen._int_keyed_dicts = set()
    _reset_scope_state(gen)


def register_nested_env_free(gen, def_name: str, env_var: str,
                             owner_body=None) -> None:
    """Take ownership of the environment a nested `def` just allocated, when
    the enclosing function's body proves it cannot escape.

    `_alloc_<name>_env()` is a `malloc` per nested `def` STATEMENT, and
    nothing freed it: `def helper(n): def inner(x): return x + n; return
    inner(1)` measured +16 B/iteration (3.06 MB at 100k, 7.64 MB at 400k) in
    that probe. There
    is no `MojoBoundMethod` and no `_reg_bound_method` entry here (the call
    sites are DIRECT — `helper_inner (_env_inner, 1)`), so the teardown is a
    bare `free` and the unwind entry is `mojo_cleanup_push_ptr`, NOT
    `mojo_closure_free`, which would read two words of a `helper_inner_env *`
    as a bound method.

    `ownership_destruct.nested_def_env_owned` is the whole ownership
    question; everything here is the wiring, and it is the same wiring
    `_maybe_push_owned_local` does for a capturing lambda's value — register
    the name, push the thunk at the declaration, let `emit_return_frees` and
    `emit_fallthrough_frees` free and cancel it. Deliberately NOT
    scope-registered: the env var is function-scoped
    (`gen._declare_var` at the nested-`def` STATEMENT), so there is no loop
    body to register against and the `break`/`continue` half of the block
    machinery does not apply.

    Fail-closed: an unprovable body leaves the name unregistered, which is
    today's leak and never a double free.
    """
    # `owner_body` is the body of the function this nested `def` is a
    # STATEMENT of, captured by the caller before anything was lifted -- see
    # `_gen_stmt_FunctionDef`'s note on why it cannot be `gen._cur_func_body`.
    # `owner_body is None` means the caller had no body to speak for, and no
    # proof is no free.
    if owner_body is None:
        return
    if not ownership_destruct.nested_def_env_owned(owner_body, _as_str(def_name)):
        return
    gen._owned_env_names.add(env_var)
    gen._owned_free_candidates.add(env_var)
    gen._owned_free_pushed.add(env_var)
    gen._rt_void('mojo_cleanup_push_ptr', [f"{gen._cname(env_var)}"])


def emit_return_frees(gen) -> None:
    """Call at the top of gimple_gen_stmts.py's `_gen_stmt_ReturnStmt`,
    before anything else in that function runs (see that call site for
    why it's safe to run unconditionally before evaluating the returned
    expression)."""
    # Direct attribute access — see `maybe_push_owned_local`'s note.
    if gen._owned_free_candidates or gen._owned_box_names or gen._scope_live:
        _emit_owned_local_frees(gen)


def emit_fallthrough_frees(gen, fn) -> None:
    """Call once in `gen_func`, immediately after lowering every statement
    in `fn`'s body, before anything else (the `main`-specific implicit-
    return patch, assembling the final `lines` list) runs. A no-op unless
    `fn` both has eligible candidates AND can actually fall off its own
    end (see `_function_has_reachable_fallthrough` — a function whose
    every path already returns has nothing left for this to do; whatever
    follows in `gen.body_lines` would be unreachable C)."""
    # Split into two plain `if`s rather than one `and` expression —
    # self-hosted codegen for a boolean `and` combining a SET truthiness
    # check (LHS) with a plain int/bool result (RHS,
    # `_function_has_reachable_fallthrough`) was found to miscompile:
    # `mojo_set_len` ended up called with the RHS's own 0/1 result
    # instead of the LHS set pointer (confirmed via lldb: `mojo_set_len`
    # crashed with x0=1, i.e. it was handed the boolean `True`, not a
    # real MojoSet*). Two nested `if`s side-step whatever code path
    # combines mixed-type `and` operands.
    # Direct attribute access — see `maybe_push_owned_local`'s note.
    if not gen._owned_free_candidates:
        if not gen._owned_box_names:
            return
    if not _function_has_reachable_fallthrough(fn):
        return
    _emit_owned_local_frees(gen)
