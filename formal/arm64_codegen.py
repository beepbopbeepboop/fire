#!/usr/bin/env python3
"""ARM64 code generator for the formal path — consumes fire_compiler's AST.

Maps fire_compiler nodes (the project's real AST; fire_compiler.py is the
single source of truth) to ARM64 machine code using AAPCS64:
- First arg: X0
- Return value: X0
- Callee-saved locals: first 10 names in X19..X28; overflow spills to
  stack slots at the top of the fixed scratch region
- Frame pointer: X29
- Link register (return addr): X30
- Stack grows down from high address

Ported from /Users/mrs/net/chatgpt/claude/formal/compiler/arm64_codegen.py
and re-targeted from that toy project's mini-AST onto fire_compiler nodes.
Proof generation is intentionally NOT wired up yet.
"""

from formal.arm64 import *
from formal.type_vocab import (IntType, DEFAULT_INT_TYPE, function_var_types,
                          common_type, infer_expr, resolve, cmp_signed,
                          parse_type_name, _range_args, TYPE_NAMES,
                          STRING_TYPE_NAMES, DICT_TYPE_NAMES,
                          DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES,
                          BOOL_TYPE_NAMES)

import collections
import os

import fire_compiler as F
import mojo.middle.comptime as comptime_eval
from formal import model as M
from formal import monomorph
from mojo.middle.boundnames import (
    bound_names_in_order, _lbn_target_names,
)

# Fixed per-function scratch above the saved-pair area. 8160 = 2×4080
# (each fits an imm12 SUB/ADD; a single imm12 maxes at 4095). Grows the
# blob/spill region past the old 4032 cap that large functions exhausted
# mid-expression (list concat / comprehension reserves left 0 free).
#
# The VALUE is `formal/model.py::ARM64_CONTAINER_BUDGET` — the same number the
# other backend's budget is, and the smaller of the two decides anything that
# has to hold on both machines, so a corpus or a message here reads the tree's
# one copy rather than repeating a literal that x86-64 does not share. 131072 =
# 32 << 12, which is what makes it one scaled imm12 instruction (see
# `_emit_imm_shift12`).
_SCRATCH = M.ARM64_CONTAINER_BUDGET
_SCRATCH_CHUNK = 4080

#: Darwin's `SYS_write`, the number the raw-`svc` writers put in x16.
#: It is a named constant rather than a literal at each site because the sibling
#: `SYS_exit` at `_emit_exit` writes the same register with `1` written out, and
#: two spellings of "which syscall is this" in one file is how the wrong one gets
#: used — a raw `svc` has no symbol to catch it.  From `sys/syscall.h`; the
#: number is the same on arm64 and x86-64 Darwin, which is why the same text
#: works on both backends.
DARWIN_SYS_WRITE = 4
DARWIN_SYS_EXIT = 1

#: Linux `__NR_exit_group` on arm64 (asm-generic/unistd.h): the number the
#: ELF startup stub loads into X8 before its `svc #0`. The Linux arm64
#: syscall convention is X8 = number, X0..X7 = arguments, `svc #0` — a
#: different register AND a different immediate from the Darwin trap above
#: (X16, `svc #0x80`), which is why the ELF tail cannot reuse `_emit_exit`'s
#: spelling. `exit_group` (94) rather than `exit` (93) for the reason the
#: x86-64 twin states at its `LINUX_SYS_EXIT_GROUP`: it is what glibc's
#: `exit` issues.
LINUX_SYS_EXIT_GROUP = 94

# `RLIMIT_STACK` — the `getrlimit(2)` SELECTOR whose soft limit is how much
# stack the process may use — lives in `model.RLIMIT_STACK` rather than here:
# both backends' startup stubs read it, and a copy in each module is how they
# came to disagree about the arm64 threshold once already. See
# `_emit_stack_floor_init` for the read and `model.STACK_FLOOR_MARGIN_BYTES` for
# the measurement behind the budget.


# ── IEEE-754 binary64 ─────────────────────────────────────────────────────
#
# A `double` on this backend is ONE 64-bit word holding its bit pattern, in the
# general register file between operations and in V0/V1 only ACROSS one.  The
# encoders are `formal/arm64.py`'s; what is here is when each is emitted and,
# for the compare, which condition reads it.
#
# **The scratch pair is V0/V1 and that is a claim about the ABI.**  AAPCS marks
# V0..V7 caller-saved, so a window that spans a call would be wrong; the two
# operands are separated into X0/X1 through the stack FIRST, exactly as
# `_emit_binop`'s integer path does, and only then moved into the V file — so
# neither operand is in a caller-saved register across a call.  D0/D1 are then
# dead within one instruction.
#
# **The compare's conditions are not the integer ones**, and the reason is that
# an unordered compare sets `NZCV = 0011` — so `HI` and `CS` are TRUE for it and
# `a > b` (an `HI` condition) would be true for a NaN, where CPython says false.
# Every condition below is chosen so that UNORDERED reads as FALSE, which is
# CPython's rule for all four ordering comparisons; `formal/model.py` decides
# WHICH reading each operator means, and this table is only how arm64 spells a
# reading.  `mi` is `N==1` and `ls` is `C==0 or Z==1`, and both are false when
# the sign flag is clear and carry is set, which is exactly the unordered case.
ARM64_FLOAT_READINGS = {
    M.FLOAT_LT: "mi",
    M.FLOAT_LE: "ls",
    M.FLOAT_EQ: "eq",
    M.FLOAT_NE: "ne",
}


# The ONE CodegenError both backends raise (formal/model.py), bound here under
# the name this module has always used. It used to be a class defined right
# here, and defining a second one with the same name is not a harmless
# duplicate: every consumer catches the refusal by class identity, so the
# x86-64 backend's copy was a class nobody caught and its refusals escaped
# `fire.py` as raw tracebacks instead of diagnostics.
CodegenError = M.CodegenError

_CALLEE_SAVED = [19, 20, 21, 22, 23, 24, 25, 26, 27, 28]

# How many arguments AAPCS passes in registers: X0..X7. Named once and used by
# BOTH ends of the convention (the callee's prologue and `_emit_call`), because
# the two are one fact and a program that is refused at one end and silently
# truncated at the other is the bug this constant exists to prevent.
#
# The x86-64 backend has its own (`ARG_REGS`, six of them) for the same reason:
# the limit is the platform's, not the language's, and it belongs in the
# backend. What is NOT the backend's is what to do past the limit, and both
# refuse.
_ABI_ARG_REGS = 8

# The argument registers BY NAME, in argument order.  `_ABI_ARG_REGS` is the
# count and the call path uses register NUMBERS (the encoders take numbers);
# the startup stub is the one site that materializes a literal into an
# argument register, and `_emit_mov_imm` takes a name.  x86-64's counterpart
# is `formal/x86_64.py`'s `ARG_REGS`, and it is here for the same reason it is
# there: the register file is the platform's, not the language's.
_ARG_X_REGS = ("X0", "X1", "X2", "X3", "X4", "X5", "X6", "X7")

# How many incoming arguments this backend passes IN TOTAL — eight in registers
# plus a stack area for the rest.  AAPCS has a stack convention and it is
# implemented, not refused: argument `8 + k` lives at `[SP + 8k]` as the callee
# enters, so a ninth argument is an ordinary load from the caller's frame rather
# than a hole.  The refusal that used to sit at `_ABI_ARG_REGS` on both ends was
# true about the register count and wrong about the consequence: it meant
# `struct.pack("<IIQQQQQQ", v0..v7)` could not reach its own module's documented
# "a format I cannot serve returns an empty list" contract.  That filing is
# deleted — it asked for exactly this and for the same convention against
# x86-64's register file, which `formal/x86_64_codegen.py` now has too, so the
# two backends are the one number rather than two.
#
# The bound is a FRAME bound and not an ABI one: every parameter past the
# eighth needs a home (a callee-saved register or a spill slot), and the spill
# area is finite.  Sixteen stack arguments is far past any call in this corpus
# and well inside `_SCRATCH`, so the number is a backstop rather than a design
# choice.
_MAX_INCOMING_ARGS = 24

# The labels `Arm64Emitter._emit_float_repr_helper` lays down, named so
# `compile()` can keep them out of `info["labels"]` the way the per-definition
# labels are kept out: the helper is the compiler's, not the program's, and a
# reader of that map asks for one address per program name.
_FLOAT_REPR_HELPER_LABELS = (
    "fr_zero_or_general", "fr_inf", "fr_inf_pos", "fr_zero", "fr_zero_pos",
    "fr_copy", "fr_copy1", "fr_ret", "fr_general", "fr_scan", "fr_found",
    "fr_parse", "fr_parse_done", "fr_inc_dot", "fr_sig_test", "fr_store",
    "fr_set_p", "fr_inc_sig", "fr_set_e", "fr_set_dot", "fr_set_q", "fr_exp",
    "fr_exp_m", "fr_exp_d", "fr_pnxt", "fr_fix_e", "L_e_pos", "L_sci_test",
    "L_fix_frac", "L_write_sign", "L_nosign", "fr_sci", "L_sci_d", "L_sci_e",
    "L_exp_neg", "L_ae", "L_ae_ok", "L_exp2", "L_tail", "L_fix_body",
    "L_fix_neg", "L_fix_pos", "L_fz", "L_fd", "L_fd1", "L_c1", "L_dot",
    "L_c2", "L_fix_zeros", "L_d", "L_z", "L_zz", "L_dot0",
)

# The local a frame-returning function keeps the CALLER'S block address in.
# A name rather than a dedicated register, so the word goes through the same
# register-or-spill-slot home every other local has; the leading underscores
# keep it out of any name the source can spell, and the reason it is not one of
# those is the same reason `_SCRATCH` is a constant: a source that binds this
# name must not be able to reach the convention's own state.
_SRET_LOCAL = "__sret_block"

# The local a one-field MUTATOR keeps the ADDRESS of its caller's one-word cell
# in, for the same reason `_SRET_LOCAL` exists: the word has to live somewhere
# the body cannot name, and it has to survive from the prologue — where the
# callee reads the receiver out of the cell — to every exit, where it writes the
# receiver back. `_recv_ref_receiver` names the receiver itself; this names the
# pointer to the cell holding it, and the two are read in that order at each
# exit (`model.receiver_writeback_name` is the rule).
_RECV_CELL_LOCAL = "__receiver_cell"

# The for/comprehension target tree parser is `model.for_target_tree`
# (`fire_compiler.for_target_tree`), read as `M.for_target_tree` so the two
# formal backends and the register allocator cannot disagree about how a
# target's groups nest.
def _collect_var_names(f: F.FunctionDef) -> list:
    """Parameters first, then locals in order of first assignment.

    Statement-level names come from the shared middle-end walk
    (`mojo.middle.boundnames`) — same structure GIMPLE's
    `_lbn_locally_bound_names` uses. Formal only adds MemberExpr field-slot
    keys on top (scalar replacement; backend-specific, not middle-end)."""
    names = bound_names_in_order(f.body, f.params)
    # A name the function declares `global` is NOT a local of it, whatever the
    # assignment walk said: `global G; G = G + 1` assigns G, so the walk reports
    # it bound, and giving it a register here would make the function keep TWO
    # homes for one word — a register, which the emitter would read back as the
    # current value, and the `__DATA` slot, which is where the module's value
    # lives. Which one a read picked would decide the program's answer, and the
    # two architectures would not have to pick the same one.
    module_globals = M.global_names_bound_in(f)
    if module_globals:
        names = [n for n in names if n not in module_globals]
    seen = set(names)

    # `h.x` for a frame receiver is a SLOT IN MEMORY, not a local: the value
    # lives at `[h, #8k]` and is loaded by `_load_var`. Allocating a register
    # for it would waste one of the ten callee-saved registers on a name nothing
    # ever stores, and push every other local one step closer to a spill slot.
    frame_slots = getattr(f, "_frame_slots", None) or {}
    frame_holders = getattr(f, "_frame_holders", None) or set()

    def add(name):
        # A chain DEEPER than a frame slot gets no register home either. It is
        # a field of a field, which the build pass refuses and `_emit_expr`
        # refuses again; giving it a register would mean a relaxed refusal
        # turned into a MOV of a register nothing ever wrote, which is quieter
        # than the crash it replaced. The cost of excluding it is one callee-
        # saved register, which is the cheaper of the two mistakes.
        if isinstance(name, str) and name not in seen \
                and name not in frame_slots \
                and not ("." in name
                         and name.split(".", 1)[0] in frame_holders):
            seen.add(name)
            names.append(name)

    # MemberExpr field slots (IdentExpr-rooted chains only). Separate full
    # walk so Try/With/Match bodies and expression positions are covered —
    # the shared assign-target walk does not invent slot keys.
    def walk_members(node):
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, F.MemberExpr):
            key = _member_slot_key(node)
            if key is not None:
                add(key)
                return
            walk_members(node.obj)
            return
        if isinstance(node, F.CallExpr):
            # Callee path is a symbol, not a value slot; only args matter.
            for a in node.args or []:
                walk_members(a)
            for _k, v in (node.kwargs or []):
                walk_members(v)
            return
        if isinstance(node, F.AssignStmt):
            if isinstance(node.target, F.MemberExpr):
                walk_members(node.target)
            elif isinstance(node.target, F.TupleExpr):
                for el in node.target.elements:
                    if isinstance(el, F.MemberExpr):
                        walk_members(el)
            walk_members(node.value)
            return
        if isinstance(node, F.AugAssignStmt):
            if isinstance(node.target, F.MemberExpr):
                walk_members(node.target)
            walk_members(node.value)
            return
        if hasattr(node, "__dataclass_fields__"):
            for fname in node.__dataclass_fields__:
                if fname in ("line", "col"):
                    continue
                val = getattr(node, fname, None)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, tuple):
                            for x in item:
                                walk_members(x)
                        else:
                            walk_members(item)
                elif isinstance(val, tuple):
                    for x in val:
                        walk_members(x)
                else:
                    walk_members(val)

    walk_members(f.body)

    # Loop-bound flags, one per name `model.loop_bound_flags` flags: a `for`
    # whose range is a run-time fact binds its target only if it runs, so the
    # image carries a word per such name — zero at entry, set by every store
    # of the name, and branched on at a read that may be unbound. Backend-local
    # like the loop temps: the name is not in the source, so it goes through
    # the same append-only path rather than the bound-name walk. The ORDER is
    # `sorted` because `_emit_function` derives the same name from the same
    # call, and a name whose position depends on set iteration order would be
    # a different local on the two reads of the same function.
    flags = M.loop_bound_flags(f)
    if flags:
        for i, name in enumerate(sorted(flags)):
            lb = f"_lb{i}"
            if lb not in seen:
                seen.add(lb)
                names.append(lb)

    # for-in (non-range) loop control temps: one index + one blob-pointer
    # register per nesting depth. Backend-local (register allocation only);
    # not middle-end bound names. Depth accounting matches `_emit_for_list`:
    # enter a for-not-range at depth d, walk its body at d+1; a range()
    # for does not consume a depth. Returns (saw_for_in, max_depth).
    def walk_for_temps(stmts, depth: int, acc: list) -> None:
        for s in stmts or []:
            if isinstance(s, F.ForStmt):
                if _range_args(s.iterable) is None:
                    acc[0] = True
                    acc[1] = max(acc[1], depth)
                    body_d = depth + 1
                else:
                    body_d = depth
                walk_for_temps(s.body, body_d, acc)
                walk_for_temps(s.else_body, body_d, acc)
            elif isinstance(s, F.IfStmt):
                walk_for_temps(s.then_body, depth, acc)
                for _c, body in (s.elifs or []):
                    walk_for_temps(body, depth, acc)
                walk_for_temps(s.else_body, depth, acc)
            elif isinstance(s, F.WhileStmt):
                walk_for_temps(s.body, depth, acc)
                walk_for_temps(s.else_body, depth, acc)
            elif isinstance(s, F.TryStmt):
                walk_for_temps(s.body, depth, acc)
                for h in (s.handlers or []):
                    walk_for_temps(h.body, depth, acc)
                walk_for_temps(s.else_body, depth, acc)
                walk_for_temps(s.finally_body, depth, acc)
            elif isinstance(s, F.WithStmt):
                walk_for_temps(s.body, depth, acc)

    acc = [False, -1]
    walk_for_temps(f.body, 0, acc)
    if acc[0]:
        for i in range(acc[1] + 1):
            add(f"_fi{i}")
            add(f"_fb{i}")

    # Comprehension generator loops: one index + one blob-pointer temp per
    # nesting depth (`_ci{d}`/`_cb{d}`), independent of for-list depths so a
    # comprehension inside a for (or vice versa) cannot alias temps.
    def walk_compr_temps(node, depth: int, acc: list) -> None:
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, list):
            # A statement list is what this is called with (`f.body`), and a
            # list has no __dataclass_fields__, so without this the walk
            # returned immediately and NO comprehension temp was ever
            # allocated. They then fell through _store_var/_load_var's
            # unknown-name path, which silently uses X19 — so `_cb0` (the
            # loop's blob base) and `_ci0` (the index) aliased one register,
            # and storing the index destroyed the base. Every comprehension
            # read `ldr xN, [x0]`.
            for x in node:
                walk_compr_temps(x, depth, acc)
            return
        if isinstance(node, F.Comprehension):
            gens = node.generators or []
            n = len(gens)
            if n:
                acc[0] = True
                acc[1] = max(acc[1], depth + n - 1)
            for g in gens:
                # `depth + n` for the ITERABLE too, and the reason is the
                # emitter's convention rather than Python's: `_emit_comprehension`
                # raises `_compr_depth` to `d0 + len(gens)` for the WHOLE walk
                # — the iterable included, because `_emit_compr_gen` emits
                # `gen.iterable` after that assignment — so a nested
                # comprehension reached from an iterable is emitted at
                # `depth + n`. Reserving it at `depth` asked for `_ci{d}` where
                # the emitter wanted `_ci{d+n}`, and the emitter has no home for
                # a name the allocator never reserved: "… has no home".
                walk_compr_temps(g.iterable, depth + n, acc)
                for c in g.conditions or []:
                    walk_compr_temps(c, depth + n, acc)
            walk_compr_temps(node.element, depth + n, acc)
            if node.value is not None:
                walk_compr_temps(node.value, depth + n, acc)
            return
        if hasattr(node, "__dataclass_fields__"):
            for fname in node.__dataclass_fields__:
                if fname in ("line", "col"):
                    continue
                val = getattr(node, fname, None)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, tuple):
                            for x in item:
                                walk_compr_temps(x, depth, acc)
                        else:
                            walk_compr_temps(item, depth, acc)
                elif isinstance(val, tuple):
                    for x in val:
                        walk_compr_temps(x, depth, acc)
                else:
                    walk_compr_temps(val, depth, acc)

    acc_c = [False, -1]
    walk_compr_temps(f.body, 0, acc_c)
    if acc_c[0]:
        for i in range(acc_c[1] + 1):
            add(f"_ci{i}")
            add(f"_cb{i}")
    return names


def _allocation_split(f: F.FunctionDef):
    """`(register-eligible names, address-taken names)` for a function.

    Comptime parameters first (they are leading arguments — the call site
    passes them ahead of the runtime ones, see `_comptime_param_names` and
    `_specialization_args`), then the runtime parameters (prologue always MOV
    X19, X0 — the FIRST parameter must be X19, so a generic function's X19 is
    its first comptime parameter and its first runtime parameter lands one
    register later), then for-list control temps (`_fi{d}`/`_fb{d}` — hot in
    the loop, prefer registers), then remaining locals in `_collect_var_names`
    order.

    **The second list is what makes the by-reference receiver convention work**
    (`model.receiver_writeback_name`). A one-field mutator receives the ADDRESS
    of its caller's storage, so the receiver's home must BE that storage rather
    than a callee-saved register: a register has no address, and the
    alternative — copying the word into a scratch slot around the call and back
    out again — has to be ordered against every other argument of the call,
    which is exactly the question `mutating_receiver_order_refusal` refuses.
    So those names are not merely LAST, they are removed from the first list:
    "past every register-eligible name" has to mean "in no register at all", or
    a function with fewer locals than registers hands the one receiver a register
    anyway and the call site has no address to pass.

    Split rather than one list because three readers need the two halves
    separately and a mismatch between them is a local with two homes: `_emit_function`
    allocates the first `register_home_count` names to X19..X28,
    `var_register_map` publishes the same map to the proof generator, and
    `_address_taken` is the contract the call site checks against.
    """
    names = _collect_var_names(f)
    ct = _comptime_param_names(f)
    nparams = len(f.params or [])
    params = names[:nparams]
    rest = names[nparams:]
    # A comptime parameter is only ever READ in the body, never assigned, so
    # `bound_names_in_order` (which walks assignments) does not list it and it
    # has to be added here or it gets no register home at all — every read
    # then falls back to X19 and the generic's comptime and runtime
    # parameters alias each other. A name that is also a runtime parameter
    # (a shadowed comptime name) keeps the runtime parameter's home, so the
    # de-dup below can never hand one register to two names.
    taken = set(params) | set(rest)
    ct = [n for n in ct if n not in taken]
    temps = [n for n in rest
             if n[:3] in ("_fi", "_fb", "_ci", "_cb")]
    others = [n for n in rest if n not in set(temps)]
    base = ct + params + temps + others
    # Filtered to names this function really binds: the table is published from
    # the CALL SITES' walked arguments, so a name a later rewrite removed can
    # still be in it, and giving a home to a name no `AssignStmt` binds is a
    # second, silent answer to "where does this live".
    pinned_set = {n for n in getattr(f, "_address_taken", ()) if n in set(names)}
    ordered = [n for n in base if n not in pinned_set]
    pinned = [n for n in getattr(f, "_address_taken", ())
              if n in set(names) and n not in set(ordered)]
    return ordered, pinned


def _allocation_order(f: F.FunctionDef) -> list:
    """Every local of `f`, registers first — `_allocation_split`'s two halves.

    One list for the readers that want to walk the locals in allocation order;
    the register/spill boundary is `register_home_count`, not the position of a
    name in this list."""
    ordered, pinned = _allocation_split(f)
    return ordered + pinned


def register_home_count(f: F.FunctionDef) -> int:
    """How many of `f`'s locals get a callee-saved register.

    `len(register-eligible)` capped by the register file, and NOT `len(all
    locals)`: the address-taken names are the ones with no register, which is
    the whole point of the by-reference receiver convention. The same count
    `_emit_function` allocates with, and `var_register_map` publishes, so the
    proof generator's per-block register facts name the registers the codegen
    really used."""
    ordered, _pinned = _allocation_split(f)
    return min(len(ordered), len(_CALLEE_SAVED))


def var_register_map(f: F.FunctionDef) -> dict[str, int]:
    """Variable -> callee-saved register, matching `ARM64Codegen._emit_function`.

    The proof generator reuses this so per-block register-value facts name the
    same register the codegen actually allocated (parameters first, then
    for-list temps, then locals). Only `register_home_count(f)` names appear —
    the rest live in stack spill slots, and the address-taken ones live there
    DELIBERATELY (`model.receiver_writeback_name`)."""
    names = _allocation_order(f)
    return {name: _CALLEE_SAVED[i]
            for i, name in enumerate(names[:register_home_count(f)])}


# The comptime RULES (which branch, what a binding folds to, how a bracket
# call binds parameters) live in mojo/middle/comptime.py, shared with the
# gimple backend and usable as-is by the x86-64 one. What is left here is the
# arm64 half: materialize a constant, and emit the runtime fallback when a
# decision comes back "not statically known".


def _comptime_param_names(f: F.FunctionDef) -> list:
    return comptime_eval.param_names(f)


def _callee_symbol(func) -> str | None:
    """Flatten a CallExpr callee to a symbol name string.

    IdentExpr → its name; MemberExpr → dotted chain (obj.method → "obj.method",
    os.path.join → "os.path.join"); a SubscriptExpr over either →
    `<name>[<comptime bindings>]` (a comptime specialization, see
    `_specialization_of`); other shapes → None (unsupported).
    Dotted names are treated as extern symbols by _emit_call (never in
    self._functions), so module/method calls lower to a BL to that name."""
    if isinstance(func, F.SubscriptExpr):
        return _specialization_of(func)
    if isinstance(func, F.IdentExpr):
        return func.name
    if isinstance(func, F.DottedLiteral):
        # DottedLiteral: .VariantName - an enum variant constructor call
        # without the owning type. The formal backend has no type context to
        # resolve these at emission time.
        return None
    parts = []
    node = func
    while isinstance(node, F.MemberExpr):
        parts.append(node.member)
        node = node.obj
    if parts:
        if isinstance(node, F.IdentExpr):
            parts.append(node.name)
        parts.reverse()
        return ".".join(parts)
    return None


def _specialization_of(func: F.SubscriptExpr) -> str | None:
    """`f[a, b](...)` → "f", the bare name of the generic being specialized."""
    name = comptime_eval.specialization_name(func)
    if name is not None:
        return name
    base = func.obj
    if isinstance(base, F.MemberExpr):
        return _member_slot_key(base)
    return None


def _member_slot_key(expr) -> str | None:
    """Local-slot key for an IdentExpr-rooted MemberExpr chain (`a.b.c` →
    `"a.b.c"`); None when the root is not a plain name (call result, etc.).

    Formal has no heap/object layout: each named-base field is a distinct
    int64 local (scalar replacement of aggregates). Method-call callees
    (`obj.method`) never reach here as values — `_emit_call` uses
    `_callee_symbol` instead."""
    if not isinstance(expr, F.MemberExpr):
        return None
    parts = []
    node = expr
    while isinstance(node, F.MemberExpr):
        parts.append(node.member)
        node = node.obj
    if isinstance(node, F.IdentExpr):
        parts.append(node.name)
        parts.reverse()
        return ".".join(parts)
    return None


def _walk_ast(node):
    """Every AST node reachable from `node`, not descending into a nested
    function's body.

    A nested `def` has its own locals, so a whole-function property (what a
    name holds, how many times a list is appended to) must not pick up the
    names inside one. The nested FunctionDef node itself IS yielded, so a
    caller that cares about it still sees it."""
    if isinstance(node, list):
        for x in node:
            yield from _walk_ast(x)
        return
    if not hasattr(node, "__dataclass_fields__"):
        return
    if isinstance(node, F.FunctionDef):
        yield node
        return
    yield node
    for fname in node.__dataclass_fields__:
        if fname in ("line", "col"):
            continue
        yield from _walk_ast(getattr(node, fname))


def _walk_value_methods(fn):
    """(node, receiver, method, args) for every `recv.method(...)` in `fn`.

    The receiver is the MemberExpr's object as written, so a caller can tell a
    plain local (`items` in `items.append(4)`) from a module path (`os` in
    `os.path.join`) without having to re-derive the chain."""
    for node in _walk_ast(getattr(fn, "body", None) or []):
        if (isinstance(node, F.CallExpr)
                and isinstance(node.func, F.MemberExpr)):
            yield (node, node.func.obj, node.func.member, list(node.args))


def _binds_name(target, name: str) -> bool:
    """Whether an assignment target introduces the local `name`."""
    if isinstance(target, F.IdentExpr):
        return target.name == name
    if isinstance(target, (F.TupleExpr, F.ListExpr)):
        return any(_binds_name(el, name) for el in target.elements)
    if isinstance(target, str):
        return name in _lbn_target_names(target)
    return False


def _dotted(func) -> str:
    """`recv.method` as written, for a diagnostic that quotes the source."""
    name = _callee_symbol(func)
    return name if name else type(func).__name__


def _emit_add_imm(asm, xd: int, xn: int, imm: int) -> None:
    """ADD Xd, Xn, #imm, using the shifted form where it fits."""
    if imm >= 0:
        _emit_imm_shift12(asm, xd, xn, imm, encode_add_xd_xn_imm,
                          encode_add_xd_xn_imm_sh)
    else:
        _emit_imm_shift12(asm, xd, xn, -imm, encode_sub_xd_xn_imm,
                          encode_sub_xd_xn_imm_sh)


def _emit_imm_shift12(asm, xd, xn, imm, enc_plain, enc_shift) -> None:
    """Materialise `imm` into Xd with as few ADD/SUB immediates as possible.

    The instruction has a 12-bit immediate field and a shift that scales it by
    4096, so almost every large constant is ONE instruction with `sh` set
    rather than a chain. The frame scratch here is 131072 = 32 << 12, and this
    runs at the top of every list base, dict, comprehension and container
    append — the chunked version spent 33 instructions on it each time, in a
    function that had no other reason to be large.

    Two instructions cover everything that fits: the low 12 bits plainly, then
    the remainder shifted. Only beyond 2^24 does it fall back to chunking.
    """
    if imm < 0:
        imm = -imm
    if imm <= 0xFFF:
        asm.emit(enc_plain(xd, xn, imm))
        return
    if (imm & 0xFFF) == 0 and (imm >> 12) <= 0xFFF:
        asm.emit(enc_shift(xd, xn, imm >> 12, 1))
        return
    low = imm & 0xFFF
    high = imm >> 12
    if high <= 0xFFF:
        asm.emit(enc_plain(xd, xn, low))
        asm.emit(enc_shift(xd, xd, high, 1))
        return
    while imm > 0:
        chunk = min(imm, 0xFFF)
        asm.emit(enc_plain(xd, xn, chunk))
        imm -= chunk


def _emit_sub_imm(asm, xd: int, xn: int, imm: int) -> None:
    """SUB Xd, Xn, #imm, using the shifted form where it fits."""
    if imm >= 0:
        _emit_imm_shift12(asm, xd, xn, imm, encode_sub_xd_xn_imm,
                          encode_sub_xd_xn_imm_sh)
    else:
        _emit_imm_shift12(asm, xd, xn, -imm, encode_add_xd_xn_imm,
                          encode_add_xd_xn_imm_sh)


#: `if A and B:` over two integer comparisons as `cmp ; ccmp ; b.cond` (step 06c/06d).
#: ON by default: the machine code answers CPython's (`test_arm64_emission.py`),
#: and the proof generator proves it (`both.mojo` 0 sorries; the full arm64 corpus
#: went 50 -> 55 PASS with it on, no example regressed because of it).
#: `FIRE_CCMP_LOWERING=0` turns it off for A/B comparison.
CCMP_LOWERING = os.environ.get("FIRE_CCMP_LOWERING", "1") != "0"


class ARM64Codegen:
    """ARM64 code generator over the fire_compiler AST."""

    def __init__(self, test_input: int = 10, dylib_syms: dict = None,
                 comptime_hook=None, module_source: str = "",
dylib_exports: list = None, globals_base: int = None,
                 import_aliases: dict = None, extern_decls: dict = None,
                 entry_args: list = None, opt: bool = False,
                 disable_stack_limit: bool = False,
                 target_fmt: str = "macho"):
        # The verified peephole pass (`formal/peephole.py`), off by default.
        # `compile()` runs it AFTER `resolve()` — it reads the patched branch
        # displacements — and refuses to run any rule whose Lean theorem
        # `lib/Peephole.lean` does not declare.
        self.opt = bool(opt)
        self.test_input = test_input
        self.disable_stack_limit = bool(disable_stack_limit)
        # The container this unit is emitted for, `"macho"` or `"elf"` — the
        # same platform fact the x86-64 backend carries as `_target_fmt`.
        # Its one use here is the startup stub's tail: a Mach-O image
        # returns to dyld (which exits with the entry's return value), an
        # ELF image's entry is jumped to, so the stub must end the process
        # itself with a Linux `exit_group` syscall (`_emit_elf_exit_tail`).
        # Defaults to `"macho"`, the container every direct construction
        # outside `formal.build._make_codegen` has always meant.
        self._target_fmt = target_fmt
        # The startup stub's argument values, already NORMALISED by
        # `formal/build.py::_make_codegen` (the one place both backends are
        # constructed), so this backend and its proof generator read the same
        # list rather than each re-deriving it.  A one-argument entry is the
        # whole of every program in the corpus, and for it this is `[test_input]`
        # — the single `MOV` the stub always emitted.
        self.entry_args = list(entry_args) if entry_args else [test_input]
        # Where this unit's module-global data segment is MAPPED. A parameter
        # and not a lookup, because it differs per container (macho_linker and
        # elf define separate constants) and because every slot access has to be
        # computed against it BEFORE the image exists. None means "this unit has
        # no module globals", which is the ordinary case.
        self._globals_base = globals_base
        self.asm = Assembler()
        self._functions = {}
        # Lazily filled by `_callee_returns_value` from `self._functions`: the
        # names whose calls produce no value, transitively over `return <call>`
        # chains (`model.returnless_function_names`). None means "not computed".
        self._returnless = None
        # Lazily filled by `_callee_returns_none` from `self._functions`: the
        # name -> "every path answers None" resolver
        # (`model.function_returns_none_resolver`). None means "not computed";
        # the same one-table-per-compile shape as `_returnless`.
        self._returns_none = None
        # Lazily filled by `_refuse_foreign_bytes_into_text_parameter`: the
        # parameters each function measures as TEXT, transitively through calls
        # that forward a bare parameter (`model.text_measured_parameters`).
        # None means "not computed"; the same one-table-per-compile shape as
        # `_returnless` and for the same reason.
        self._text_measured = None
        # Lazily filled by `_callee_returned_parameter`: `{name: index or None}`
        # for the call whose result is its own argument handed back. Computed
        # once per callee, because it walks the callee's body.
        self._returned_parameter: dict = {}
        self._structs: dict = {}
        # Filled by `compile()`: a callable NAME -> the label a call to it lands
        # on, and the per-definition labels it points at, which are not
        # published in `info["labels"]`. See `compile()` for why a name and an
        # address are two different things on this path.
        self._entry_labels: dict = {}
        self._internal_labels: set = set()
        self._current_function = None
        self._cur_fn = None
        # The ADDRESSES of the `BL fflush` this backend emits inside its own
        # bounded stops, published as `info["compiler_traps"]` and subtracted by
        # `formal/arm64_proof_gen.py::_program_extern_calls` from the program's
        # own extern calls.  The stack-floor guard's `getrlimit` is NOT here: it
        # runs in the startup stub (`_emit_stack_floor_init`), below
        # `func_offset`, and `_program_extern_calls` subtracts it by address
        # instead.  See `_emit_exit` for why the subtraction is the difference
        # between a proof and a `lean-rejected` row.
        self._compiler_trap_addrs: set = set()
        # The ADDRESSES of the extern calls the float-repr helper made — its
        # `snprintf` and `strtod`, in the helper's general path.  The helper is
        # this emitter's own, emitted once per image after every function body
        # when a float is printed, so its sites are in `extern_calls` at or
        # above `func_offset` and are NOT calls the program makes:
        # `formal/arm64_proof_gen.py::_program_extern_calls` subtracts them
        # for the same reason the traps are subtracted, and not doing so turns
        # every image on this backend into an opaque-call image.  Published in
        # `compile()`'s `info` as `float_repr_calls`.
        self._float_repr_call_addrs: list = []
        # Set by `_emit_float_print_operand`, the only thing that branches to
        # the helper. The helper is emitted only when this is set, so an image
        # whose program formats no float carries no helper, no helper calls and
        # no `snprintf`/`strtod` in `extern_calls`.
        self._float_repr_used: bool = False
        self._if_counter = 0
        self._while_counter = 0
        self._assert_counter = 0
        self._tup_counter = 0
        # Per-image counter for the lazy module-global initializer's skip
        # label; unique per function because the assembler's labels are.
        self._gi_counter = 0
        self._fn_local_names: set = set()
        self._strings = []   # list[(label, bytes)]
        self._str_counter = 0
        self._var_regs = {}
        self._var_spills = {}
        self._npairs = 1
        self._spill_bytes = 0
        # PCs of the branches that test an `if`/`elif`/`while` condition.
        # A short-circuit `and`/`or` in a condition emits a CBZ/CBNZ of its
        # own, so the proof generator cannot tell the `if`'s branch from the
        # `and`/`or`'s by opcode alone -- it has to be told.  See
        # `generate_arm64_proof`'s `_cond_branches` consumer.
        self._cond_branch_pcs = []
        # The functions whose prologue carries the stack-floor guard, filled by
        # `compile()` once the whole image's call graph is known — see
        # `model.stack_floor_guarded_names`. `compile()` is the only construction
        # path (`formal/build.py` is the only caller), so it always overwrites
        # this before a prologue is emitted.
        self._guarded_names: set = set()
        self._blob_cap = _SCRATCH
        # ── A multi-field receiver, BY REFERENCE ──────────────────────────
        # `_frame_sites` is this function's `{id(call): (struct, offset)}` from
        # `model.struct_constructor_sites`: one reserved frame per constructor
        # call SITE, laid out in walk order, all of it BELOW the ordinary frame
        # (and therefore below SP) so that a method's write to its receiver
        # provably cannot reach the caller's window — which is what
        # `ProofLib.Frame.frameWrite_read_above_sp` says, and why the
        # reservation is in the prologue rather than handed out by a bump
        # cursor as the body is walked. `_frame_recv_bytes` is their total and
        # is added to the prologue's SP reservation. `_frame_slots` is
        # `formal/build.py`'s `{f"{holder}.{field}": slot}` for this function,
        # consulted by `_load_var`/`_store_var` to turn what would have been a
        # local load into `LDR Xt, [Xh, #8k]`. Both reset per function.
        self._frame_sites: dict = {}
        self._frame_recv_bytes = 0
        self._frame_slots: dict = {}
        # `{"h.a.b": slot}` — a NESTED frame read, which is two loads
        # and therefore not something `_frame_slots` can express.
        self._frame_nested_slots: dict = {}
        # The NAMES in this function that hold a frame address, as opposed to
        # the slot table above. Kept because the two answer different
        # questions: `_frame_slots` says which `h.f` is a load, and the holder
        # set says which `h` is a frame at all — which is what tells a
        # `h.f.g` chain (a field of a field, no layout) from an ordinary
        # `a.b.c` member path (scalar replacement, a local). Reset per function.
        self._frame_holders: set = set()
        self._frame_base = 0
        # ── A frame that COMES BACK from a callee ────────────────────────
        # `_ret_frame_sites` is this function's `{id(call): (struct, offset,
        # bytes)}` from `model.struct_returned_frame_sites`: one reserved
        # block per call site of a function that returns a frame, at
        # `_ret_frame_base` and above, and the same region the constructor
        # frames use because a returned block has the same lifetime a local
        # one has.  `_returns_frame` is the struct THIS function returns, and
        # `_image_returns_frame` the whole image's table, which is what
        # `_emit_call` asks to decide whether a call site needs a block.
        self._ret_frame_sites: dict = {}
        self._ret_frame_base = 0
        self._ret_frame_bytes = 0
        # `{id(call)}` of the calls that are an `ExprStmt`'s OWN value, per
        # function — `model.statement_call_ids`, the reader that tells a
        # by-reference mutator's two positions apart (its result is observed or
        # it is not).
        self._statement_calls: set = set()
        self._returns_frame = None
        self._returns_heap = False
        self._in_heap_return = False
        self._image_returns_frame: dict = {}
        self._entry_name = None
        # Stack of enclosing loops, innermost last. Each entry:
        #   start -- loop top (continue target for `while`)
        #   step  -- iteration step (continue target for `for`)
        # break -- label after the loop's else (break target)
        self._loops = []
        # Enclosing try-finally bodies, outermost first. Flushed before
        # return/break/continue so finally runs on those paths.
        self._pending_finally = []
        # The `fin` lists currently being emitted by a flush. A `return` inside
        # such a body must not re-enter the same body — the old truncation of
        # `_pending_finally` bought that by DESTROYING the frames, which is what
        # dropped the cleanup on every later exit site of the same `try`
        # (the second-exit-path bug fixed here; pinned by
        # `test_formal_match.py::second_exit_from_a_try_runs_the_finally`).
        # Identity, not an index: `_emit_try` pops frames as it unwinds, so an
        # index-based marker shifts under a nested `try` and an id does not.
        self._emitting_finally = set()
        # Frames already emitted for the exit path being unwound, so a nested
        # flush (a `return` inside a `finally`) does not emit an inner body the
        # outer flush already ran.
        self._finished_finally = set()
        # Bump cursor into the fixed frame's unused scratch region
        # (grows upward from frame bottom). Reset per function.
        self._list_cursor = 0
        # `{id(node): (offset, nbytes)}` — the blob a node's OWN emission just
        # materialised in this function's frame. Read by the comprehension
        # append path to give a per-iteration ELEMENT its own storage; see
        # `_compr_element_blob` and `_take_element_copy`.
        self._materialised = {}
        # Nesting depth of for-in (non-range) loops currently being emitted.
        # Selects _fi{d}/_fb{d} temps; reset per function.
        self._for_list_depth = 0
        # `{name: "_lb{i}"}` — the loop-bound flag of each name
        # `model.loop_bound_flags` flags in THIS function: the target of a
        # `for` whose range is a run-time fact, read where it may be unbound.
        # Zero at entry, set by every store of the name (the flag SETS are the
        # stores, through `_store_var`), read as a `CBZ` at a load whose
        # position `_mub` says may be unbound. Empty unless the function has
        # one; reset per function.
        self._lb_flags: dict = {}
        # The flagged names whose flag may be ZERO at the point of emission:
        # the "may be unbound" state the `CBZ` check is gated on. One mutable
        # set with save/restore + OR-at-join discipline, because a branch forks
        # the paths and a store on one arm is not a store on the other.
        # `_store_var` clears a name as it stores it, loops and if-arms save
        # and restore around their bodies, and a join unions the arms. Reset
        # per function.
        self._mub: set = set()
        # The one label every unbound check in the CURRENT function branches
        # to (keyed on its per-definition label; None when the function has no
        # flagged name). Set in `_emit_function`; the body's checks emit
        # `emit_label_rel` references to it before the label is defined, which
        # is the same forward reference every branch in this file makes.
        self._lb_unbound_label: str = None
        # Names bound to a string pointer this function (StringLiteral RHS
        # or an alias of one). Subscript on these is a byte load/store, not
        # a list-blob index. Reset per function.
        self._string_vars = set()
        # Names bound to a dict pair-blob pointer this function (DictExpr
        # RHS or an alias of one). Subscript on these is a key lookup, not
        # a list index. Reset per function.
        self._dict_vars = set()
        # Names bound to a SET, which `_blob_vars` cannot distinguish
        # from a list because a set lowers as one.  Reset per function,
        # #tracked for the same reason the other two are: `a | b` is a
        # union only when both sides are sets, and Python defines it for
        # nothing else.
        self._set_vars = set()
        # Names bound to a TUPLE, for the same reason as the set
        # above and for the same missing fact — a tuple lowers as a
        # list here — but asked by a different question: a tuple is
        # IMMUTABLE, so a subscript store into one is refused.
        self._tuple_vars = set()
        # Names bound to a list/tuple/set blob.  This is what makes `a + b` on
        # two LOCALS a concatenation: without it two bare idents are
        # indistinguishable from two integers and the operator silently lowers
        # to pointer arithmetic, so `var zs = xs + ys` answered with the sum of
        # two addresses and every read of `zs` was whatever was mapped there.
        # x86-64 has carried this table (and the `_is_container_expr` arm that
        # reads it) for a long time; the two backends must not answer the same
        # question differently, which is what made the operator architecture-
        # dependent.  Reset per function, like the sets above.
        self._blob_vars = set()
        # …and the element-count estimate for each of them, so that a blob's
        # reserved size follows the binding that produced it instead of falling
        # back to `model.BLOB_ESTIMATE_FALLBACK` for every name. The two tables
        # are written together in `_note_binding` and reset together, because
        # an estimate for a name `_blob_vars` no longer holds is a promise
        # about a blob that is not there. x86-64's twin.
        self._blob_var_est: dict = {}
        # The loops the code being emitted sits inside, innermost last, as
        # `(trip count or None, name estimates on entry, names its body binds,
        # shape)`. A blob-producing site reads this to learn whether its
        # reservation has to survive more than one execution; see
        # `model.blob_loop_growth` and this file's `_blob_site_growth`.
        self._blob_loop_stack: list = []
        # Names bound to a FILE DESCRIPTOR this function (the result of the
        # lowered `open`, or an alias of one). `write`/`close` lower to the C
        # library's `write(2)`/`close(2)`, so the receiver has to be one, and
        # `open(2)` is the only thing on this path that produces one — see
        # model.VALUE_METHOD_RECEIVERS for what went wrong without this.
        # Reset per function, like the sets above: a descriptor opened in one
        # function is not one in the next.
        self._fd_vars = set()
        # Names bound to a Template interpolation's `.conversion` TEXT this
        # function (or an alias of one). The word is a `char *` to `None` or
        # the one character, so the name classifies as a string everywhere a
        # string is asked — but the None-sensitive questions (truthiness,
        # `is None`, `len()`, a non-`%s` conversion) must still refuse, and
        # only this mark knows the text came from a conversion once the
        # direct read is behind a binding. The descriptor mark's shape,
        # for the same reason: one fact, its own block in `_note_binding`,
        # asked by `_is_template_conversion_value`. Reset per function.
        self._conversion_vars = set()
        # `comptime NAME = value` bindings for the function being emitted:
        # name -> folded constant. These are compile-time constants, NOT
        # locals — nothing is stored, and every read materializes the value
        # (see `_emit_comptime_read`). Reset per function, exactly like the
        # container-tracking sets above: a `comptime` in one function does
        # not bind in the next.
        self._comptime_vals: dict = {}
        self._str_lit_vals: dict = {}   # once-bound string literals (model.once_bound_string_literals)
        # {bare callee name -> exported symbol} for the formal libraries this
        # program links against. A call to one of these names is emitted
        # against the library's exported spelling, so the image can record the
        # dependency and dyld can bind it; without the map the same call
        # becomes a BL against a symbol nothing defines.
        self._dylib_syms: dict = dict(dylib_syms or {})
        # The same libraries' MANIFEST export entries, in the same order
        # `_dylib_syms` was built in, indexed the way `model.dylib_export_tables`
        # indexes them: flat by bare name (so a bare callee resolves to the
        # entry `_dylib_syms` resolved it to, by construction rather than by a
        # second copy of the same precedence rule), by module identity (which is
        # what makes `mod.f(...)` — the spelling `import mod` binds — resolve),
        # and by module identity again for the names a module publishes by
        # RE-EXPORT rather than by definition. The entry carries the declared
        # signature, so a call's result can be classified instead of guessed.
        # One builder, both backends: the tables were two copies of the same
        # indexing, which is two places for them to disagree about which
        # library owns a name.
        # See `model.dylib_export_lookup`.
        (self._dylib_by_name, self._dylib_by_module,
         self._dylib_forwarded) = M.dylib_export_tables(dylib_exports)
        # `{local name: (module as spelled, defining name)}` — what
        # `from m import f as g` binds. The flat map above is keyed by the
        # DEFINING name and a call site spells the LOCAL one, so without this
        # an aliased call found nothing and the image bound a symbol no library
        # defines. Consulted only for a bare callee that is an alias, and
        # resolved against the MODULE's export table, never the flat one: the
        # alias says where the name came from, and a name that happens to
        # collide with another library's export must still bind the module it
        # was imported from. See `model.dylib_aliased_export`.
        self._import_aliases: dict = dict(import_aliases or {})
        # `{export symbol: FunctionDef}` — the callee's OWN declaration, read
        # from the source each linked library was compiled from
        # (`formal/imports.py`'s `external_declarations`). Keyed by the symbol
        # the call binds, not by the name it is spelled, so a name collision
        # between two libraries cannot hand a call the wrong signature. Without
        # it an extern call passed `list(e.args)` and nothing more, and a
        # parameter the caller omitted kept whatever the caller last put in that
        # register: `need_two(1)` across a dylib returned 1867609072, a stack
        # address, where the callee's own default says 511.
        self._extern_decls: dict = dict(extern_decls or {})
        # Compile-time evaluator for `comptime f(...)`: a (name, args) -> int
        # hook that RUNS the callee with this backend (formal/
        # comptime_runner.py). Keeping it out here is what lets the folding
        # RULES stay in mojo/middle/comptime.py for every backend to share.
        self._comptime_hook = comptime_hook
        # `comptime NAME = [a, b, c]` — a list/tuple-valued binding, kept as
        # its AST (the elements are not all one scalar, so there is nothing to
        # fold them *to*). Only consulted to unroll `comptime for x in NAME`,
        # the way the gimple path's `_comptime_list_asts` is; see
        # mojo/middle/comptime.py for why a list binding is recorded rather
        # than rejected. Reset per function, like _comptime_vals.
        self._comptime_list_asts: dict = {}
        # Unique-label counter for subscript bounds-check exit paths.
        self._sub_counter = 0
        # The element width the subscript being emitted reads at, in bytes.
        # `_emit_subscript_addr` sets it on every path (a container element and
        # a dict value are 8, a string byte is 1, a declared pointee is its
        # own) and the caller that emits the load or the store reads it, so
        # the address computation and the instruction that uses it cannot
        # disagree. Defaulted here because a stale value from a previous
        # subscript in the same function would silently pick a width.
        self._sub_width = 8
        # …and whether that element is SIGNED, which decides between `LDRSB`
        # and `LDRB` (and their 2- and 4-byte twins) for a sub-word load.
        # `_emit_subscript_addr` sets it from the same tuple that gives the
        # width, so an `Int32` element sign-extends and a `UInt32` does not.
        # Defaulted `True` because width 8 has no extension to choose.
        self._sub_signed = True
        # {function name: model.ValueKinds}, for the whole module. `_functions`
        # is fixed for a compile, so a callee's answer is the same at every
        # call site and there is no reason to re-derive it per function.
        self._vkinds_cache: dict = {}
        # `{name: DictExpr}` for the CURRENT function's single-literal locals,
        # set beside `_vkinds` in `_emit_function`. Empty before the first
        # function is emitted, which refuses a spread rather than guessing one.
        self._spread_mappings: dict = {}
        # String literal interning: content → label (same bytes share one
        # ADRP/ADD site). Persists across compile() re-emits so labels stay
        # unique. Pointer equality on interned literals is then valid for
        # dict string keys.
        self._str_intern: dict = {}
        self._str_intern_map: dict = {}
        # Nonzero while evaluating a for-iterable / membership RHS / list
        # concat operand: BinaryOp `+`/`|` then mean list/set ops, not the
        # integer ALU forms.
        self._container_ctx = 0
        # The COMPREHENSION scope stack: `model.ValueKinds`.
        # `comprehension_generator_scopes` maps, outermost first, pushed by
        # `_emit_compr_gen` after each generator's target store. A comprehension
        # is its own scope in Python 3, so its loop variable is not a local of
        # this function and `ValueKinds.locals` must not answer for it — the
        # stack is what `_expr_str_kind` consults instead. Balanced by a
        # `finally` per generator, so it is empty between comprehensions and on
        # the way out of a failed one.
        self._compr_scopes: list = []

    def compile(self, stmts: list, base_addr: int = 0x100000014,
                emit_startup: bool = True, structs: list = None) -> tuple:
        """Compile a fire_compiler module statement list to ARM64 machine code.

        `stmts` is Parser(...).parse_module()'s output — may contain imports,
        module-level assigns, etc.; only FunctionDefs are lowered. If a
        `main` function is present it is used as the entry (first in the
        emitted order); otherwise the first FunctionDef is the entry."""
        functions = [s for s in stmts if isinstance(s, F.FunctionDef)]
        if not functions:
            raise CodegenError("no function definitions to compile")
        # Structs, indexed by name. They arrive as a separate list because the
        # callers hand `compile()` a FUNCTION list (closures and lambdas have
        # already been lifted out of it), so the StructDefs are not in `stmts`
        # to be picked up here. This is what lets a `S(...)` constructor be
        # recognised as a type rather than falling through the call path and
        # becoming a BL against a symbol named `S` that nothing defines.
        for st in (structs or []):
            self._structs[st.name] = st
        if emit_startup:
            functions = M.entry_function(functions)
        for f in functions:
            # async def and generators lower as ordinary functions: formal
            # has no event loop / iterator protocol, so `await` is identity
            # and `yield` leaves its value in X0 (compile-only fidelity).
            self._functions[f.name] = f
        # Which prologues carry the stack-floor guard, settled ONCE for the
        # whole image before any function is emitted (the guard is decided per
        # function, so it cannot be answered while a prologue is being written).
        # `values(self._functions.values())`, not `functions`: the guard reads
        # the same set of FunctionDefs either way, and this is the table the
        # emitters dispatch on.
        # `every_function` is `emit_startup`, and the two are the same fact: an
        # image with a startup stub has an ENTRY and therefore no exports, so
        # every prologue can carry the guard and nothing loses a per-export
        # contract (`model.stack_floor_guarded_names` carries the measurement).
        # A module dylib has no entry function and every function may be an
        # export, so it keeps the cycle-or-branch rule.
        if self.disable_stack_limit:
            self._guarded_names = set()
        else:
            self._guarded_names = M.stack_floor_guarded_names(
                self._functions.values(), self._structs,
                every_function=emit_startup)

        # A NAME is not an ADDRESS, and this is where that stops being true by
        # accident. `self._functions[f.name] = f` above means a name with two
        # definitions — an ordinary Mojo overload, or a class whose two
        # `__init__` overloads are renamed one — is ONE function in this image,
        # and a call to it reaches whichever body was registered last. That rule
        # is deliberate (`formal/build.py`'s `_check_holder_agreements` is asked
        # about EVERY definition for exactly this reason, and
        # `test_formal_run.py`'s `overload_*_CASES` assert the answer the last
        # body computes). What was NOT deliberate is how it reached the
        # assembler: every body was emitted under `self.asm.label(f.name)`, and
        # `Assembler.label` keeps the LAST address for a name, so the rule was
        # implemented by a silent rebinding — the defect
        # `Assembler.label` now refuses (fixed 2026-10-03 in 3656dc87).
        #
        # So each DEFINITION gets a label of its own, and the NAME is bound to
        # the last of them explicitly, below, once every body has been emitted.
        # The reachable set is unchanged — a call still lands on the last body,
        # at the same address — and what is left is a statement of that rule
        # instead of an accident of dict insertion order.
        self._entry_labels = {}          # callable NAME -> the label it lands on
        self._internal_labels = set()    # per-definition labels, not published
        self._def_labels = []            # per DEFINITION, in `functions` order
        nth: dict = {}
        for f in functions:
            n = nth.get(f.name, 0) + 1
            nth[f.name] = n
            label = f"{f.name}__def{n}"
            self._internal_labels.add(label)
            self._def_labels.append(label)
            self._entry_labels[f.name] = label

        self.asm.org(base_addr)

        first_func_name = functions[0].name
        self._entry_name = first_func_name if emit_startup else None
        if emit_startup:
            # The PROCESS entry is the STARTUP STUB, which sits here at
            # `base_addr` and calls the entry function with the materialised
            # argument before exiting with its result. The system linker's
            # `-e,<sym>` names a SYMBOL, so the stub needs one: without it the
            # image was linked `-e,_<entry function>`, macOS called that
            # function directly with `(argc, argv, envp)` and every example
            # computed its answer from the argument count (`sum(10)` returned
            # `sum(argc)` = 1). `info["entry_sym"]` is that symbol;
            # `_build_object_file` defines it at the image's first byte.
            startup_label = M.PROGRAM_ENTRY_SYMBOL
            self.asm.label(startup_label)
            startup_offset = self.asm.labels[startup_label]
            # **The stack floor is read ONCE, here in the startup stub — and
            # AFTER the `stp` that saves X29/X30.** The read is a `getrlimit`
            # CALL, and a `bl` clobbers X30 (the link register); emitting it
            # before the save makes the stub's own `ret` jump back to just after
            # the call and run the body forever (measured: `printf("hi")` in a
            # non-terminating loop). After the `stp` the real link register is on
            # the stack and the final `ldp` restores it, exactly as it already
            # protects the `bl` to the entry function below.
            #
            # It has to be here rather than in a guarded prologue because this is
            # the only place a `call` can live that no path tree walks: a
            # `getrlimit` inside a prologue is a call on a path a conditional
            # selects, and `formal/arm64_proof_gen.py`'s universal theorem refuses
            # that. It runs before the entry arguments are materialised because it
            # needs X0/X1 and clobbers the caller-saved set. See
            # `_emit_stack_floor_init`.
            self.asm.emit(encode_stp_sp_pre(29, 30))
            # The stack floor is read here, before any entry argument is
            # materialised: `getrlimit` needs X0/X1 and clobbers every
            # caller-saved register, INCLUDING LR, and that is why the `stp`
            # above comes first. Emitted before the save (as x86-64 does, where
            # a `call` pushes its return address and cannot clobber LR) the
            # init's `bl` would leave LR pointing at the instruction after it,
            # so the stub's own `ret` would jump back into the init and call the
            # entry again forever — measured: `def main(): printf("hi")` wrote
            # "hi" without end. The read is a CALL and must also stay out of
            # every function body; see `_emit_stack_floor_init`.
            self._emit_stack_floor_init()
            test_val = self.test_input
            # `_emit_mov_imm`, not a hand-rolled movz+movk pair: it is the one
            # materializer on this backend, it covers the whole 64-bit word
            # (this pair did not — a `test_input` past 0xffff or below zero
            # emitted a truncated word, and nothing caught it because the
            # default is 10), and the same call is what `_emit_expr` makes for
            # every literal, so the startup word and a literal word are the same
            # code path.  One materializer per entry argument, in argument
            # order, because a `def main(n: Int, m: Int)` receives its second
            # parameter in x1 and the proof's concrete run test compares
            # against exactly what is emitted here (`model.entry_arg_values`).
            for _ai, _av in enumerate(self.entry_args[:len(_ARG_X_REGS)]):
                self._emit_mov_imm(_ARG_X_REGS[_ai], _av)
            self.asm.emit(encode_bl(0))
            self.asm.emit_label_rel(first_func_name, here_offset=-4)
            if self._target_fmt == "elf":
                # An ELF image has no dyld to return to: the process entry
                # is JUMPED to (by ld.so, ultimately by the kernel), so the
                # stub's `ret` would take its target from X30 instead —
                # which the stack-floor init's own call above has already
                # spent. The ELF tail ends the process itself, with the
                # entry's result as the exit status, and restores X29/X30
                # first; see `_emit_elf_exit_tail`. The Mach-O stub keeps
                # its `ret`: dyld calls the entry point as a function and
                # exits with its return value, which is the contract that
                # path runs on.
                self._emit_elf_exit_tail()
            else:
                self.asm.emit(encode_ldp_sp_post(29, 30))
                self.asm.emit(encode_ret())

        # A LIBRARY's stack-floor initializer, when one is needed. It is emitted
        # BEFORE the bodies, where the startup stub sits in an executable: it is
        # a function of its own that nothing branches to, so no path tree walks
        # it, and it is registered as the first load-time entry below. It has to
        # be a separate function at all because the floor it fills is what every
        # guarded body reads; see `_emit_library_floor_init`.
        self._floor_init_label = None
        if not emit_startup and self._guarded_names:
            self._floor_init_label = M.LIBRARY_FLOOR_INIT_LABEL
            self._internal_labels.add(M.LIBRARY_FLOOR_INIT_LABEL)
            self._emit_library_floor_init()

        for f, label in zip(functions, self._def_labels):
            self._emit_function(f, label)

        # The float-repr helper, once per image, after every body, and only
        # when a float is printed (`_float_repr_used`): a `print` of a float
        # branches to it from any of them, so it has to be out
        # before `resolve()` patches those `bl`s, and its label joins
        # `_internal_labels` the same way the per-definition labels do, so a
        # reader of `info["labels"]` sees one address per program name only.
        if self._float_repr_used:
            self._emit_float_repr_helper()
            self._internal_labels.add(M.FLOAT_REPR_SYMBOL)
            self._internal_labels.update(_FLOAT_REPR_HELPER_LABELS)

        # Every body is out, so a NAME can be bound to the one a call reaches.
        # One binding per name, at one place, after every definition — which is
        # what the rebinding did by accident, stated on purpose. It happens
        # BEFORE `resolve()` so the startup `bl` above and every `bl` in a body
        # are patched out of it, and the per-definition labels stay out of
        # `info["labels"]` so a reader of that map sees one address per name,
        # which is what every consumer of it (`build.py`'s dylib export table,
        # `arm64_proof_gen.py`'s method table) is asking for.
        for name, label in self._entry_labels.items():
            self.asm.labels[name] = self.asm.labels[label]

        # Append string literal data (labels resolved for ADRP/ADD loads)
        for label, data in self._strings:
            self.asm.label(label)
            self.asm.emit(data)

        self.asm.resolve()
        self.peephole_stats = None
        if self.opt:
            from formal.peephole import peephole_arm64
            self.peephole_stats = collections.Counter()
            peephole_arm64(self.asm, self.peephole_stats)
        code = bytes(self.asm.sections["text"])
        external_syms = list({sym for sym, _, _, _ in self.asm.extern_refs})
        extern_calls = sorted(
            ({"sym": sym, "addr": pos}
             for sym, pos, _, kind in self.asm.extern_refs if kind == "bl"),
            key=lambda c: c["addr"])
        info = {
            "base_addr": base_addr,
            "entry_offset": self.asm.labels.get(first_func_name, 0),
            "func_offset": self.asm.labels.get(first_func_name, 0),
            "startup_offset": startup_offset if emit_startup else 0,
            "labels": {n: a for n, a in self.asm.labels.items()
                       if n not in self._internal_labels},
            "func_name": first_func_name,
            # The startup stub's own symbol (`emit_startup` only): the system
            # linker enters an executable by SYMBOL, and the entry FUNCTION is
            # not it -- the stub is what passes the example's argument.
            "entry_sym": (M.PROGRAM_ENTRY_SYMBOL if emit_startup else None),
            "external_syms": external_syms,
            "extern_calls": extern_calls,
            # The `BL fflush` inside each of this backend's own bounded stops.
            # They are calls the COMPILER emitted, on paths the program takes
            # only when it is about to stop, and the proof generator subtracts
            # them from `extern_calls` — see
            # `formal/arm64_proof_gen.py::_program_extern_calls`, which is the
            # arm64 twin of x86-64's `_program_externs`.
            "compiler_traps": sorted(self._compiler_trap_addrs),
            # The float-repr helper's OWN extern calls (`snprintf`, `strtod`),
            # by address — the helper is emitted once per image after every
            # function body when a float is printed, so the sites are at or
            # above `func_offset` and `_program_extern_calls` subtracts them
            # there, the same subtraction `compiler_traps` is for the guard's
            # `fflush`.
            "float_repr_calls": sorted(self._float_repr_call_addrs),
            "test_input": self.test_input,
            # EVERY entry argument's value, in order — the proof generator's
            # entry state is built from this list, so a two-parameter entry has
            # its x1 set to the same word the stub above materialized into it
            # rather than left to whatever the machine had.
            "entry_args": list(self.entry_args),
            # ADDRESSES (not offsets into `code` — `asm.label` records
            # `org + len(text)`, so a label is already the address the image
            # will map), in emission order, for the load-time initializer a
            # LIBRARY emits: `__TEXT,__init_offsets` in a Mach-O image,
            # `.init_array` in an ELF one. A container writes them into a
            # pointer array verbatim, which is only correct because this image
            # is loaded at the address it was linked at (no slide, no
            # rebase). Empty for every module with no body — which is every
            # program on this path, since a program enters its body through
            # the startup stub instead — so the key is inert unless a dylib
            # reads it.
            # The library floor initializer, when there is one, is FIRST: the
            # guarded prologues in the bodies read the floor it fills, and the
            # loader runs these in order before any export can be called.
            "mod_init_addrs": (
                ([self.asm.labels[self._floor_init_label]]
                 if self._floor_init_label else [])
                + [self.asm.labels[f.name]
                   for f in M.load_time_module_bodies(functions, emit_startup)
                   if f.name in self.asm.labels]),
            # The SYMBOL NAMES of `mod_init_addrs`, same order: a dylib's
            # `-exported_symbols_list` may only name symbols the object DEFINES,
            # and the load-time address array is data, so `-dead_strip` needs
            # each body as a rooted export or it removes code the image calls.
            "mod_init_syms": (
                ([self._floor_init_label]
                 if self._floor_init_label else [])
                + [f.name for f in M.load_time_module_bodies(functions, emit_startup)
                   if f.name in self.asm.labels]),
            # The EXCEPTION KIND TABLE, published rather than recomputed and put
            # in `info` for both proof generators to read, because the word an
            # unwinder writes on one side has to mean the same integer on the
            # other (`model.exception_kind_table`'s docstring). Nothing reads it
            # yet — see the (deleted) doc on the unemitted ARM try-handler arm
            # §5, where this is step 2 of 6. `info` rather than a re-derivation
            # here is the point: x86-64's `info` carries the same table from the
            # same publisher, so a proof that reads one cannot drift from the
            # other.
            "exception_kinds": M.exception_kinds(),
            # The INTERN TABLE, keyed by DECODED text: a string literal's value
            # on this path is the address of its bytes, and this is where those
            # addresses are.  `self._str_intern` is interning by content, so it
            # is one entry per distinct string and the mapping is 1:1 — which is
            # what lets a proof generator state "the machine's x0 holds THIS
            # word" about a call's string argument instead of fabricating one.
            # Published rather than recomputed: the label spelling is
            # `str_<emission counter>`, so the address is not derivable from
            # the text without replaying the emitter's own emission order.
            "str_addrs": {
                text: self.asm.labels[label]
                for text, label in self._str_intern.items()
                if label in self.asm.labels},
            # PCs of the branches that test an `if`/`elif`/`while`/ternary
            # condition.  The proof generator needs these because a
            # short-circuit `and`/`or` in a condition emits a CBZ/CBNZ that
            # looks just like the `if`'s own branch, and picking the wrong one
            # makes it model the condition as the `and`/`or`'s left operand.
            "cond_branches": sorted(self._cond_branch_pcs),
        }
        return code, info

    def _build_object_file(self, code: bytes, info: dict, base_addr: int,
                           exports: list = None, data: bytes = b"") -> bytes:
        """Build a Mach-O object file from pre-compiled code and info.

        This uses the assembler state (extern_refs, relocs, labels) from a
        previous compilation that was done with skip_adrp_resolution=True.
        """
        from formal.macho_object import MachOObjectBuilder, Symbol, N_SECT, N_UNDF, Relocation, Section
        from formal.macho_object import add_external_call_reloc, macho_symbol_name
        from formal.macho_object import Arm64Reloc
        import struct

        # LOCAL BRANCHES CARRY A RELOCATION TOO, and this is the whole reason
        # a module library used to die on the first call into its own code.
        #
        # `resolve()` patches a `bl`/`b` to a local label with the delta the
        # CODEGEN's layout implies, and the object then has no record that the
        # branch targets that atom at all. A dylib is linked with
        # `-dead_strip`, whose roots are the exported symbols only: an internal
        # helper reached through such a branch (ast.mojo's `_lex`, shlex's
        # scanners, re's parser) has NO incoming relocation, so ld64 considers
        # it dead, deletes it, and compacts the section. The branch keeps its
        # old delta and lands in the middle of whatever moved into that place --
        # measured: `tokenize_from`'s `bl _lex` landed 0x45d0 BEFORE the dylib's
        # __TEXT, in unmapped memory, because everything between the two atoms
        # had been stripped (object __text 0x1bb98, linked __text 0x7a74).
        #
        # So a CALL becomes a real ARM64_RELOC_BRANCH26 against a local
        # symbol. Its addend is the instruction's own imm26, so that field is
        # ZEROED here: ld64 writes target - pc itself, which is also what keeps
        # the call right after dead_strip moves either end.
        #
        # ONLY `bl`, never `b`. A relocation target becomes an ATOM boundary,
        # and atoms are laid out (and dead-stripped) independently: a `b` to a
        # loop head is a label in the MIDDLE of a function, so relocating it
        # splits the function at the loop head and the fall-through remainder
        # -- which no relocation refers to -- is dropped. Measured: doing this
        # for `b` too made `show`'s body end after 176 bytes and fall through
        # into the next function. A `bl` target is a function entry, which is
        # already a boundary, so nothing falls through it.
        code = bytearray(code)
        _local_branch_relocs: list[tuple[str, int]] = []
        for kind, label, pos in self.asm.relocs:
            if kind != "rel" or label not in self.asm.labels:
                continue
            text_offset = pos - base_addr
            if not 0 <= text_offset <= len(code) - 4:
                continue
            insn = struct.unpack_from("<I", code, text_offset)[0]
            if (insn >> 26) != 0x25:                 # BL
                continue
            struct.pack_into("<I", code, text_offset, insn & 0xFC000000)
            _local_branch_relocs.append((label, text_offset))

        # Create object builder
        builder = MachOObjectBuilder()

        # Emit the code into __text section
        builder.emit_code("__text", bytes(code))

        # Emit the module-global DATA image (module slots, the reserved stack
        # words, container blobs). `build.globals_base` maps the segment at a
        # fixed address and every slot access is an absolute reference computed
        # from it, so the section must be present and the caller places it
        # there (`-segaddr __DATA`). Without this an image that reads a module
        # global or the stack floor faults on a page no segment covers.
        if data:
            _dsect = builder.add_section(Section(name="__mojodata",
                                                 segname="__DATA", align=3))
            builder.emit_code("__mojodata", data)
            # A root for `-dead_strip` and the address the second pass
            # measures (`model.DATA_START_SYMBOL`'s comment).
            builder.add_symbol(Symbol(
                name=macho_symbol_name(M.DATA_START_SYMBOL), type=N_SECT,
                sect=_dsect, value=0, extern=True))

        # Add relocations for external calls
        for sym, addr, size, kind in self.asm.extern_refs:
            if kind == "bl":
                # The address is absolute (base_addr + offset in text section)
                # Convert to offset within __text section
                text_offset = addr - base_addr
                add_external_call_reloc(builder, text_offset, sym)

        # Add relocations for local labels that use ADRP/ADD (string literals, lambda names, etc.)
        # After compilation with skip_adrp_resolution=True, self.asm.relocs
        # contains only the adrp relocs for local labels (preserved by resolve())
        # Only add relocations for labels defined in this object file (in self.asm.labels)
        for kind, label, pos in self.asm.relocs:
            if kind == "adrp" and label in self.asm.labels:
                # The ADRP instruction is at pos, ADD is at pos+4
                # Convert absolute address to section offset
                text_offset = pos - base_addr
                label_offset = self.asm.labels[label] - base_addr
                
                # First add the symbol, then get its index for the relocation
                builder.add_symbol(Symbol(
                    name=label,
                    type=N_SECT,
                    sect=1,  # __text section
                    value=label_offset,
                    extern=False
                ))
                sym_idx = builder.get_symbol_index(label)
                
                # Add PAGE21 relocation for ADRP
                builder.add_relocation("__text", Relocation(
                    r_address=text_offset,
                    r_symbolnum=sym_idx,
                    r_pcrel=True,
                    r_length=2,
                    r_extern=True,
                    r_type=Arm64Reloc.PAGE21
                ))
                # Add PAGEOFF12 relocation for ADD (at pos+4)
                builder.add_relocation("__text", Relocation(
                    r_address=text_offset + 4,
                    r_symbolnum=sym_idx,
                    r_pcrel=False,
                    r_length=2,
                    r_extern=True,
                    r_type=Arm64Reloc.PAGEOFF12
                ))

        # The local-branch relocations the block above prepared: one symbol per
        # target label (shared with the adrp block, which may already have
        # defined it -- a duplicate symbol name is a link failure), then a
        # BRANCH26 whose addend is the zeroed imm26.
        for label, text_offset in _local_branch_relocs:
            if label not in builder.symbol_map:
                builder.add_symbol(Symbol(
                    name=label,
                    type=N_SECT,
                    sect=1,          # __text
                    value=self.asm.labels[label] - base_addr,
                    extern=False))
            sym_idx = builder.get_symbol_index(label)
            builder.add_relocation("__text", Relocation(
                r_address=text_offset,
                r_symbolnum=sym_idx,
                r_pcrel=True,
                r_length=2,
                r_extern=True,
                r_type=Arm64Reloc.BRANCH26))

        # The load-time initializer array's own symbols. `link.py` exports
        # these (an exported symbol is a `-dead_strip` root; the array holds
        # bare addresses, which the linker cannot see as a reference), so the
        # object must DEFINE each one or the link fails with
        # "Undefined symbols ... referenced from <initial-undefines>".
        # ONE symbol per NAME: ld64 asserts ("malformed atom files with
        # duplicate names") when an object defines the same name twice, which
        # happens when the FIRST function of a module dylib is its
        # `__module_body__` (then `func_name` and the initializer entry name the
        # same label). Tracked here rather than in the builder because the same
        # guard has to cover the export table and the undefined list too.
        _sym_added = set()
        # Collect module initializer symbols for __mod_init_func section
        _mod_init_symbols = []
        for _mis in (info.get("mod_init_syms") or []):
            # `self.asm.labels`, not `info["labels"]`: the floor initializer is
            # an INTERNAL label and `info["labels"]` deliberately omits those.
            _mia = self.asm.labels.get(_mis)
            if _mia is None:
                continue
            _msym = macho_symbol_name(_mis)
            if _msym in _sym_added:
                continue
            _sym_added.add(_msym)
            _mod_init_symbols.append(_msym)
            builder.add_symbol(Symbol(
                name=_msym,
                type=N_SECT,
                sect=1,  # __text section
                value=_mia - base_addr,
                extern=True
            ))

        # Add __mod_init_func section for module initializers
        if _mod_init_symbols:
            builder.add_mod_init_func(_mod_init_symbols)

        # Add symbols for all external symbols (undefined, to be resolved at link)
        external_syms = info.get("external_syms", [])
        for sym in external_syms:
            _esym = macho_symbol_name(sym)
            if _esym in _sym_added:
                continue
            _sym_added.add(_esym)
            builder.add_symbol(Symbol(
                name=_esym,
                type=N_UNDF,
                extern=True
            ))

        # Add symbols for exported functions (with mangled names)
        labels = info.get("labels", {})
        if exports:
            for exp in exports:
                symbol = exp.get("symbol")
                name = exp.get("name")
                if symbol and name and name in labels:
                    # Symbol value is section-relative offset
                    _xsym = macho_symbol_name(symbol)
                    if _xsym in _sym_added:
                        continue
                    _sym_added.add(_xsym)
                    addr = labels[name]
                    text_offset = addr - base_addr
                    builder.add_symbol(Symbol(
                        name=_xsym,
                        type=N_SECT,
                        sect=1,  # __text section
                        value=text_offset,
                        extern=True
                    ))

        # The STARTUP STUB's symbol: the process entry of an executable (the
        # stub is the image's first byte, so its section offset is 0). Absent
        # for a compiled dylib, which has no stub.
        _esym = info.get("entry_sym")
        if _esym and macho_symbol_name(_esym) not in _sym_added:
            _sym_added.add(macho_symbol_name(_esym))
            builder.add_symbol(Symbol(
                name=macho_symbol_name(_esym),
                type=N_SECT,
                sect=1,  # __text section
                value=0,
                extern=True
            ))

        # Add entry point symbol
        func_name = info.get("func_name") or "__module_body__"
        # For MH_OBJECT, symbol value is section-relative offset, not absolute address
        func_offset = info.get("func_offset", 0)
        text_offset = func_offset - base_addr
        if macho_symbol_name(func_name) not in _sym_added:
            _sym_added.add(macho_symbol_name(func_name))
            builder.add_symbol(Symbol(
                name=macho_symbol_name(func_name),
                type=N_SECT,
                sect=1,  # __text section
                value=text_offset,
                extern=True
            ))

        # Build and return object file
        obj = builder.build()
        return obj

    def emit_object(self, stmts: list, base_addr: int = 0x100000014,
                    emit_startup: bool = True, structs: list = None,
                    exports: list = None,
                    data: bytes = b"") -> tuple[bytes, dict, bytes]:
        """Compile and emit a Mach-O object file (MH_OBJECT) for the given module.

        This uses the system linker path: emit a .o file with proper relocations
        that can be linked by clang/ld64.

        `exports` is a list of export dicts (from _formal_exports) containing
        the mangled symbol names that should be exported from this object file.

        Returns (object_file_bytes, info_dict, code_bytes).
        """
        # Enable object file mode: skip ADRP resolution for string literals
        self.asm.skip_adrp_resolution = True

        # First, compile to get the code and external symbol info
        # We need to capture extern_refs before they're resolved
        code, info = self.compile(stmts, base_addr, emit_startup, structs)

        # Disable object file mode for subsequent compilations
        self.asm.skip_adrp_resolution = False

        # Build object file from the compiled state
        obj = self._build_object_file(code, info, base_addr, exports, data)
        return obj, info, code

    @property
    def func_name(self):
        return self._current_function or ""

    def _emit_function(self, f: F.FunctionDef, label: str = None) -> None:
        self._current_function = f.name
        # The loop-bound flags of this body, BEFORE any store or load can
        # happen in it: the prologue's own `_store_var` calls (argument homes)
        # run through the flag hook, and a flag table that is set later would
        # miss a store of a flagged name that the prologue makes.
        # `model.loop_bound_flags` is the one reader, shared with x86-64's
        # `_emit_function` and the allocator's `_collect_var_names`, so the
        # name, the `_lb{i}` home and the check cannot disagree about which
        # loops are flagged.
        self._lb_flags = {name: f"_lb{i}"
                          for i, name in enumerate(sorted(
                              M.loop_bound_flags(f)))}
        self._mub = set(self._lb_flags)
        # The error label every check in this body branches to, keyed on the
        # per-DEFINITION label: two overloads of one name are two bodies, and
        # a shared `{name}_unbound` label would be a second binding the moment
        # the second flagged body emitted it, which `Assembler.label` refuses
        # — the same reason every control label in this file carries a
        # per-site counter or a per-definition prefix.
        if self._lb_flags:
            _entry = label if label is not None else f"{f.name}__def1"
            self._lb_unbound_label = f"{_entry}_unbound"
        else:
            self._lb_unbound_label = None
        # The whole image's `{function: struct}` table for the functions that
        # RETURN a frame, published by `formal/build.py`'s fixpoint.  It is
        # read twice and for two different questions: whether THIS function is
        # one (the callee half, below) and whether a call site in it is one
        # (the caller half, in `_emit_call`).  One table for both, because two
        # answers to "does callee F return a frame" is the disagreement that
        # makes a caller reserve a block the callee never writes.
        self._image_returns_frame = dict(
            getattr(f, "_image_returns_frame", None) or {})
        # The same shape for a CONTAINER this image hands back, published beside
        # it by the same pass (`formal/build.py`'s `check_module_symbols`) and
        # for the same reason: the sizes belong to the CALLEE's body and the
        # emitter asking is the caller's, with no unit in hand.
        self._image_returns_container_bytes = dict(
            getattr(f, "_image_returns_container_bytes", None) or {})
        # The FUNCTION NODE, not just its name.  The pointer value model reads
        # a receiver's declared type from the function being emitted — a
        # parameter annotation, a `var p: Pointer[T]`, the bindings of a name —
        # and `_current_function` is a string, so it cannot answer any of those.
        self._cur_fn = f
        # This function's LOCAL names, which is what decides whether a bare
        # name is served from `__DATA` or from a register — see
        # `_module_global`. Built from the same shared allocation order the
        # registers come from, so the two cannot disagree.
        self._fn_local_names = set(_collect_var_names(f))
        # THIS DEFINITION's entry label, from the pre-pass in `compile()` — not
        # `f.name`, which is the name a CALL uses and which a second definition
        # of the same name shares.
        self.asm.label(label if label is not None else f"{f.name}__def1")

        # The by-reference RECEIVER locals first, because `_allocation_order`
        # reads `f._address_taken` to decide which names spill and this is what
        # completes the answer. It has to happen here rather than in the build
        # pass for the cross-module calls: `_prepare_functions` runs before the
        # imports resolve, so at build time there is no declaration to ask
        # (`formal/imports.py`'s `external_declarations` is read later, into
        # `self._extern_decls`). Publishing back onto the function keeps
        # `var_register_map` \u2014 the proof generator's reader of the same
        # allocation \u2014 in step.
        self._statement_calls = M.statement_call_ids(f)
        self._address_taken_for(f)
        var_names = _allocation_order(f)
        # The RETURNED-FRAME convention, set up before the locals so that the
        # hidden word has a home of its own.  A function that returns a frame
        # address takes one extra trailing argument — the address of a block in
        # its CALLER's scratch — and `return <frame>` becomes "copy the block
        # to that word, return that word".  The word is kept in an ordinary
        # local's home rather than a dedicated register so that it goes
        # through `_load_var`/`_store_var` like every other value on this path:
        # a register of its own would be a second answer to "where does a
        # function keep a word", and the one that has to hold it is the same
        # answer for a spilled local and a register local.
        # THIS function's own answer, from `formal/build.py`'s per-function
        # table — not `self._image_returns_frame.get(f.name)`, which is the
        # by-name JOIN. Two definitions of one name can disagree about whether
        # they return a frame (a Mojo overload pair where one ends `return
        # self` and the other `return self.other[…](…)`), and the by-name table
        # then gives both the same answer, so the hidden trailing block argument
        # is passed to a definition that does not want it or withheld from one
        # that does. The join is still what `_emit_call` asks, since a call site
        # carries a name; the by-name table stays name-keyed for that reason.
        self._returns_frame = getattr(f, "_returns_frame_struct", None)
        self._returns_heap = getattr(f, "_returns_heap", False)
        if self._returns_frame is None:
            # A function that never went through the frame analysis (a
            # synthetic one in an emitter unit test) has no per-function answer,
            # so fall back to the by-name table rather than to nothing.
            self._returns_frame = self._image_returns_frame.get(f.name)
        if self._returns_frame is not None and f.name == self._entry_name:
            # The ENTRY has no caller to reserve a block, so the convention has
            # nothing to hand it.  Refused here, where which function is the
            # entry is already known, and with the SHARED message so x86-64
            # says the same thing about the same program.
            raise CodegenError(M.entry_frame_return_refusal(f.name))
        if self._returns_frame is not None and getattr(
                f, "_frame_return_problems", None):
            # The build pass parked a returned-frame refusal for this function
            # and its entry points raise it after the imports resolve.  Reaching
            # an emitter with one still parked means this function was compiled
            # outside those entry points, and compiling it would emit a plain
            # address return on the paths that do not return a frame — the
            # silent wrong number the parked refusal exists to prevent.  The
            # SAME text either way, because it is the same parked message.
            raise CodegenError(f._frame_return_problems[0])
        # The BY-REFERENCE RECEIVER, the other hidden convention, and it is read
        # off the function node for the same reason `_returns_frame` is: the
        # build pass (`formal/build.py`'s `_take_the_receiver_by_reference`)
        # decided it from the receiver's declared convention and the owner's
        # field count, and this emitter must not answer that question a second
        # time.  `_recv_ref_receiver` names the receiver whose value lives in
        # the CALLER's one-word cell at the address this function receives in
        # argument 0; `_recv_ref_sites` is this function's own table of the
        # hand-offs it MAKES (`model.struct_returned_frame_sites`'s shape).
        self._recv_ref_receiver = getattr(f, "_recv_ref_receiver", None)
        self._recv_ref_sites: dict = dict(
            getattr(f, "_recv_ref_sites", None) or {})
        if self._returns_frame is not None:
            var_names = list(var_names) + [_SRET_LOCAL]
        if self._recv_ref_receiver is not None:
            var_names = list(var_names) + [_RECV_CELL_LOCAL]
        n_reg = min(register_home_count(f) + len(var_names) - len(
            _allocation_order(f)), len(_CALLEE_SAVED))
        self._var_regs = {name: _CALLEE_SAVED[i]
                          for i, name in enumerate(var_names[:n_reg])}
        self._var_spills = {name: i
                            for i, name in enumerate(var_names[n_reg:])}
        self._spill_bytes = 8 * len(self._var_spills)
        if self._spill_bytes > _SCRATCH:
            raise CodegenError(
                f"{f.name}: too many variables "
                f"({len(var_names)}; spill {self._spill_bytes} > {_SCRATCH})")
        # Spill slots sit at the TOP of the scratch (just below the
        # saved-pair area); list/dict blobs grow from the bottom and
        # must stop before the first spill slot.
        self._blob_cap = _SCRATCH - self._spill_bytes
        self._npairs = max(1, (n_reg + 1) // 2)
        # Receiver frames for this function's multi-field structs. They live at
        # the BOTTOM of the same reserved scratch the list/dict blobs use, and
        # the blob cursor starts ABOVE them, which is the whole of the
        # placement argument:
        #
        #   * a callee's scratch begins below the caller's SP, so a callee's
        #     frames and a callee's blobs are both below every frame the
        #     CALLER owns — a method cannot overwrite the receiver it was
        #     handed, and two frames created by the same function are at
        #     different offsets and so cannot alias;
        #   * a blob created in the same function starts past the frames, so
        #     `self.items.append(1)` inside a method cannot scribble on the
        #     receiver it is appending to.
        #
        # `Refine.FrameOk`'s window is `SP + j` for `j >= 0`, so a frame at
        # `SP + k` is INSIDE it and a method that writes its receiver does not
        # satisfy `FrameOk` — which is why the callee contract for a method is
        # `Refine.FrameOk_except`, the predicate
        # the wide-receiver-by-reference contract (formerly documented in a deleted FORMAL doc) lands for exactly this.
        # The layout itself is `formal/model.py`'s, so the x86-64 backend
        # reserves the same bytes in the same order.
        self._frame_sites = M.struct_constructor_sites(f, self._structs)
        # The BLOCK size, not the frame size: a site whose struct has a
        # typed-nested field reserves that nested frame too, and the blob cursor
        # has to start above the lot or a blob would land on one.  Reading the
        # block from the shared model rather than summing frame bytes here is
        # what keeps the two backends reserving the same bytes in the same
        # order — and it is `struct_constructor_site_bytes`, not
        # `struct_frame_block_bytes`, because a ONE-FIELD struct whose sole field
        # holds a frame reserves the NESTED block alone (there is no object: the
        # value is the nested frame's address). One reader of that size, so a
        # site can never be reserved one amount and laid out another.
        self._frame_recv_bytes = sum(
            M.struct_constructor_site_bytes(st, self._structs)
            for st, _off, _nested in self._frame_sites.values())
        # Blocks for frames this function RECEIVES from a callee that returns
        # one.  The same region as the constructor frames and the same reason:
        # a returned block has exactly the lifetime a local one has — both live
        # in the creating function's scratch and die with it — so it goes at the
        # bottom of the same reserved scratch and the blob cursor starts above
        # the lot.  The layout is the shared model's, so x86-64 reserves the
        # same bytes at the same offsets and a returned frame cannot be correct
        # on one machine and a use-after-free on the other.
        # `model.frame_returning_predicate`, NOT `self._image_returns_frame.get`:
        # `struct_returned_frame_sites` takes a TWO-argument predicate and
        # `dict.get` takes `(key, default)`, so handing it the bound method
        # answers "no" with the bound NAME and treats every call in the module as
        # returning a frame.  The model's comment there has the measurement: five
        # wasted instructions per call, and a nine-argument call refused for an
        # argument it never had.
        self._ret_frame_sites = M.struct_returned_frame_sites(
            f, self._structs,
            M.frame_returning_predicate(self._image_returns_frame))
        self._ret_frame_base = self._frame_recv_bytes
        self._ret_frame_bytes = sum(v[2] for v in self._ret_frame_sites.values())
        self._frame_slots = dict(getattr(f, "_frame_slots", None) or {})
        # `{"h.a.b": slot}` — a NESTED frame read, two loads rather than one,
        # and a separate table because a `_frame_slots` entry is one load and a
        # null in it is indistinguishable from "this field has no slot", which
        # is the disagreement `formal/build.py` exists to keep apart from
        # "this field is nested".
        self._frame_nested_slots = dict(
            getattr(f, "_frame_nested_slots", None) or {})
        self._frame_holders = set(getattr(f, "_frame_holders", None) or ())
        # `{holder name: [StructDef, …]}` — formal/build.py's recognition table,
        # published so a COPY construction can ask what the word it is handed
        # actually is.  A copy needs a base to copy from and the holder
        # analysis is the only thing in the compiler that can say a word is a
        # frame address, so the copy's decision and the emitter's come from the
        # same table rather than from two walkers that could disagree.
        self._frame_candidates = dict(
            getattr(f, "_frame_candidates", None) or {})
        # `{name: [StructDef, …]}` — the ONE-WORD mirror of the above, and the
        # second thing a word can be that is not an integer and not a frame: a
        # struct of exactly one field has no block, so `P(7)` binds a plain word
        # that IS `P`'s only field and every frame table is silent about it.
        # Published for the same reason the frame one is — a consumer that has
        # to know what a word is asks the table the analysis already built
        # rather than re-deriving the recognition (see `_printf_arg_is_text`).
        self._one_word_candidates = dict(
            getattr(f, "_one_word_candidates", None) or {})
        # `{name: declared return annotation}` — the evidence a construction
        # argument needs to be told apart from a container returned by a
        # callee.  Read once per function from the same function table the
        # emitter already has, so the answer cannot differ from the one the
        # build pass reached.  `CalleeReturnTable` rather than the bare mapping
        # because the construction pass also asks the SECOND question — what a
        # callee that declares no return type returns — and a second table
        # threaded through three callers is a second thing to keep in step.
        self._return_types = M.CalleeReturnTable(
            self._functions.values(), int_names=TYPE_NAMES,
            string_names=STRING_TYPE_NAMES)
        # What an UNANNOTATED parameter holds, agreed over every call site — the
        # hook `ValueKinds` asks, and the one reader for both backends
        # (`ParameterKindReader`), so the two architectures cannot disagree about
        # whether a word arriving from a caller is a `char *`. Lazy: a module
        # that annotates its parameters never walks its own bodies for it.
        self._param_kinds = M.ParameterKindReader(
            self._functions.values(), self._return_types)

        self._call_types = {
            g.name: resolve(parse_type_name(g.return_type) or DEFAULT_INT_TYPE)
            for g in self._functions.values()
        }
        self._vtypes = function_var_types(f, self._call_types)
        self._pending_finally = []
        self._emitting_finally = set()
        self._finished_finally = set()
        # Blocks for CONTAINERS this function RECEIVES from a callee that returns
        # one, and the COPY after each such call that fills them.  The third kind
        # of block in the same reserved region as the constructor frames and the
        # returned-frame blocks, for the same reason: a block reserved here is in
        # THIS function's scratch, so it lives exactly as long as the value bound
        # to it — which is what makes a handed-back container readable after the
        # caller's next call rather than readable only before it.
        #
        # `_image_returns_container_bytes`, NOT `self._image_returns_frame`: the
        # two tables answer different questions about the same kind of value, and
        # one is BYTES rather than a struct.  The sizes are an over-estimate (see
        # `model.returned_container_blob_bytes`), so the copy can read a few words
        # past the callee's own blob; those words are past its COUNT, which is
        # what decides how many of them any reader can reach.
        self._ret_blob_sites = M.container_returned_blob_sites(
            f, self._image_returns_container_bytes)
        self._ret_blob_base = (self._frame_recv_bytes + self._ret_frame_bytes)
        self._ret_blob_bytes = sum(v[0] for v in self._ret_blob_sites.values())
        if self._ret_blob_base + self._ret_blob_bytes > self._blob_cap:
            raise CodegenError(M.frame_blob_refusal(
                "a container handed back by a call",
                self._ret_blob_base + self._ret_blob_bytes, self._blob_cap))
        # The blob cursor starts ABOVE the receiver frames AND above the blocks
        # reserved for frames this function receives, not at the bottom of the
        # scratch: the frames live there (see above) and a blob must not land
        # on one.
        self._list_cursor = (self._frame_recv_bytes + self._ret_frame_bytes
                            + self._ret_blob_bytes)
        self._materialised = {}
        # The comprehension-element RELOCATION context: `(res_offset, cap)`
        # pushed by `_emit_compr_gen`'s leaf around an element
        # `model.comprehension_element_is_relocatable` accepts, so the
        # container literals the element builds reserve a `cap`-slot array
        # and recompute their base from the result's count
        # (`_emit_relocated_list_base`) instead of one shared blob the
        # per-iteration copy would alias. Empty otherwise; x86-64's twin.
        self._compr_reloc = []
        self._for_list_depth = 0
        self._compr_depth = 0
        # The RESULT blob size of the most recently emitted comprehension, so a
        # comprehension used as another comprehension's ELEMENT can be byte-
        # copied per iteration (`_materialize_compr_element`). The element's own
        # top-level comprehension finishes LAST of the comprehensions its
        # emission reaches, so after `_emit_expr(element)` this holds the size
        # to copy. 0 means "no comprehension emitted here".
        self._last_compr_result_size = 0
        # The SIZE of the result blob the last `_emit_list_concat` reserved, for
        # the same reason and the same reader: a `+` whose element is a
        # comprehension element reserves its two operands' blobs first and its
        # result last, so the ledger delta is bigger than the blob X0 points at
        # and the per-iteration copy has to be sized from the result alone.
        # `_emit_list_concat` is the one place that reserved it. 0 means "no
        # concat emitted here", and a 0 there is a refusal rather than a
        # zero-byte copy.
        self._last_concat_result_bytes = 0
        self._container_ctx = 0
        self._string_vars = set()
        self._dict_vars = set()
        self._set_vars = set()
        self._tuple_vars = set()
        self._blob_vars = set()
        self._blob_var_est = {}
        self._blob_loop_stack = []
        # …seeded with the module globals this function mentions, because the
        # literal that says what they hold is in the MODULE's statement list and
        # `_note_binding` only ever sees this function's. Seeded BEFORE the body
        # is walked, and not instead of it: a name the function also binds is
        # still module-scoped until the local store, which is the same
        # order-dependent rule the local marks already implement.
        self._note_global_kinds(f)
        self._fd_vars = set()
        self._conversion_vars = set()
        self._comptime_vals = {}
        self._comptime_list_asts = {}
        self._str_lit_vals = M.once_bound_string_literals(f)
        # What each local holds (see model.ValueKinds) and how much room each
        # list literal needs for `append`. Both are properties of the whole
        # function, so they are computed once here rather than guessed at each
        # use site: `_string_vars` above is the flow-sensitive half of the same
        # question, and the two are combined (never contradicted) in
        # _expr_str_kind.
        self._vkinds = self._scan_value_kinds(f)
        # `{name: DictExpr}` for the locals of THIS function whose only binding
        # is a dict literal — the evidence `S(a=1, **d)` needs to un-spread `d`
        # the same way it un-spreads a literal (`model._unspread_keyword_mappings`).
        # Computed once here, beside `_vkinds`, because it is the same
        # whole-function property and the build pass computes it the same way.
        self._spread_mappings = self._vkinds.dict_inits()
        self._list_caps, self._list_caps_by_name = self._scan_list_caps(
            f, self._vkinds)
        self._dict_caps, self._dict_caps_by_name = M.dict_store_capacity(
            f, M.dict_store_sites(f))

        # Prologue: save FP/LR, set FP, save callee-saved var regs, move each
        # incoming argument into ITS OWN callee-saved home (always arg0 into
        # X19, matching formal — even with 0 params), narrow-extend each to its
        # declared width, SUB SP frame.
        #
        # **The stack-floor guard goes FIRST, before the `stp` below, and that
        # position is load-bearing rather than tidy.** It used to be emitted
        # after `_emit_sub_imm(sp, _SCRATCH)`, which meant the frame was already
        # reserved AND the saved registers already pushed by the time the guard
        # compared anything — so the frame that crossed the real stack limit had
        # already touched the memory below it, and no arithmetic in the guard
        # could have saved the process. Measured, arm64, `deep(n)`,
        # `ulimit -s 2048`, where the usable stack is exactly 14 frames:
        # `n=13` exits 0 and `n=14` dies with SIGSEGV and no output. Under the
        # default `ulimit -s 8176` the same binary refuses at depth 59 with a
        # status and never crashes, because 8 372 224 is not a multiple of
        # 131 072 and the extra frame lands inside `STACK_FLOOR_MARGIN_BYTES`.
        # See `model.stack_floor_budget_for_limit`, which is the arithmetic and
        # the measurement; `model.stack_floor_guarded_names` is which prologues get
        # this at all, and `model.stack_floor_address` is the sequence.
        #
        # It is safe here because it touches no stack memory: the floor word and
        # the cached limit are both `__DATA` addressed by ADRP/ADD, the SP it
        # reads is the caller's own, and the trap it may fall into is the raw
        # `svc` sequence (which is why this trap is not `_emit_exit` and does no
        # `fflush` — see `_emit_stack_floor_guard`).
        self.asm.emit(encode_stp_sp_pre(29, 30))
        self.asm.emit(encode_mov_zr_xn(29, 31))  # MOV X29, SP
        # The caller's callee-saved registers are pushed BEFORE the argument
        # homes below overwrite them (the homes ARE X19..X28). The guard comes
        # after the homes and emits no call of its own — the runtime limit read
        # is in the startup stub (`_emit_stack_floor_init`) — so it destroys no
        # argument.
        for i in range(self._npairs):
            self.asm.emit(encode_stp_sp_pre(19 + 2 * i, 20 + 2 * i))
        # The module-global initializer, LAZILY: a function that touches a
        # global checks a flag and fills the slots if they are not filled yet.
        # Placed here — after the frame is established and the callee-saved
        # registers are saved, before anything can read a slot — because the
        # prologue above is what makes X16/X17 available to it. See
        # `_emit_global_init` for why this is CODE and not a relocation, and
        # `model.initialization_is_lazy` for why it is not in the startup stub.
        if M.function_touches_globals(f):
            self._gi_counter += 1
            self._emit_global_init(skip_label=f"__gi_done_{self._gi_counter}")
        self.asm.emit(encode_mov_zr_xn(19, 0))   # MOV X19, X0 (argument 0)
        # AAPCS delivers argument i in Xi on entry, and Xi is caller-saved —
        # so arguments 1..7 have to be moved into the callee-saved register
        # they were allocated to BEFORE anything clobbers X0..X7. Only arg0
        # used to be moved, which meant arguments 1..7 were read back from a
        # callee-saved home that still held the CALLER's value: every function
        # with 2+ parameters silently computed on garbage (`add2(3, 7)`
        # returned 232, not 307; `add3(1, 2, 3)` returned 24, not 10203).
        # Invisible in the single-argument cases the run tests cover, and
        # invisible to compilation — only running the binary shows it.
        # The incoming arguments, in ABI order: a generic function's comptime
        # parameters first (the call site passes them ahead of the runtime
        # ones), then its runtime parameters.
        incoming = M.incoming_args(f)
        if len(incoming) > _MAX_INCOMING_ARGS:
            # The other end of the same refusal. `_emit_call` catches a call
            # SITE with too many arguments, but a function can also be REACHED
            # without one — a dylib export, a reflection-resolved call, an
            # entry point the driver calls directly — and this used to answer
            # that by `break`ing out of the loop, which leaves every parameter
            # past the eighth with its home slot never written. The first read
            # of such a name then loaded whatever the slot held, so the value
            # was not merely wrong but BUILD-DEPENDENT. Refusing here means
            # the arity is rejected whichever way the function is entered.
            #
            # The limit is `_MAX_INCOMING_ARGS` and not `_ABI_ARG_REGS` because
            # the ninth argument onwards is a STACK argument, not an error: AAPCS
            # puts arguments 0..7 in X0..X7 and the rest in the caller's frame at
            # ascending offsets from the SP the callee enters with. See
            # `_load_home_from_stack` below, which is the other half of the same
            # convention as `_emit_call`'s `SUB`/`ADD`.
            raise CodegenError(
                f"{f.name}: {len(incoming)} parameters exceeds the "
                f"{_MAX_INCOMING_ARGS} the formal arm64 ABI passes ("
                f"{_ABI_ARG_REGS} in registers and "
                f"{_MAX_INCOMING_ARGS - _ABI_ARG_REGS} on the stack)")
        # Which incoming argument is the BY-REFERENCE RECEIVER, if this is such a
        # function. Not 0 unconditionally: a generic method's comptime
        # parameters are LEADING arguments (`model.incoming_args`, and
        # `_emit_call` prepends the bracket expressions), so
        # `def bump[T: Int](out self, k: Int)` receives its cell in X1.
        recv_idx = (len(_comptime_param_names(f))
                    if self._recv_ref_receiver is not None else None)
        for i, (pname, ptype) in enumerate(incoming):
            if i == recv_idx:
                # The receiver arrives as the ADDRESS of a one-word cell the
                # CALLER owns, not as the receiver. Park the address in a home
                # (every exit needs it, and X0..X7 are caller-saved), then read
                # the word out of the cell into X19 — so the "already in X19 by
                # the unconditional save above" invariant every other
                # first-parameter path relies on still holds, and the body reads
                # `self` as the VALUE it has always read. Every lowering below
                # is then unchanged, which is the point of doing it in the
                # prologue rather than rewriting the body's field accesses.
                self._store_var(_RECV_CELL_LOCAL, i)
                if i > 0:
                    # X16, NOT X19: for a generic method the receiver is not
                    # argument 0, and X19 already holds argument 0's value
                    # because it IS argument 0's home — `def bump[T](out self)`
                    # has `T` in X19, and loading the receiver there made the
                    # callee add the receiver's value instead of the bracket's.
                    # Measured, arm64: `c.bump[7](3)` printed `v=13` where the
                    # source says 15. X16 is the address scratch every other
                    # `_load_home_from_reg` caller borrows, so nothing else has
                    # to know this path exists.
                    self.asm.emit(encode_ldr_xt_xn_imm(16, i, 0))
                    self._load_home_from_reg(pname, 16, ptype)
                    continue
                self.asm.emit(encode_ldr_xt_xn_imm(19, 0, 0))
                if pname in self._var_spills:
                    self._load_home_from_reg(pname, 19, ptype)
                    continue
                if ptype is None:
                    continue     # a comptime parameter: already a full word
                self._emit_extend(19, 19,
                                  resolve(parse_type_name(ptype)
                                          or DEFAULT_INT_TYPE))
                continue
            if i == 0:
                # Already in X19 by the unconditional save above, which also
                # keeps the no-parameter case (unknown-name reads fall back to
                # X19 and so still see the entry argument).
                if ptype is None:
                    continue     # a comptime parameter: already a full word
                self._emit_extend(19, 19,
                                  resolve(parse_type_name(ptype)
                                          or DEFAULT_INT_TYPE))
                continue
            # An incoming argument register becomes this local's home — a
            # callee-saved register when one was left, a spill slot otherwise,
            # and the store is what makes the body read the caller's value
            # rather than whatever the slot held. ONE routine for the write,
            # because the returned-frame hidden word below has the same
            # requirement and is not a parameter: it is an address, so it must
            # not be narrowed to a declared width.
            self._load_home_from_reg(pname, i, ptype)
        # …and the ones past the eighth, which AAPCS does NOT pass in a
        # register.  Argument `8 + k` arrives at `[SP_in + 8k]`, and `SP_in` is
        # the SP this function was called with — which the prologue above has
        # already moved past, so the address is the frame pointer plus the
        # sixteen bytes of saved FP/LR: `[X29 + 16 + 8k]`.  Every one of those
        # offsets is ABOVE X29 and every spill slot is below it, so a parameter
        # home can never land on the argument it is being loaded from.
        #
        # Before this existed the answer was to refuse, and the refusal was
        # right about the ABI and wrong about the consequence: `pack(fmt, v0..v7)`
        # is nine arguments, and it is `formal/hostmods/struct.mojo`'s OWN
        # documented "a format I cannot serve returns an empty list" contract
        # that the caller could never reach.  `bugs/FORMAL_struct_pack_over_eight_
        # arguments.md` has the measurement and both halves of the mechanism.
        for i, (pname, ptype) in enumerate(incoming):
            if i >= _ABI_ARG_REGS:
                self._load_home_from_stack(pname, i, ptype)
        # The RETURNED-FRAME hidden word, moved from the register the caller
        # passed it in to its home, in the same place and for the same reason
        # as the parameters above: every incoming argument is caller-saved, so
        # anything still in X0..X7 when the body starts is the CALLER's value
        # again.  It is a full word and NOT extended — it is an address, and
        # narrowing it would be a pointer into the low half of a stack.
        if self._returns_frame is not None:
            sret_arg = len(incoming)
            if sret_arg >= _ABI_ARG_REGS:
                raise CodegenError(
                    M.returned_frame_convention_refusal(f.name, sret_arg)
                    or f"{f.name} needs one hidden word for the caller's block "
                       f"and there is no argument register left for it")
            self._load_home_from_reg(_SRET_LOCAL, sret_arg)
        # **The guard goes HERE: before this prologue pushes ANY further
        # register or reserves the frame.** That is the property to preserve if
        # this is ever moved again: before the `sub sp, #_SCRATCH`, because that
        # reservation is what the guard exists to catch. With the guard after
        # it, the frame had already been reserved — and the saved registers
        # already pushed — by the time anything compared SP, so a frame that
        # crossed the real limit had already touched the memory below it.
        # Measured, arm64, `deep(n)` under `ulimit -s 2048` where the usable
        # stack is exactly 14 frames: `n=13` exits 0 and `n=14` dies of SIGSEGV
        # with no output.
        #
        # Before the `sub sp, #_SCRATCH` because that reservation is what the
        # guard exists to catch: with the guard after it, the frame had already
        # been reserved — and the saved registers already pushed — by the time
        # anything compared SP, so a frame that crossed the real limit had
        # already touched the memory below it. Measured, arm64, `deep(n)` under
        # `ulimit -s 2048` where the usable stack is exactly 14 frames: `n=13`
        # exits 0 and `n=14` dies of SIGSEGV with no output.
        #
        # AFTER the argument moves. The guard is call-free now (it LOADS the
        # floor word, and the floor is filled once at load time by the startup
        # stub for a program or by `_emit_library_floor_init` for a library), so
        # it clobbers only X16/X17 and nothing it touches holds an argument. The
        # homes are still written first, so the order is one thing to reason
        # about for every guarded prologue: the argument homes, then the guard,
        # then the frame. The historical reason for this order was a `getrlimit`
        # call inside the guard, which clobbered every caller-saved argument
        # register; that call moved out of the prologue, and the placement
        # constraint that remains is the one below.
        #
        # **…which is why the homes are written BEFORE the guard and the pushes
        # that preserve them come AFTER it.** The registers are the homes, so
        # "the argument is saved" and "the home is on the stack" are two
        # different moments, and the guard has to sit between them: before the
        # first, or it destroys arguments 1..7; after the second, and this
        # prologue has touched the stack below the limit before anything
        # compared SP. Measured on the second: arm64, `deep(n)` under
        # `ulimit -s 2048`, where the budget is exactly 14 frames and the usable
        # stack is exactly 14 — with the pushes first, `k=13` answers `d=13` and
        # `k=14` dies of SIGSEGV with no output, which is the crash this whole
        # mechanism exists to replace. So the order is:
        #
        #     STP X29, X30 — STP X19..X28 — argument homes (X19..X28) — GUARD —
        #     SUB SP, #_SCRATCH
        #
        # and the one property to preserve if this is ever moved again is that
        # the guard sees an SP this prologue has not yet written to.
        if self.func_name in self._guarded_names:
            self._emit_stack_floor_guard()
        _emit_sub_imm(self.asm, 31, 31, _SCRATCH)

        # A loop-bound flag starts UNBOUND, the state the function entry has:
        # nothing has stored the name yet, so the read after an empty range
        # must take the error edge. Emitted after the frame is reserved,
        # because a flag in a spill slot is addressed from the frame pointer.
        for _lb_name in self._lb_flags.values():
            self.asm.emit(encode_movz_wd_imm(16, 0))
            self._store_var(_lb_name, 16)

        for stmt in f.body:
            self._emit_stmt(stmt)

        # The one place every unbound check branches to: the image has no way
        # to mean "unbound", so the read takes an error exit rather than
        # answering the caller's leftover — the same `CBZ` → exit(1) shape the
        # divide-by-zero guard emits, which is what keeps the proof generators'
        # walk from meeting an instruction it has no step for. It sits after
        # the body so the branch is forward everywhere, and before the
        # fall-through epilogue so a body that falls off its end still reaches
        # its own return.
        if self._lb_flags:
            self.asm.label(self._lb_unbound_label)
            self._emit_exit(1)

        if not _always_returns(f.body):
            if self._recv_ref_receiver is not None:
                # A body that falls off its end is an exit like any other, and
                # it is the one that used to be reached by the appended
                # `return self`.  The `movz #0` is the same word it emitted for
                # every other fall-through, and the caller of a mutator ignores
                # it.
                self._emit_receiver_writeback()
            self.asm.emit(encode_movz_wd_imm(0, 0))
            self._emit_epilogue()

        self._current_function = None

    def _emit_epilogue(self) -> None:
        _emit_add_imm(self.asm, 31, 31, _SCRATCH)
        for i in reversed(range(self._npairs)):
            self.asm.emit(encode_ldp_sp_post(19 + 2 * i, 20 + 2 * i))
        self.asm.emit(encode_ldp_sp_post(29, 30))
        self.asm.emit(encode_ret())

    def _spill_off(self, name: str) -> int:
        """X29-relative distance down to `name`'s spill slot.

        Slot i lives at `X29 - 16*npairs - 8*(i+1)` — the high end of the
        scratch, just below the saved-pair area. LDR/STR only
        take a non-negative unsigned offset, so callers materialize
        `X29 - off` into X17 first."""
        return 16 * self._npairs + 8 * (self._var_spills[name] + 1)

    def _load_var(self, name: str, dst: int) -> None:
        """dst = local `name`. Register homes MOV; spill slots LDR via X17.

        A FRAME SLOT is not a local at all: `name` is spelled `h.x`, `h` holds
        the address of `x`'s frame, and the value lives in memory at
        `[h, #8*slot]`.  Intercepted here rather than at every call site
        because every read of a field on this path — expression position,
        augmented assignment, a chained `a = b = …` — already funnels through
        this one function, so one branch here covers all of them and there is
        no second lowering to keep in step.

        A MODULE GLOBAL is also not a local, and for the sharper reason: its
        home has to outlive every frame, so it is in the image's `__DATA` and
        this is an ADRP/ADD to that address followed by a load. Intercepted
        here for the same reason as the frame slot, and for one more: the name
        is deliberately absent from `_var_regs`/`_var_spills` (see
        `_collect_var_names`), so this branch is the ONLY place it can be read
        from — there is no second home for a read to disagree with.

        A name in none of those tables has NO ADDRESS, and the two answers the
        old code gave it were the two answers the two architectures gave the
        same program: X19 (a callee-saved register holding whatever the caller
        left — measured, the `test_input` 10) and an immediate zero. So it
        refuses, with the name, and the build pass's `check_module_symbols` is
        the check that normally catches it first with a fuller story."""
        # A loop-bound flag gates the read: `name` is a `for` target whose
        # range is a run-time fact, the build-time state says the flag may be
        # ZERO here, so ask at run time — load the flag, branch on zero to the
        # function's one unbound exit. The same `CBZ` → `exit(1)` shape the
        # divide-by-zero guard emits. Every read of a local funnels through
        # here, which is what makes this one branch and the flag SET (in
        # `_store_var`) the whole discipline. A name not flagged in this body
        # skips it; a flag home (`_lb{i}`) is never a key of `_lb_flags`, so
        # the recursion terminates on the first step.
        lb = self._lb_flags.get(name)
        if lb is not None and name in self._mub:
            self._load_var(lb, 16)
            self.asm.emit(encode_cbz_xn(0, 16))
            self.asm.emit_label_rel(self._lb_unbound_label, here_offset=-4)
        slot = self._frame_slots.get(name)
        if slot is not None:
            self._emit_frame_load(name, slot, dst)
            return
        gslot = self._module_global(name)
        if gslot is not None:
            self._emit_global_load(gslot, dst)
            return
        # A NESTED frame slot is TWO loads and is checked before the one-load
        # table, because the name is `h.a.b` and the one-load table keys on
        # `h.a`: with the order the other way round, `h.a.b` misses the nested
        # table, misses the one-load table (no such key), misses the register and
        # spill homes, and reads X19 — which is the wrong answer this whole
        # interception exists to prevent, arrived at by a missing entry rather
        # than by a refusal.
        nested = self._frame_nested_slots.get(name)
        if nested is not None:
            # One entry per LEVEL, not one entry per chain: `formal/build.py`'s
            # `_fill_chain_levels` publishes `h.a`, `h.a.b`, `h.a.b.c` … and the
            # recursion below is what turns a read of the last of those into the
            # sequence of loads the others describe. `h.a.b` is the two loads
            # this table has always meant and `h.a.b.c` is the same sequence
            # with a third step, reached by asking about its own prefix rather
            # than by walking a list of slots: the temporary is X17 throughout
            # because a middle frame's ADDRESS is what the next step loads from,
            # so the last one reads the VALUE into `dst`.
            outer, _dot, _rest = name.rpartition(".")
            self._load_var(outer, 17)
            self.asm.emit(encode_ldr_xt_xn_imm(dst, 17, 8 * nested))
            return
        if name in self._var_regs:
            r = self._var_regs[name]
            if dst != r:
                self.asm.emit(encode_mov_zr_xn(dst, r))
            return
        if name in self._var_spills:
            off = self._spill_off(name)
            # `_spill_off` is the distance DOWN to the slot, so the
            # displacement is NEGATIVE. Passing the positive value here
            # addressed x29+off -- above the frame pointer, inside the
            # CALLER's frame -- and silently corrupted it. The unscaled form
            # takes a signed imm9, so it covers every offset from -8 to -256.
            if off <= 256:
                self.asm.emit(encode_ldur_xt_xn_imm(dst, 29, -off))
                return
            self.asm.emit(encode_mov_zr_xn(17, 29))
            _emit_sub_imm(self.asm, 17, 17, off)
            self.asm.emit(encode_ldr_xt_xn_imm(dst, 17, 0))
            return
        # A TYPE name read as a value is the FOURTH place a name's value comes
        # from, after the three above, and it is asked HERE — at the end, where
        # the X19 fall-through used to be — for two reasons. It is the only
        # reader of "does this name have a home" in the file, so putting the tag
        # anywhere earlier would mean a second one: measured, an arm in
        # `_emit_expr` before `_load_var` made `var Int = 7; printf("%d", Int)`
        # print the TAG of the type `Int` (-913451874) instead of the local's
        # 7, silently and on every such program. And a type has no home by
        # definition, so "no home" and "is a type" are not in competition here —
        # they are the same observation read twice.
        #
        # Asked of the shared model reader so this architecture and x86-64
        # cannot answer `t == Int32` differently, which for a tag is not a
        # diagnostic that differs but a comparison that comes out one way on one
        # side. `formal/build.py` places the name in a pre-pass, so a type
        # reaching here is a route that pass does not model, and the tag is
        # still the answer rather than the fall-through.
        tag = M.type_tag_for_name(name)
        if tag is not None:
            self._emit_mov_imm(f"X{dst}", tag)
            return
        # A FUNCTION of THIS image, read as a value, is its CODE ADDRESS.  Last
        # of the homes and not the first, because that is what makes shadowing
        # free: a local or a parameter spelled like a function is found by one of
        # the four arms above and never reaches here, which is the case
        # `test_formal_specialization.py`'s shadowing guard pins.
        #
        # It is `ADRP`+`ADD` and nothing else, and it is the assembler call a
        # STRING LITERAL's address already uses (`emit_adrp_add`), so the one
        # thing being invented here is that the label is code rather than data.
        # The label a NAME resolves to is bound after every body is out
        # (`compile()`'s `_entry_labels` loop) and `resolve()` runs after that,
        # so a function used as a value before its own definition is emitted is
        # the same address a direct call to it reaches.
        if name in self._functions:
            self.asm.emit_adrp_add(dst, name)
            return
        raise CodegenError(self._no_home(name))

    def _emit_stack_floor_init(self) -> None:
        """Read `RLIMIT_STACK` once and park the FLOOR in `__DATA`.

        Called from the STARTUP STUB (`compile`'s `emit_startup` branch, before
        the entry function is called) and from the LIBRARY's load-time
        initializer (`_emit_library_floor_init`), both outside every function
        body, and that placement is the whole reason this is its own method. The read
        is a `getrlimit` CALL, and a call inside a guarded prologue is a `BL` on
        a path `formal/arm64_proof_gen.py` WALKS.  The walker cannot follow a
        call out of the image, so the universal theorem HALTS at the first such
        call it meets on the entry's range: with the read in the prologue the
        theorem would state "the run reaches `getrlimit`" instead of anything
        about the program's own calls, for every guarded program in the corpus.
        Moving it here puts it BELOW `func_offset`, where no run test starts and
        no path tree walks; `_program_extern_calls` subtracts it by address for
        the same reason x86-64's `_program_externs` does.  (The same placement
        was originally forced by a count-based refusal -- two `getrlimit` sites
        plus the program's own call, "ONE halt address cannot discharge them" --
        which no longer exists, but the halt-at-the-first rule makes the
        boundary argument on its own.)

        The arithmetic is `model.stack_floor_budget_for_limit`:
        `budget = min(BUDGET, max(limit - MARGIN - frame, MIN))`, clamped with
        two taken-or-not branches rather than two `csel`, because `arm64_step`
        has no `csel` arm.

        `rlim_cur` is the FIRST word of `struct rlimit` on both targets this
        emits for (`__rlim_t` on Darwin, `__rlim64_t` on Linux, both
        `unsigned long`); `rlim_max` says nothing about what the kernel enforces
        and is not read. getrlimit's RETURN VALUE is a STATUS (0 or -1), not the
        limit — caching the status instead made the budget the compile-time
        `STACK_FLOOR_BUDGET_BYTES` on every process, which is the guard that
        never fires under a reduced `ulimit -s`.
        """
        # ON again, and the disarm this replaces was about the OLD container:
        # "classic dyld bind format not working on macOS 15+, causing getrlimit
        # GOT entry to remain 0 and crash at startup". That is a fact about the
        # hand-written `LC_DYLD_INFO_ONLY` bind stream, which the system linker
        # path no longer emits -- `getrlimit` now arrives through ld64's
        # `__TEXT,__stubs`, the same mechanism every other C call in every
        # library and program uses, so there is no GOT slot left to stay zero.
        # With the init disarmed the floor word was never written, every
        # prologue's `CMP/B.HS` compared against 0 and never fired, and
        # `deep(5000)` was a bare SIGSEGV again (measured: exit 139 on both
        # backends; with the init and the guard on: exit 2 with the trap
        # message).
        if self._globals_base is None:
            # No `__DATA`, so no word to keep the floor in. `formal/build.py`
            # always hands a base over — the data segment is unconditional since
            # the floor word landed — so this is the `_emit_global_init` shape
            # rather than a live case.
            return
        done_label = "sfinit_done"
        clamp_lo_label = "sfinit_cl"
        clamp_hi_label = "sfinit_ch"
        floor = M.stack_floor_address(self._globals_base)
        limit_word = M.stack_limit_address(self._globals_base)
        scratch = M.stack_scratch_address(self._globals_base)
        # Already read? The cached limit word is zero until this fills it.
        self._adrp_add_abs(16, limit_word)
        self.asm.emit(encode_ldr_xt_xn_imm(16, 16, 0))
        self.asm.emit(encode_cbnz_xn(0, 16))
        self.asm.emit_label_rel(done_label, here_offset=-4)
        # `getrlimit(RLIMIT_STACK, &rlim)`: X0 = the resource, X1 = a `__DATA`
        # address for the `struct rlimit` — never a stack address, because every
        # stack answer was measured to corrupt the program; see
        # `model.GlobalDataImage.stack_scratch_offset`. `_emit_extern_call`, NOT
        # `_emit_call`: the argument is the ADDRESS this method just computed
        # into X1, and `_emit_call` would EVALUATE its args into X0.. and
        # overwrite it.
        self.asm.emit(encode_movz_xd_imm(0, M.RLIMIT_STACK))
        self._adrp_add_abs(1, scratch)
        self._emit_extern_call("getrlimit")
        # `rlim_cur`, LOADED from the struct — getrlimit's return value in X0 is
        # a status, not the limit. X1 and X16 are caller-saved, so the scratch
        # address is re-derived rather than reused.
        self._adrp_add_abs(16, scratch)
        self.asm.emit(encode_ldr_xt_xn_imm(16, 16, 0))
        self._adrp_add_abs(17, limit_word)
        self.asm.emit(encode_str_xt_xn_imm(16, 17, 0))
        # budget = min(BUDGET, max(limit - MARGIN - frame, MIN)). `cmp x15, x14`
        # computes `x15 - x14`, so carry is set exactly when `x15 < x14` and
        # `b.hs` is its complement.
        _emit_sub_imm(self.asm, 15, 16, M.STACK_FLOOR_MARGIN_BYTES + _SCRATCH)
        self._emit_mov_imm("X14", M.STACK_FLOOR_MIN_BUDGET_BYTES)
        self.asm.emit(encode_cmp_xn_xm(15, 14))
        self._emit_b_cond_to("hs", clamp_lo_label)
        self._emit_mov_imm("X15", M.STACK_FLOOR_MIN_BUDGET_BYTES)
        self.asm.label(clamp_lo_label)
        self._emit_mov_imm("X14", M.STACK_FLOOR_BUDGET_BYTES)
        self.asm.emit(encode_cmp_xn_xm(15, 14))
        self._emit_b_cond_to("lo", clamp_hi_label)
        self._emit_mov_imm("X15", M.STACK_FLOOR_BUDGET_BYTES)
        self.asm.label(clamp_hi_label)
        # floor = SP - budget, with the frame already inside the budget
        # (`stack_floor_budget_for_limit` subtracts it).
        self.asm.emit(encode_add_xd_xn_imm(16, 31, 0))
        self.asm.emit(encode_sub_xd_xn_xm(16, 16, 15))
        self._adrp_add_abs(17, floor)
        self.asm.emit(encode_str_xt_xn_imm(16, 17, 0))
        self.asm.label(done_label)

    def _emit_library_floor_init(self) -> None:
        """The LIBRARY's load-time stack-floor initializer, as a function.

        A program's floor is filled by its startup stub, which runs once before
        `main`. A LIBRARY has no stub (`emit_startup=False`), so before this its
        floor word was never written: every guarded prologue loaded zero, `SP >=
        0` always held, and a recursive export that exhausted the stack died with
        SIGSEGV rather than the trap the guard exists to give. Measured on a
        dylib built from `def deep(n): ... return 1 + deep(n - 1)`, which
        answered signal 11 at depth 240 (`test_formal_dylib.py`'s
        `test_a_dylib_export_traps_at_its_stack_floor`).

        Filling the floor LAZILY from the first guarded prologue, the other
        obvious answer, anchors it to whichever caller ran first and is wrong
        either way: a first call near the top stores a floor too high, and one
        near the bottom stores a floor below the real stack. So the floor is
        anchored at LOAD time, the moment the program's is anchored at process
        entry, and the loader runs this function before any export can be called
        (it is the first entry of `info["mod_init_addrs"]`, which `formal/elf.py`
        and `formal/macho_linker.py` write into the load-time array).

        The body is the stub's own sequence, `_emit_stack_floor_init`, wrapped in
        a frame that saves X29/X30: the `getrlimit` inside it is a `BL`, which
        clobbers the link register, and the loader's `ret` must return to the
        loader. Nothing branches to this function, so no path tree walks it and
        the proof layer's walked range never reaches it. It is emitted before the
        bodies, where the stub is, so it is the same code the stub would be
        for the same arguments.
        """
        self.asm.label(M.LIBRARY_FLOOR_INIT_LABEL)
        self.asm.emit(encode_stp_sp_pre(29, 30))
        self._emit_stack_floor_init()
        self.asm.emit(encode_ldp_sp_post(29, 30))
        self.asm.emit(encode_ret())

    def _emit_stack_floor_guard(self) -> None:
        """Refuse instead of dying when the frame just taken crosses the floor.

        Every function on this path subtracts a FIXED 128 KiB frame and nothing
        checked the result, so the reachable recursion depth was `8 MiB /
        128 KiB` and crossing it was a SIGSEGV with no output and no status —
        measured on this tree: `deep(61)` answers, `deep(62)` dies with exit
        139. This converts that into `exit(STACK_TRAP_STATUS)`, which is the
        one outcome this backend already has an idiom for and the one a caller
        can read.

        The FLOOR is a `__DATA` word filled ONCE, at load time, before any
        guarded code can run: by the STARTUP STUB for a program, and by the
        library's load-time initializer (`_emit_library_floor_init`, which is
        `_emit_stack_floor_init` as a function) for a dylib. So the guard only
        LOADS it and compares:

            ADRP+ADD X17, &floor ; LDR X16, [X17]      the floor word
            ADD X17, SP, #0 ; CMP X17, X16
            B.HS ok                                    SP >= floor: carry set
            <message> ; movz x0, 2 ; movz x16, 1 ; svc #0x80   SP < floor

        There is **no call in this sequence**, and that is deliberate as well as
        necessary: the `getrlimit` that fills `&limit` lives in the load-time
        initializer (the startup stub, or `_emit_library_floor_init`), where no
        path tree walks it.

        A guarded prologue in a library is the same sequence. The one thing a
        library does differently is WHEN the floor is filled, and that is why it
        has an initializer and not a lazy store in the prologue: see
        `_emit_library_floor_init`.

        The move is the arm64 twin of x86-64's `_emit_stack_floor_init` and it is
        the WALKER, not taste, that decided it: a `BL getrlimit` in every
        prologue is a call `arm64_step` cannot follow, so it ended every
        function's path tree at the call and the whole corpus lost its value
        theorem. The stub is above every body and is walked by nothing, so the
        call is gone from the walked range and the guard is four already-proven
        instructions.

**Every one of the forms either shape uses is one `lib/ProofLib.lean` already
        reads.** That is not luck and it is the reason the sequence is shaped
        this way rather than as the shorter `CMP SP, X16`: the model reads an
        `Rn` of 31 as `s.sp` in exactly the forms A64 gives that encoding to —
        the add/subtract IMMEDIATE forms and every memory form — and as the ZERO
        register everywhere else, `SUB`/`SUBS`/`CMP` (register) included
        (measured: a `SUBS X0, X31, X1` computes `-1`, not `sp - 1`;
        `lib/ProofLib.lean`'s `arm64_step_cmp_reg_n31_reads_zero` is the pin and
        `test_formal_call_proof_gen.py::TestRegister31` is the measurement). So
        the `ADD Xd, SP, #0` below is deliberately the form that DOES read SP in
        `Rn`, and the `CMP` that follows it reads an ordinary register instead —
        one instruction each way round, and no `Rn` of 31 for either reading to
        be ambiguous about.

        X16 and X17: the intra-procedure scratch pair `_emit_global_init` and
        the spill addressing already use. Neither holds anything across a
        prologue — AAPCS delivers arguments 0..7 in X0..X7 and every incoming
        argument has been moved to its home above this point.
        """
        if self._globals_base is None:
            # No `__DATA`, so no word to compare against. See
            # `_emit_stack_floor_init`, whose early return is the same case.
            return
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        ok_label = f"{fn}_sf{sid}_ok"
        floor = M.stack_floor_address(self._globals_base)
        # X16 = the floor word the startup stub wrote. The same ADRP/ADD pair
        # and the same LDR the lazy global initializer uses, for the same
        # reason: it is the addressing this backend already proves against a
        # real dyld rather than a new one.
        self._adrp_add_abs(17, floor)
        self.asm.emit(encode_ldr_xt_xn_imm(16, 17, 0))
        # SP into X17, then `SP - floor`. The stack grows DOWN, so having spent
        # the budget is `SP < floor`, which is the subtraction BORROWING and so
        # carry CLEAR. `B.HS` is the complement of that — "carry set", i.e.
        # `SP >= floor` — and it branches OVER the trap, so the trap is the
        # fall-through and the body's first instruction is the branch target.
        self.asm.emit(encode_add_xd_xn_imm(17, 31, 0))
        self.asm.emit(encode_cmp_xn_xm(17, 16))
        self.asm.emit(encode_b_cond("hs", 12))
        self.asm.emit_label_rel(ok_label, here_offset=-4)
        # The MESSAGE, before the exit — `model.stack_trap_message`, so a reader
        # who hit this gets the bound it names rather than a bare status.
        # **A raw `svc`, not `_emit_exit` and not `_emit_overflow_diagnostic`'s
        # `call write`:** this trap is decoded from its own address by
        # `lib/ProofLib.lean`, so it must contain no CALL, and it can fire
        # before the program has produced any output, so there is nothing for a
        # flush to push. Darwin arm64's `write` is syscall 4 in X16, the same
        # `svc #0x80` the exit below uses for syscall 1, so the message costs no
        # CALL and moves nothing the proof layer decodes. A `bl write` here would
        # put an unfollowable call in front of every guard's trap and change what
        # every arm64 theorem says about where the run stops.
        #
        # The two registers are set with `movz_xd` rather than `movz_wd`, which
        # is what the rest of this file uses for x0 and x16 and what
        # `_emit_raw_write` above already does: the two spellings write the same
        # value here, and one spelling per register is one thing to read.
        self._emit_stack_trap_message()
        self.asm.emit(encode_movz_xd_imm(0, M.STACK_TRAP_STATUS))
        self.asm.emit(encode_movz_xd_imm(16, 1))
        self.asm.emit(encode_svc(0x80))
        self.asm.label(ok_label)


    def _emit_stack_trap_message(self) -> None:
        """`write(2, model.stack_trap_message(), len)` as a raw Darwin syscall.

        The message half of the stack-floor trap, and the reason it is its own
        method rather than a call to `_emit_overflow_diagnostic` is in
        `_emit_stack_floor_guard`'s comment: this trap is decoded from its own
        address by the proof layer, so it must contain no CALL. Darwin arm64's
        `write` is syscall 4, so the whole thing is five instructions and one
        `svc #0x80` — the same syscall the exit beside it uses, with X16 = 1.

        **X0-X2 and X16 only.** The trap is reached with nothing live in them: the
        guard's compare is the last thing before it and the frame has not been
        reserved, so there is no spilled value to preserve and no callee-saved
        register to be polite about. That is also why this is only sound at the
        guard's current position — after the prologue has set up its frame there
        WOULD be live values here, which is the same placement argument
        `_emit_stack_floor_guard`'s own docstring carries.

        The text is interned like any other string, so it is a `__TEXT` address
        and the ADRP/ADD pair is the addressing this backend already proves.
        """
        text = M.stack_trap_message()
        label = self._intern_string(text)
        _emit_sub_imm(self.asm, 31, 31, 16)
        self.asm.emit_adrp_add(1, label)
        self.asm.emit(encode_movz_xd_imm(0, 2))              # fd = stderr
        # The BYTE length, `M.diagnostic_length`, not `len(text)`: the interned
        # blob is `text.encode()`, and the message is not ASCII (an em dash is
        # three bytes). `len(text)` made the write stop two bytes short — measured
        # as 837 written of 839 on the first arm64 trap run.
        self.asm.emit(encode_movz_xd_imm(2, M.diagnostic_length(text)))  # length
        self.asm.emit(encode_movz_xd_imm(16, DARWIN_SYS_WRITE))
        self.asm.emit(encode_svc(0x80))
        _emit_add_imm(self.asm, 31, 31, 16)

    def _emit_global_init(self, skip_label: str = None) -> None:
        """Fill every address-valued module-global slot, and set the flag.

        WHY CODE AND NOT A RELOCATION. The obvious mechanism is a relocation —
        dyld's classic `REBASE` opcode stream for Mach-O, `R_X86_64_RELATIVE` for
        ELF — and it is what the file-format documentation describes. It does not
        work on the target this backend actually runs on: measured on macOS 26,
        a well-formed `LC_DYLD_INFO_ONLY` rebase stream naming `__DATA` is parsed
        (a malformed one aborts at launch with "missing
        REBASE_OPCODE_SET_SEGMENT_AND_OFFSET_ULEB") and then SILENTLY NOT
        APPLIED — the slot still held the link-time address, and the first read
        through it was a segfault. A silent no-op relocation is the worst
        possible failure for this, because the image is well-formed by every
        check available.

        So the addresses are computed by the same instructions that already work
        here: ADRP/ADD is how a string literal's address reaches a register, and
        it is PC-relative, so it is correct under whatever slide dyld chose.

        `skip_label`, when given, is where control goes once the flag says the
        globals are already filled — the caller's lazy-init check branches there
        and the body of every function that touches a global ends up with one
        branch that is never taken after the first call.

        X16 and X17: the address being stored and the address of the slot. Both
        are the intra-procedure scratch registers, and neither holds anything
        across these instructions."""
        table = M.module_slots()
        base = self._globals_base
        if not table or base is None:
            if skip_label:
                self.asm.emit_label_rel(skip_label, here_offset=-4)
            return
        image = M.build_data_image(table, base)
        if skip_label:
            # CBNZ over the whole body — the flag is CLEAR (zero) until the
            # last store below, so the first call falls through and runs it and
            # every later call branches past it.
            self._adrp_add_abs(17, base + image.init_flag_offset)
            self.asm.emit(encode_ldr_xt_xn_imm(16, 17, 0))
            # Recorded AFTER the instruction is emitted, biased back over it —
            # the idiom every branch on this path uses, because the assembler
            # computes the position from the current length.
            self.asm.emit(encode_cbnz_xn(0, 16))
            self.asm.emit_label_rel(skip_label, here_offset=-4)
        for at, target in image.fixups:
            self._adrp_add_abs(16, base + target)
            self._adrp_add_abs(17, base + at)
            self.asm.emit(encode_str_xt_xn_imm(16, 17, 0))
        # A word holding a STRING, which is the same store with the other end
        # computed from a LABEL rather than from the data segment: the interned
        # literal is the one `char *` to these bytes on this path, so the word
        # has to be the address the rest of the program already uses for this
        # text. `emit_adrp_add` rather than `_adrp_add_abs` because that is the
        # addressing a string literal in an expression already uses, and the
        # equality of the two addresses is the whole point — see
        # `GlobalDataImage.string_cells`.
        for at, text in image.string_cells:
            self.asm.emit_adrp_add(16, self._intern_string(text))
            self._adrp_add_abs(17, base + at)
            self.asm.emit(encode_str_xt_xn_imm(16, 17, 0))
        if skip_label:
            # Set the flag LAST, after every store, so a slot is never observed
            # filled while another still holds its link-time address.
            self._adrp_add_abs(16, base + image.init_flag_offset)
            self._adrp_add_abs(17, base + image.init_flag_offset)
            self.asm.emit(encode_movz_xd_imm(16, 1))
            self.asm.emit(encode_str_xt_xn_imm(16, 17, 0))
            # `label`, not `emit_label_rel`: this DEFINES where the check above
            # branches to. Recording a relocation here would be a second branch
            # to a label nothing ever defines, which the assembler reports as
            # "Undefined label" at resolve time.
            self.asm.label(skip_label)

    def _global_slot_address(self, slot) -> None:
        """X17 = the address of a module-global's `__DATA` slot.

        ADRP brings the page and ADD the offset, the same pair the string
        literals use (`emit_adrp_add`), so the addressing is the one this
        backend already proves against a real dyld rather than a new one. X17
        because it is this function's existing scratch for spill addressing and
        is dead across the load that follows.

        The address is `globals_base() + 8 * slot.index`, and all three parts
        come from shared functions — `formal.build.globals_base` for the
        container's mapping base and `model.GLOBAL_SLOT_BYTES` for the stride,
        which is the same pair the image builder used to LAY the bytes out. Two
        independent computations of an address would be two answers to one
        question, and the linker writing one while the code reads the other is
        not a crash anyone can attribute."""
        addr = self._globals_base + M.GLOBAL_SLOT_BYTES * slot.index
        self._adrp_add_abs(17, addr)

    def _adrp_add_abs(self, reg: int, addr: int) -> None:
        """ADRP Xreg, page ; ADD Xreg, Xreg, #off, for an ABSOLUTE address.

        `emit_adrp_add` takes a LABEL and resolves it against the assembler's
        label table; a slot's address is not a label in the code, it is a
        constant in another segment, so it is encoded here directly. The page
        delta is measured from the instruction's own position, which the
        assembler knows — hence going through `emit_adrp_add` with a synthetic
        label would be one indirection for a number already known."""
        pos = self.asm._org + len(self.asm.sections["text"])
        page_delta = ((addr & ~0xFFF) - (pos & ~0xFFF)) // 4096
        immlo = page_delta & 3
        immhi = (page_delta >> 2) & 0x7FFFF
        self.asm.emit(struct.pack("<I", 0x90000000 | (immlo << 29)
                                  | (immhi << 5) | reg))
        self.asm.emit(struct.pack("<I", 0x91000000 | ((addr & 0xFFF) << 10)
                                  | (reg << 5) | reg))

    def _emit_global_load(self, slot, dst: int) -> None:
        """Xdst = a module-global's value — one load from its `__DATA` slot."""
        self._global_slot_address(slot)
        self.asm.emit(encode_ldr_xt_xn_imm(dst, 17, 0))

    def _emit_global_store(self, slot, src: int) -> None:
        """A module-global's value = Xsrc — one store to its `__DATA` slot.

        The address goes into X17 and the value has to be somewhere else, so a
        store whose value is already in X17 parks it in X16 first. X16 is the
        IP0/intra-procedure-call scratch on AAPCS and holds nothing across these
        two instructions on this path, which is the same reason `_emit_frame_store`
        uses it."""
        if src == 17:
            self.asm.emit(encode_mov_zr_xn(16, src))
            src = 16
        self._global_slot_address(slot)
        self.asm.emit(encode_str_xt_xn_imm(src, 17, 0))

    def _emit_frame_load(self, name: str, slot: int, dst: int) -> None:
        """`LDR Xdst, [Xholder, #8*slot]` — a receiver field read.

        The holder's ADDRESS is loaded first, into X17.  X17 rather than a
        fresh register because it is already this function's scratch for spill
        addressing and is dead across the single instruction that follows, and
        because a holder is an ordinary local — a register home or a spill slot
        — so `_load_var` on it is exactly the ordinary path."""
        holder = name.rsplit(".", 1)[0]
        self._load_var(holder, 17)
        self.asm.emit(encode_ldr_xt_xn_imm(dst, 17, 8 * slot))

    def _emit_frame_store(self, name: str, slot: int, src: int) -> None:
        """`STR Xsrc, [Xholder, #8*slot]` — a receiver field write.

        The write half of the pair above, and the reason a method's effect is
        visible to its caller: the caller's local holds the SAME address, so
        the store lands in the frame the caller will read back."""
        holder = name.rsplit(".", 1)[0]
        if src == 17:
            # The value is in the scratch the address wants. Park it in a
            # caller-saved register that holds nothing across these two
            # instructions (X16 is the IP/caller-saved intra-procedure slot on
            # AAPCS and is dead everywhere on this path).
            self.asm.emit(encode_mov_zr_xn(16, src))
            src = 16
        self._load_var(holder, 17)
        self.asm.emit(encode_str_xt_xn_imm(src, 17, 8 * slot))

    def _module_global(self, name: str):
        """The `__DATA` slot that holds `name` in the function being EMITTED.

        The decision and the words are `model.module_slot_for`'s, shared with
        the x86-64 emitter: two spellings of CPython's scoping rule in two
        backends is two places for one language implementation to disagree about
        where a word lives."""
        return M.module_slot_for(name, self._fn_local_names)


    def _lb_note_store(self, name: str) -> None:
        """The loop-bound flag of `name` goes 0 → 1 the moment `name` is
        STORED, and only from here, so that a read can never take its `CBZ`
        error edge on a path that stored it: the flag and the store are two
        halves of one binding, and the store is the half that always runs.

        Every store of a local is one of the two home branches of
        `_store_var` (a name bound in this body is a local by
        `model.module_slot_for`'s rule, so the frame-slot and global branches
        never see a flagged name), which is why the hook lives there rather
        than at the assignment sites: a loop's `init:` store, a comprehension's
        per-element store and a plain assignment all funnel through it, and a
        store spelling added later is flagged without a second hook.

        The build-time half — `self._mub` — is narrowed the same way, because
        the state at the NEXT read is what decides whether that read asks. The
        flag is written 1 with the value's own width in mind: a register home
        is one `MOVZ W{r}, #1` in place, a spill home parks 1 in X16 and stores
        it, the spill path's X17 address scratch included (the >256-byte case
        uses it, the same risk profile every constant spill store here has).
        `lb` is never a key of `_lb_flags`, so the recursive store does not
        re-enter the hook."""
        lb = self._lb_flags.get(name)
        if lb is None:
            return
        self._mub.discard(name)
        if lb in self._var_regs:
            self.asm.emit(encode_movz_wd_imm(self._var_regs[lb], 1))
        else:
            self.asm.emit(encode_movz_wd_imm(16, 1))
            self._store_var(lb, 16)

    def _store_var(self, name: str, src: int) -> None:
        """local `name` = src. Register homes MOV; spill slots STR via X17.

        A frame slot is a store into the receiver's frame — see
        `_emit_frame_store` and `_load_var` above for why the branch is here
        rather than at the call sites. A module global is a store into the
        image's `__DATA`, for the same reason and with the same single-home
        argument: the name was kept out of this function's registers, so this
        is the only place the store can land."""
        slot = self._frame_slots.get(name)
        if slot is not None:
            self._emit_frame_store(name, slot, src)
            return
        gslot = self._module_global(name)
        if gslot is not None:
            self._emit_global_store(gslot, src)
            return
        # A NESTED frame slot, and the same two-step as `_load_var`: the OUTER
        # load gives the nested frame's base and the store lands in the nested
        # frame's own slot.  Checked before the register and spill homes for the
        # reason given in `_load_var` — a name in no table here is written to
        # X19, and X19 is argument 0.
        nested = self._frame_nested_slots.get(name)
        if nested is not None:
            # The `_load_var` twin: the OUTER load is itself a lookup in the same
            # table, so a chain of any length the constructor placed to the
            # bound is storable as well as readable without a second mechanism.
            outer = name.rsplit(".", 1)[0]
            parked = src
            if src == 17:
                self.asm.emit(encode_mov_zr_xn(16, src))
                parked = 16
            self._load_var(outer, 17)
            self.asm.emit(encode_str_xt_xn_imm(parked, 17, 8 * nested))
            return
        if name in self._var_regs:
            r = self._var_regs[name]
            if src != r:
                self.asm.emit(encode_mov_zr_xn(r, src))
            self._lb_note_store(name)
            return
        if name in self._var_spills:
            off = self._spill_off(name)
            # One instruction instead of three. The unscaled form takes a
            # signed displacement directly, which is exactly what a spill slot
            # is: a fixed negative offset from the frame pointer. (The sign
            # matters: see the note in `_load_var`.)
            if off <= 256:
                self.asm.emit(encode_stur_xt_xn_imm(src, 29, -off))
                self._lb_note_store(name)
                return
            self.asm.emit(encode_mov_zr_xn(17, 29))
            _emit_sub_imm(self.asm, 17, 17, off)
            self.asm.emit(encode_str_xt_xn_imm(src, 17, 0))
            self._lb_note_store(name)
            return
        # A store with no home was a store into X19, which the NEXT function
        # reads as its FIRST PARAMETER — wave 5's rule in its most literal
        # form: a missing branch here is not a wrong value, it is a wrong
        # store. Refused, by name, with the same reason the read half gives.
        raise CodegenError(self._no_home(name))

    def _load_home_from_reg(self, name: str, src: int, ptype=None):
        """X<src> → this local's home, and the register it ended up in.

        ONE routine for "an incoming argument register becomes a local",
        because there are two callers with the same requirement and the
        second one (the returned-frame hidden word) is not a parameter: it is
        an address, so it must not be narrowed to a declared width, and it
        still has to be out of the caller-saved X0..X7 before the body runs.

        The SPILL half of it was wrong before this existed and is what the
        returned-frame convention made reachable: it moved `X<src>` into X17
        and then stored X17 *through* X17, so the slot received the ADDRESS of
        itself instead of the value. It was unreachable while a function had
        at most eight parameters and ten callee-saved registers; a
        frame-returning function's hidden word is an eleventh local, so a
        program with ten locals reached it. A parameter is written to its slot
        first and then EXTENDED through a register, because the slot is what
        the body reads later and a stale high word poisons every comparison —
        which the old `continue` skipped, since that path could not be taken."""
        if name in self._var_regs:
            home = self._var_regs[name]
            if home != src:
                self.asm.emit(encode_mov_zr_xn(home, src))
            if ptype is not None:
                self._emit_extend(home, home, resolve(
                    parse_type_name(ptype) or DEFAULT_INT_TYPE))
            return home
        if name in self._var_spills:
            # Park the value in a register the address scratch is not, so the
            # extend has something to work on and the store has the right
            # operand whichever way round it goes.
            if src == 17:
                self.asm.emit(encode_mov_zr_xn(16, src))
                src = 16
            if ptype is not None:
                self._emit_extend(16, src, resolve(
                    parse_type_name(ptype) or DEFAULT_INT_TYPE))
                src = 16
            self._store_var(name, src)
            return None
        return None

    def _load_home_from_stack(self, name: str, index: int, ptype=None):
        """`[SP_in + 8·(index - 8)]` → this local's home, the stack half of AAPCS.

        The counterpart of `_load_home_from_reg` for the arguments that have no
        register, and it delegates to that function for the write so the two
        ends of the convention share one home-assignment rule: `X16` here is
        exactly `X<src>` there.

        The offset is `[X29 + 16 + 8·(index - 8)]`, positive and small (a
        function with 24 arguments and five saved pairs puts the last one at
        X29+112), so it is a plain unsigned scaled `LDR` and no scratch
        register is spent computing an address — which matters because X17 IS
        the address scratch `_store_var` uses on the spill path, and borrowing
        it here would overwrite the value before the store.

        A comptime parameter is already a full word with no declared width to
        normalize to, which is why `ptype=None` skips the extend — the same
        rule `_load_home_from_reg` applies, and for the same reason: narrowing a
        pointer to a declared width would truncate half of it.
        """
        self.asm.emit(encode_ldr_xt_xn_imm(16, 29,
                                           16 + 8 * (index - _ABI_ARG_REGS)))
        self._load_home_from_reg(name, 16, ptype)

    def _emit_receiver_writeback(self) -> None:
        """`*cell = self` — the one-field mutator's whole caller-visible effect.

        The callee half of `model.receiver_writeback_name`, and it replaces the
        `return self` this file used to append to every exit: the receiver's new
        value went back in the RETURN REGISTER, which is (a) why a mutator that
        also returned a value had nowhere to put one — `BinaryHeap.pop` — and
        (b) why the store only existed for a call in STATEMENT position, so
        `sink(c.bump(5))` and a call into another module both dropped it.

        Three registers, and the order is the whole of it. X15 first because
        `_load_var`'s spill path addresses through X17, so the receiver must be
        in hand before the cell's address is materialized; X16 next for the same
        reason; then one `STR`. Neither clobbers X0, so a `return <value>` has
        already put its answer there and this does not disturb it — which is the
        property that makes "mutate AND return" one lowering rather than two.
        """
        self._load_var(self._recv_ref_receiver, 15)
        self._load_var(_RECV_CELL_LOCAL, 16)
        self.asm.emit(encode_str_xt_xn_imm(15, 16, 0))

    def _no_home(self, name: str) -> str:
        """The refusal for a name with no register, spill slot or frame slot.

        A FIELD CHAIN is a different question from a bare name and gets
        different words: `b.z = 1` with `b` a parameter has no field layout to
        store into, and this function used to answer it with `mov x19, src` —
        a store into the register the NEXT function reads as its first
        parameter. Wave 5's rule in its most literal form."""
        holder = name.split(".", 1)[0] in self._frame_holders
        if "." in name:
            return M.field_access_refusal(name, self.func_name or "<module>",
                                          name.split(".", 1)[0], holder)
        # A FUNCTION of ANOTHER image, read as a value, has no address here.
        # This unit has the DECLARATION (it is how the callee's parameters are
        # bound for an ordinary call into a linked library) and no CODE — the
        # body is in the library, and materializing an address for it needs a
        # GOT slot and a stub section this assembler does not have.  It used to
        # be asked about `name in self._functions`, which `_load_var` now
        # answers before it comes here: a function of THIS image is an
        # `ADRP`+`ADD` away and is lowered, so the arm is the cross-image case
        # and `model.function_value_refusal` is still the sentence for it.
        if name in self._extern_decls:
            return M.function_value_refusal(name,
                                            self.func_name or "<module>")
        return M.unresolved_name_refusal(
            name, self.func_name or "<module>",
            "the register allocator collected no home for it, so the emitter "
            "and the allocation walk disagree about this function's locals")

    def _var_reg_or_scratch(self, name: str, scratch: int) -> int:
        """Register holding `name`, or load into `scratch` and return it."""
        if name in self._var_regs:
            return self._var_regs[name]
        self._load_var(name, scratch)
        return scratch

    # ── Statements ─────────────────────────────────────────────────

    def _emit_stmt(self, stmt) -> None:
        if isinstance(stmt, F.ReturnStmt):
            if stmt.value is None:
                if self._recv_ref_receiver is not None:
                    self._emit_receiver_writeback()
                self.asm.emit(encode_movz_wd_imm(0, 0))
            else:
                callee = self._vkinds.no_value_callee_of(stmt.value)
                if callee is not None:
                    raise CodegenError(M.returnless_value_refusal(callee))
                # A double returned under an INTEGER annotation. Asked before the
                # value is emitted, because the answer is about the FUNCTION's
                # declaration rather than about the return instruction, and
                # `func_kind` reads that declaration first — so a caller asking
                # what this produces is right to believe it is an integer and
                # wrong about what it is holding. `model.return_annotation_kind_
                # refusal`, shared with x86-64, so the two cannot differ.
                self._refuse_return_annotation_kind_mismatch(stmt.value)
                if self._returns_frame is not None:
                    self._emit_frame_return(stmt.value)
                elif self._returns_heap:
                    # Heap-allocated container return: allocate container on heap
                    # and return the pointer. Set context flag for nested expressions.
                    self._in_heap_return = True
                    self._emit_expr(stmt.value)
                    self._in_heap_return = False
                else:
                    self._emit_expr(stmt.value)
                if self._recv_ref_receiver is not None:
                    self._emit_receiver_writeback()
            if not self._flush_pending_finally():
                self._emit_epilogue()
            return

        if isinstance(stmt, F.IfStmt):
            self._emit_if(stmt)
            return

        if isinstance(stmt, F.ExprStmt):
            # A dialect EFFECT whose value is discarded lowers here rather than
            # being refused: there is no result to represent and nothing reads
            # one, so the only thing left to emit is the effect itself — and
            # this path's one divergence is what `raise` already emits. Asked
            # through `model.mlir_effect_diverge_call`, the single reader of
            # that table, because a per-emitter copy is how the two
            # architectures come to disagree about what an operation denotes.
            if M.mlir_effect_diverge_call(stmt.value) is not None:
                self._emit_diverge()
                return
            self._emit_expr(stmt.value)
            return

        if isinstance(stmt, F.PassStmt):
            return

        if isinstance(stmt, (F.GlobalStmt, F.NonlocalStmt)):
            # `global NAME` is a binding declaration only — it emits no
            # runtime operation. formal's locals are callee-saved registers
            # (or stack slots); there is no separate module-global storage
            # to redirect subsequent stores into, so the declaration is a
            # no-op and the following AssignStmt still targets the local.
            #
            # `nonlocal NAME` is the same kind of declaration for the capture
            # ABI: a READ resolves to the by-value parameter `_flatten_closures`
            # prepends, so the statement emits nothing, and a WRITE never
            # reaches here — `model.nonlocal_write_refusal` refuses it in the
            # shared pipeline, because a write would change only the lifted
            # copy. So the only `nonlocal` that gets this far is the read-only
            # spelling, and it lowers to nothing exactly as `global` does.
            return

        if isinstance(stmt, (F.ImportStmt, F.FromImportStmt)):
            # Single-file formal build: no dynamic loader, no sibling-module
            # link. Matches build.py's top-level filter — imports are
            # accepted and ignored; later uses of the bound names lower as
            # ordinary idents (uninitialized / extern as applicable).
            return

        if isinstance(stmt, F.StructDef):
            # Type-only: fields live as SRA slots when used; methods were
            # lifted by closure discovery. Nothing to emit here.
            return


        if isinstance(stmt, F.AssertStmt):
            # `assert cond [, msg]` — evaluate `cond`; on falsy, run `msg` and
            # leave with status 1.
            #
            # **Both halves of the failing path are observable, and both used to
            # be dropped.** `msg` is not formatted into a diagnostic on this
            # path (there is no printf for it), but CPython EVALUATES it before
            # it raises, so `assert n > 0, why()` calls `why()` — and a message
            # that logs, that frees, that closes, or that prints is a program
            # whose output and whose effects are missing. Measured on both
            # backends: `assert n > 0, why()` printed nothing where CPython
            # printed `why`. `debug_assert` already emitted its messages "for
            # their effects, and only on the path that exits"; a plain `assert`
            # is the same construct and was not.
            #
            # And the exit goes through `_emit_diverge` rather than
            # `_emit_exit` directly, which is what makes an enclosing `finally`
            # run on the way out — the same flush a `raise` gets, and the reason
            # it lives with the exit rather than at each call site. Measured on
            # both backends: `try: assert n > 0 finally: print('fin')` printed
            # `body` where CPython prints `body` then `fin`.
            #
            # ORDER matters and is CPython's: the message runs first, then the
            # `finally`, because the assert raises and the `finally` runs during
            # the unwinding that follows it.
            self._emit_truthy_word(stmt.value)
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self._assert_counter += 1
            aid = self._assert_counter
            fail_label = f"{self.func_name}_assert{aid}_fail"
            ok_label = f"{self.func_name}_assert{aid}_ok"
            self.asm.emit(encode_cbz_xn(0, 0))
            self.asm.emit_label_rel(fail_label, here_offset=-4)
            self._emit_b_to(ok_label)
            self.asm.label(fail_label)
            msg = getattr(stmt, "msg", None)
            if msg is not None:
                self._emit_expr(msg)
            self._emit_diverge()
            self.asm.label(ok_label)
            return

        if isinstance(stmt, F.RaiseStmt):
            # No EH runtime: run whatever the raised expression does for its
            # side effects, then leave. `except` handlers stay unreachable —
            # there is no unwinder to route to; the nonzero status is the
            # signal.
            self._emit_raise(stmt)
            return

        if isinstance(stmt, F.WhileStmt):
            self._blob_loop_push(None, stmt.body)
            try:
                self._emit_loop(cond=stmt.condition, body=stmt.body,
                                else_body=stmt.else_body or [], for_info=None)
            finally:
                self._blob_loop_pop()
            return

        if isinstance(stmt, F.ForStmt):
            # async for lowers as a plain for (no event loop on this path).
            rargs = _range_args(stmt.iterable)
            if rargs is None:
                self._blob_loop_push(self._blob_iter_trip_bound(stmt.iterable),
                                     stmt.body)
                try:
                    self._emit_for_list(stmt, stmt.else_body or [])
                finally:
                    self._blob_loop_pop()
                return
            if (not isinstance(stmt.target, str)
                    or not stmt.target.isidentifier()):
                raise CodegenError(
                    f"for-loop target must be a plain name (got {stmt.target!r})")
            self._blob_loop_push(self._blob_range_trip_bound(rargs), stmt.body)
            try:
                self._emit_loop(cond=None, body=stmt.body,
                                else_body=stmt.else_body or [],
                                for_info=(stmt.target, rargs))
            finally:
                self._blob_loop_pop()
            return

        if isinstance(stmt, F.BreakStmt):
            if not self._loops:
                raise CodegenError("break outside of a loop")
            self._flush_pending_finally(self._loops[-1]["fin_depth"])
            self._emit_b_to(self._loops[-1]["break"])
            return

        if isinstance(stmt, F.ContinueStmt):
            if not self._loops:
                raise CodegenError("continue outside of a loop")
            self._flush_pending_finally(self._loops[-1]["fin_depth"])
            self._emit_b_to(self._loops[-1]["step"])
            return

        if isinstance(stmt, F.AugAssignStmt):
            if isinstance(stmt.target, F.SubscriptExpr):
                self._emit_subscript_aug(stmt)
                return
            if isinstance(stmt.target, F.MemberExpr):
                slot = _member_slot_key(stmt.target)
                if slot is None and self._try_member_frame_aug(stmt):
                    return
                if slot is None:
                    # A base that is an EXPRESSION has no name to key on, and
                    # that is a question about the BINDING of the base rather
                    # than about the shape of the target — so it is the shared
                    # `member_access_refusal`, the fourth of this backend's
                    # sites to raise it, and the same one x86-64's
                    # `_refuse_member_target` raises. This arm used to raise a
                    # literal of its own ("unsupported augmented assignment
                    # target on the formal arm64 path"), which is FALSE about
                    # this file for the same reason x86-64's pre-fix sentence
                    # was false about its own: a `MemberExpr` target IS lowered
                    # here whenever the member is a frame slot, and `a.n += 1`
                    # builds and answers on both machines. Two architectures
                    # refusing one construct with two sentences is the class of
                    # defect `FORMAL_the_two_backends_refuse_different_
                    # constructs_in_the_same_function.md` is about, and its fix
                    # landed for the store arm and for x86-64's — this arm was
                    # the one that kept it alive.
                    #
                    # The base is EMITTED first, which is what makes the message
                    # the SPECIFIC one rather than a generic field complaint:
                    # `q.value().x += 5` has a pointer base, and emitting it says
                    # so ("a load from the address the receiver holds, and the
                    # load's width is the pointee's") where `member_access_
                    # refusal` alone would blame an unclassifiable field. This is
                    # the ordering `model.member_access_refusal`'s docstring calls
                    # load-bearing, and the three other arm64 sites already do it.
                    self._emit_expr(M.member_base_node(stmt.target))
                    raise CodegenError(M.member_access_refusal(
                        stmt.target, self.func_name, self._frame_holders))
                name = slot
            elif isinstance(stmt.target, F.IdentExpr):
                name = stmt.target.name
                self._check_comptime_target(name, "augmented assignment")
            else:
                raise CodegenError(M.aug_assign_target_refusal(
                    type(stmt.target).__name__))
            # fire tokens carry `+=`/`|=`/`^=`/…; the encoder table wants
            # the bare operator — same set `_emit_binop`'s ALU map accepts.
            op = stmt.op[:-1] if stmt.op.endswith('=') and stmt.op != '==' \
                else stmt.op
            # The set operators are asked BEFORE the shared gate, for the same
            # reason `_emit_binop` asks them first: `s -= {2}` is `s = s - {2}`
            # and the gate refuses the operator for every blob. The binary form
            # is where the lowering lives, so this is the desugaring the
            # `aug_assign_operands_are_blobs` branch below already does for `+`
            # and `|`, moved early for the three the gate still refuses.
            if self._maybe_emit_set_binop(stmt.target, stmt.value, op):
                self._store_var(name, 0)
                return
            # The same refusal `_emit_binop` makes, asked HERE because an
            # augmented assignment is a separate emitter that never went
            # through it. That is not a hypothetical: `s += t` built, ran, and
            # printed `[]` on arm64 and segfaulted on x86-64 — the same
            # non-answer as `s = s + t`, which BOTH backends refused, from the
            # same line of source. `stmt.op` is the spelling to quote, so the
            # diagnostic names the `+=` the reader is looking at.
            reason = M.string_binary_refusal(
                op, self._expr_str_kind(stmt.target),
                self._expr_str_kind(stmt.value), spelled_op=stmt.op,
                left_is_set=self._expr_is_set_like(stmt.target),
                right_is_set=self._expr_is_set_like(stmt.value))
            if reason is not None:
                raise CodegenError(reason)
            if op in M.AUG_SHIFT_OPS:
                self._load_var(name, 0)
                self.asm.emit(encode_stp_sp_pre(0, 2))
                self._emit_expr_to(stmt.value, "X1")
                self.asm.emit(encode_ldp_sp_post(0, 2))
                # The LEFT operand is the name being shifted, so its own type
                # decides the fill and the shift AMOUNT's type is not
                # consulted — `model.shift_signedness`, the same rule
                # `_emit_div_shift_pow` uses for the binary form. A `y <<= n`
                # and a `y = y << n` are the same operator and must not
                # disagree about whether the result is signed.
                self._emit_shift_reg(op, signed=cmp_signed(
                    M.shift_signedness(self._ttype(F.IdentExpr(name)))))
                self._emit_trunc(common_type(
                    self._ttype(F.IdentExpr(name)), self._ttype(stmt.value)))
                self._store_var(name, 0)
                return
            ops = {"+": encode_add_xd_xn_xm,
                   "-": encode_sub_xd_xn_xm,
                   "*": encode_mul_xd_xn_xm,
                   "&": encode_and_xd_xn_xm,
                   "|": encode_orr_xd_xn_xm,
                   "^": encode_eor_xd_xn_xm}
            if op not in M.AUG_OPS:
                raise CodegenError(
                    f"unsupported augmented operator {stmt.op!r} "
                    f"(formal arm64 path supports "
                    f"{' '.join(M.AUG_OPS)})")
            # `a += [3]` IS `a = a + [3]`, and the binary form is already
            # lowered, so this desugars onto it rather than growing a second
            # copy of the concat. Asked AFTER the shifts and the divide-ops
            # above have returned, so what reaches it is the pure-ALU set, and
            # the operators with no container lowering have already been
            # refused by the shared gate. `model.aug_assign_operands_are_blobs`
            # is the one question and both backends ask it; the measurements
            # that make it necessary are in that function's docstring.
            if M.aug_assign_operands_are_blobs(
                    self._expr_str_kind(stmt.target),
                    self._expr_str_kind(stmt.value)):
                self._emit_binop(F.BinaryOp(op=op, left=stmt.target,
                                            right=stmt.value))
                self._store_var(name, 0)
                return
            if op in M.AUG_DIV_OPS or op == "**":
                # Same lowering as the binary form (UDIV/SDIV, or DIV+MSUB
                # for `%`, with the divide-by-zero exit; the `**` unroller for
                # a small literal exponent), so `c //= 2` and `c = c // 2` —
                # and `c **= 2` and `c = c ** 2` — agree.
                self._emit_div_shift_pow(
                    F.BinaryOp(op=op,
                               left=F.IdentExpr(name=name),
                               right=stmt.value),
                    op)
                self._store_var(name, 0)
                return
            self._load_var(name, 0)
            self.asm.emit(encode_stp_sp_pre(0, 2))
            self._emit_expr_to(stmt.value, "X1")
            self.asm.emit(encode_ldp_sp_post(0, 2))
            self.asm.emit(ops[op](0, 0, 1))
            self._emit_trunc(common_type(
                self._ttype(F.IdentExpr(name)), self._ttype(stmt.value)))
            self._store_var(name, 0)
            return

        if isinstance(stmt, F.AssignStmt):
            if isinstance(stmt.target, F.TupleExpr):
                self._emit_tuple_assign(stmt)
                return
            if isinstance(stmt.target, F.SubscriptExpr):
                self._emit_subscript_store(stmt.target, stmt.value)
                return
            if isinstance(stmt.target, F.SliceExpr):
                self._emit_slice_store(stmt.target, stmt.value)
                return
            # A STORE through a pointer's pointee, `p.value() = v`. Asked
            # here rather than left to the plain-name branch below, which
            # refuses a `CallExpr` target — and the receiver question is asked
            # FIRST because the read side asks it too: a `.value()` whose
            # receiver this path knows to hold a string is not a pointer at all
            # (527 of the corpus's 528 `.value()` sites are an enum, an iterator
            # or a SIMD), and a store through the text section is a SIGBUS
            # rather than a value.
            store_obj = M.pointer_store_receiver(stmt.target)
            if store_obj is not None:
                if M.string_operand_is_string(self._expr_str_kind(store_obj)):
                    raise CodegenError(M.read_only_text_store_refusal(
                        _dotted(stmt.target.func), store_obj))
                self._emit_pointer_store(stmt.target, stmt.value)
                return
            if isinstance(stmt.target, F.MemberExpr):
                name = _member_slot_key(stmt.target)
                if name is None:
                    # A store into a frame a POINTER names: the store half of
                    # the member-read arm's `p.value().field`, and refused below
                    # with a sentence about the BASE that the read arm would
                    # make false.  `model.pointer_frame_expression` is the same
                    # decision the read made, so the two cannot disagree about
                    # what the base holds.
                    st, _why = M.pointer_frame_expression(
                        self._cur_fn, M.member_base_node(stmt.target),
                        self._structs, self._structs)
                    if st is not None:
                        slot = M.struct_frame_slot(st, stmt.target.member)
                        if slot is None:
                            raise CodegenError(M.pointer_frame_store_refusal(
                                stmt.target, st))
                        self._emit_frame_store_through(
                            stmt.value, M.member_base_node(stmt.target), slot)
                        return
                    # REFUSED, not dropped. This used to evaluate both sides and
                    # return, which is a SILENTLY DISCARDED STORE: the program
                    # built, ran, and the write was simply not there
                    # (`g().x = 1` and `a[i].x = 1` both lost it). x86-64's
                    # arm here has refused since, with these words, so the same
                    # source built on one architecture and was refused on the
                    # other — the two-backends-disagree shape this pair may not
                    # have. Measured on this tree before the change:
                    # `--backend=arm64` built both stores and dropped them,
                    # `--backend=x86_64` refused both with
                    # `field_access_refusal`. Wave 5's rule at its most
                    # literal: a missing branch here is a dropped store, not a
                    # wrong value. The words are the shared model's, so both
                    # arches print the same line, and they spell the BASE
                    # (`a[0]`, not `…`) because that is the expression the
                    # reader wrote and the one the message is about.
                    #
                    # The base is EMITTED first, which is what a base that is
                    # itself unanswerable needs to say so rather than being
                    # reported as an unclassifiable field — `model.
                    # member_access_refusal`'s docstring is the argument, and
                    # this line is what it is for.
                    self._emit_expr(M.member_base_node(stmt.target))
                    raise CodegenError(M.member_access_refusal(
                        stmt.target, self.func_name, self._frame_holders))
            elif isinstance(stmt.target, F.IdentExpr):
                name = stmt.target.name
            else:
                raise CodegenError(
                    "assignment target must be a plain name "
                    f"(got {type(stmt.target).__name__})")
            # type_ann is metadata, not a storage decision: formal locals
            # always live in a callee-saved X-reg (or a stack-blob pointer
            # in X0). types.function_var_types already resolves ann-or-
            # infer for the type lattice; non-int ann (dict/list/set/…)
            # must not hard-fail emit — the VALUE still has to lower.
            self._check_comptime_target(name, "assignment")
            self._emit_expr(stmt.value)
            self._store_var(name, 0)
            self._note_binding(name, stmt.value)
            return

        if isinstance(stmt, F.MultiAssignStmt):
            # Chained `a = b = expr`: evaluate the RHS once (X0 holds it),
            # then MOV into each target — MOV does not clobber X0.
            self._emit_expr(stmt.value)
            for t in stmt.targets:
                if isinstance(t, F.MemberExpr):
                    name = _member_slot_key(t)
                    if name is None:
                        raise CodegenError(
                            "chained assignment target on the formal "
                            "arm64 path "
                            f"(got {type(t).__name__})")
                elif isinstance(t, F.IdentExpr):
                    name = t.name
                else:
                    raise CodegenError(
                        "chained assignment target must be a plain name "
                        f"(got {type(t).__name__})")
                self._store_var(name, 0)
            return

        if isinstance(stmt, F.VarDecl):
            # Declaration: register is allocated by _collect_var_names.
            # Emit an initializer when one was given; otherwise zero-initialize
            # to avoid reading uninitialized memory (which would return garbage
            # and differ between architectures).
            if stmt.value is not None:
                self._emit_expr(stmt.value)
                self._store_var(stmt.name, 0)
                self._note_binding(stmt.name, stmt.value)
            else:
                # Zero-initialize: mov x0, #0; store_var
                self._emit_mov_imm("X0", 0)
                self._store_var(stmt.name, 0)
                self._note_binding(stmt.name, None)
            return

        if isinstance(stmt, F.TryStmt):
            self._emit_try(stmt)
            return

        if isinstance(stmt, F.WithStmt):
            # An internal invariant, not a source construct.  `formal/build.py`
            # lowers every `with` to the context-manager protocol before any
            # codegen runs (`_rewrite_with_statements`), so a `WithStmt` here
            # means that pass did not see it — and the emitter used to have a
            # lowering of its own for it, which is how `with
            # tempfile.TemporaryDirectory() as d:` built, ran, printed the right
            # answers and left the directory on disk.  One implementation of the
            # protocol, in the pass that owns statement rewriting.
            raise CodegenError(
                f"{getattr(self._cur_fn, 'name', '<module>')}: a `with` "
                f"reached the emitter unrewritten, "
                f"which is a bug in formal/build.py's `_rewrite_with_statements` "
                f"and not a construct in this file: every `with` is lowered to "
                f"`__enter__`/`__exit__` before codegen")

        if isinstance(stmt, F.DelStmt):
            self._emit_del(stmt)
            return

        if isinstance(stmt, F.FunctionDef):
            raise CodegenError("nested function definitions are not "
                               "supported on the formal arm64 path")

        if isinstance(stmt, F.ComptimeVarStmt):
            # `comptime NAME = <const>`: fold and record, emit nothing.
            # Same rule as the gimple path's _gen_stmt_ComptimeVarStmt —
            # a comptime binding is compile-time state, so it produces no
            # instructions and no storage.
            self._bind_comptime(stmt)
            return

        if isinstance(stmt, F.ComptimeIfStmt):
            # Which branch is taken is a language decision, shared
            # (comptime_eval.resolve_if); 'runtime' here just means the
            # condition did not fold, and the arm64 half then emits the
            # ordinary runtime branch — the same degradation the gimple path
            # makes, so both agree on the observable behaviour.
            which = comptime_eval.resolve_if(stmt, self._comptime_vals,
                                             call_hook=self._comptime_hook)
            if which == "then":
                for s in stmt.then_body:
                    self._emit_stmt(s)
                return
            if which == "else":
                for s in (stmt.else_body or []):
                    self._emit_stmt(s)
                return
            if isinstance(which, tuple) and which[0] == "elif":
                for s in (stmt.elifs[which[1]][1]):
                    self._emit_stmt(s)
                return
            self._emit_stmt(F.IfStmt(condition=stmt.condition,
                                     then_body=stmt.then_body,
                                     elifs=getattr(stmt, "elifs", None),
                                     else_body=stmt.else_body,
                                     line=stmt.line, col=stmt.col))
            return

        if isinstance(stmt, F.ComptimeForStmt):
            # Folded when the iterable is a compile-time-known sequence (the
            # `comptime for i in range(0, 8)` idiom), else emitted as the
            # ordinary runtime loop.
            vals = self._comptime_iterable(stmt.iterable)
            if vals is None:
                self._emit_stmt(F.ForStmt(target=stmt.target,
                                          iterable=stmt.iterable,
                                          body=stmt.body,
                                          line=stmt.line, col=stmt.col))
                return
            for v in vals:
                self._emit_comptime_target(stmt.target, v)
                for s in stmt.body:
                    self._emit_stmt(s)
            return

        raise CodegenError(
            f"unsupported statement {type(stmt).__name__} on the formal "
            f"arm64 path")

    def _flush_pending_finally(self, depth: int = 0) -> bool:
        """Emit pending try-finally frames with index >= depth (innermost
        first), X0 saved across them.

        `depth` is 0 for return (run every enclosing finally) and the
        loop's entry `fin_depth` for break/continue (only frames opened
        inside that loop).

        Returns whether the flushed bodies ENDED the path (an unconditional
        `return` inside one of them), so the caller knows not to emit a second
        epilogue — the double frame teardown that SIGBUSes arm64 (pinned by
        `test_formal_exceptions.py::a_return_inside_a_finally_wins`).

        **The frames are KEPT, and that is the fix.** This used to
        `del self._pending_finally[depth:]` first, to stop a `return` inside a
        `finally` from re-entering the same body; but the truncation removed the
        frame for every LATER exit site in the same `try` too, so the second
        `return` reached here with an empty list and emitted no cleanup at all
        (pinned by
        `test_formal_match.py::second_exit_from_a_try_runs_the_finally`).
        Re-entrancy is an identity question — is THIS body already being
        emitted — and `_emitting_finally`/`_finished_finally` answer it without
        destroying anything.
        """
        # A flush started from a statement (not from inside a finally) unwinds
        # a fresh exit path; a nested one (a return/raise inside a finally) is
        # part of the same unwinding and must remember what already ran.
        if not self._emitting_finally:
            self._finished_finally = set()
        fins = [f for f in self._pending_finally[depth:]
                if id(f) not in self._emitting_finally
                and id(f) not in self._finished_finally]
        if not fins:
            return False
        # An unconditional `return` inside a body transfers control out of the
        # image, so every frame OUTER to it is dead code and this path needs no
        # epilogue from the caller. `run` is therefore the frames that actually
        # execute, innermost first, and `terminated` says one of them ends the
        # path.
        run = []
        terminated = False
        for fin in reversed(fins):
            run.append(fin)
            if _always_returns(fin):
                terminated = True
                break
        # **X0 is saved only when the path FALLS THROUGH.** A body that returns
        # supplies its own value, and the `stp`/`ldp` pair would leave SP 16
        # bytes low when that body's `_emit_epilogue` does its own
        # `add sp, #_SCRATCH` — the second half of the arm64 double-epilogue
        # SIGBUS (`test_formal_exceptions.py::a_return_inside_a_finally_wins`).
        saved = not terminated
        if saved:
            self.asm.emit(encode_stp_sp_pre(0, 31))
        for fin in run:
            self._emitting_finally.add(id(fin))
            try:
                for s in fin:
                    self._emit_stmt(s)
            finally:
                self._emitting_finally.discard(id(fin))
            self._finished_finally.add(id(fin))
        if saved:
            self.asm.emit(encode_ldp_sp_post(0, 31))
        return terminated

    def _emit_elf_exit_tail(self) -> None:
        """End an ELF process with the entry function's result, in X0.

        Reached only from the startup stub, immediately after the `bl` to
        the entry function returns, so X0 holds its result and the saved
        X29/X30 pair the stub pushed on entry is still on top of the stack
        (SP points at it, 16-byte aligned).

        The sequence mirrors `_emit_exit`'s computed form, with the Linux
        trap spelling instead of the Darwin one:

        * `stp x0, xzr, [sp, #-16]!` — park the status on the stack across
          the flush. A stack slot rather than a callee-saved register,
          because `_emit_exit(status=None)` reaches for exactly this pair
          for exactly this reason: the call below clobbers every
          caller-saved register, X0 included, and 16 bytes keeps SP
          16-byte aligned for that call.
        * `fflush(NULL)` — a raw `svc` exit does not touch stdio, and
          stdout is block-buffered whenever it is not a terminal, so
          without this a program that printed and returned would leave
          its output in the buffer (the measured arm64/x86-64 divergence
          `_emit_exit`'s docstring records). Emitted as `mov x0, #0` +
          an extern `bl`, with the call recorded in `_compiler_trap_addrs`
          by the same scan `_emit_trap_flush` makes, so the proof
          generator subtracts a call the program never made. Hand-emitted
          rather than via `_emit_trap_flush` because this is the stub, not
          a function body: there is no current function for `_emit_call`
          to attribute the call to.
        * `ldp x0, xzr, [sp], #16 ; and x0, x0, #EXIT_STATUS_BITS` — the
          status back, masked to the byte `exit(3)` would deliver, as
          `_emit_exit`'s computed form masks it.
        * `ldp x29, x30, [sp], #16` — the stub's own frame restore, the
          instruction the Mach-O tail pairs with its `ret`.
        * `movz x8, #LINUX_SYS_EXIT_GROUP ; svc #0` — the Linux
          `exit_group` syscall: X8 is the number, X0 (already the status,
          return register and first syscall argument being the same
          register on this ABI) needs no move. Nothing follows the `svc`:
          it does not return.
        """
        self.asm.emit(encode_stp_sp_pre(0, 31))
        before = len(self.asm.extern_refs)
        self._emit_mov_imm("X0", 0)
        self._emit_extern_call("fflush")
        self._compiler_trap_addrs.update(
            addr for sym, addr, _, kind in self.asm.extern_refs[before:]
            if kind == "bl" and sym == "fflush")
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_and_xd_xn_imm(0, 0, M.EXIT_STATUS_BITS))
        self.asm.emit(encode_ldp_sp_post(29, 30))
        self.asm.emit(encode_movz_xd_imm(8, LINUX_SYS_EXIT_GROUP))
        self.asm.emit(encode_svc(0))

    def _emit_exit(self, status) -> None:
        """Leave the machine with `status`: flush every open stream, then the
        raw Darwin trap.  Never returns, and nothing is emitted after it.

        `status` is an `int` to materialise as an immediate, or **`None` to mean
        the word is at `[sp]`** — pushed there by `_emit_diverge` before the
        finally flush so that it survives it, which is the reason the parameter
        is allowed to be a `None` rather than a register number: the stack is the
        only storage that is not the C library's to reuse, and the exit is the
        one place this emitter cannot know what a call did to a scratch
        register.

        The computed form masks to `M.EXIT_STATUS_BITS`, which the literal form
        gets from `raise_exit_status` instead — so both deliver the same byte and
        the raw `svc` (which does **not** truncate the way `exit(3)` does, which
        is the measured reason `raise SystemExit(-1)` is 255 and not 1) cannot
        leave a status only one of the two machines agrees with.

        **The flush is the whole reason this is one method.**  The trap itself is
        `movz x0, #status ; movz x16, #1 ; svc #0x80` — a raw `SYS_exit`, which
        does not touch stdio, so everything the program printed is still in
        stdout's buffer when the process stops.  stdout is block-buffered
        whenever it is not a terminal, which is every case a sweep or a test
        harness creates (`subprocess.run(capture_output=True)`), so a program
        that printed and then took an error exit printed NOTHING on arm64 while
        printing everything on x86-64 — whose exit is a call to the C library's
        `exit(status)` (`formal/x86_64_codegen.py::_emit_call_exit`), and `exit`
        flushes every open stream.  Measured, both architectures, same source:

            def main() -> Int32:
                print("before")
                xs = [1, 2, 3]
                print(xs[7])          # the subscript traps
                return 0

        x86-64 prints `before` and exits 1; arm64 printed nothing.  It is the
        two architectures disagreeing about what a program left on stdout, and
        `test_formal_x86_64_parity.py` is the file that exists to keep that
        closed — a differential-against-CPython fuzzer structurally cannot see
        it, because every program that reaches one of these exits raises in
        CPython and so never reaches an image.

        `fflush(NULL)` is the same call `print(..., flush=True)` already emits
        through the same `_emit_call` (see `_emit_print`), so this costs no new
        mechanism and no new symbol: `NULL` is the C library's "every stream",
        and there is exactly one stream this model writes, which is the fact
        `print(file=…)`'s refusal is stated on (`M.print_kwargs`).

        Twenty sites share this method, which is the point of it: twenty copies
        of the trap is how twenty call sites come to differ, and the flush is
        the part that is easy to forget at the twenty-first.

        **`status is None` is the one caller that has no immediate to put in
        X0**, and it is a spelling rather than a second exit because the flush is the part
        that must not be duplicated. With it, the status is ALREADY in X0 (an
        expression was emitted for it) and the two extra instructions are what
        carry it across the `fflush` call — which clobbers every caller-saved
        register, X0 included, and would otherwise leave the exit status as
        whatever `fflush` returned. `STP X0, XZR, [SP,#-16]!` /
        `LDP X0, XZR, [SP],#16` is the pair `_flush_pending_finally` already
        emits for exactly this reason, and 16 bytes is chosen because the stack
        this model keeps is 16-byte aligned, so the push cannot unalign the
        frame's own invariant.

        The mask is HERE and not in `model.raise_exit_status` because a
        computed value does not exist until this point: `exit(3)` truncates to
        a byte, so a `raise SystemExit(code())` where `code()` returns -1 must
        leave 255 and not 2^64-1. Measured both ways, both architectures; the
        row is `systemexit_with_a_computed_status` in
        `test_formal_exceptions.py`.

        **What it costs the proof layer, stated rather than left to be found.**
        `arm64_step` cannot step past a `BL` (it takes the call's target, which
        is outside the image, and returns `none`), so a program whose image
        contains one of these exits now HALTS the machine model at the flush
        rather than at the trap.  That is the same boundary every extern call
        already is, and `_unfollowable_calls` is what reports it — but it is a
        real difference in what an arm64 theorem SAYS, so it is worth the
        measurement rather than the assumption: every one of the 51 programs in
        `formal/examples/` emits NO exit trap at all (measured, `svc` absent from
        each entry function's range), so no example's proof changed.
        """
        if status is None:
            self.asm.emit(encode_stp_sp_pre(0, 31))
        self._emit_trap_flush()
        if status is None:
            self.asm.emit(encode_ldp_sp_post(0, 31))
            # `exit(3)`'s low BYTE, so a computed value out of byte range is the
            # number the C library would deliver rather than the word the
            # expression produced.
            self.asm.emit(encode_and_xd_xn_imm(0, 0, M.EXIT_STATUS_BITS))
        else:
            self.asm.emit(encode_movz_wd_imm(0, status))
        self.asm.emit(encode_movz_wd_imm(16, 1))
        self.asm.emit(encode_svc(0x80))

    def _emit_trap_flush(self) -> None:
        """`fflush(NULL)`, and RECORD where the call landed.

        The recording is the point of the method, and it could not be done by
        taking the assembler's position before the call: `_emit_call` emits the
        ARGUMENT first (`fflush(NULL)` is `mov w0, #0` and then `bl fflush`), so
        the position before the call is twelve bytes short of the `BL`. Reading
        the addresses the call actually appended to `asm.extern_refs` is
        therefore the only way to name the instruction, and naming it is what
        `info["compiler_traps"]` is for — `formal/arm64_proof_gen.py::
        _program_extern_calls` subtracts these addresses from the program's own
        extern calls, so a program whose only unbound call is a trap the program
        never takes gets its run tests back. Measured on
        `formal/examples/mod_by_var.mojo`: without this the example is a
        `lean-rejected` row whose first diagnostic is a false
        `run_pc_reached … = true`, and with it the example's ordinary run test
        (`run_result_exit … = mojo 10`) is emitted and is true.

        Filtered to `fflush` rather than to "whatever the call added", because
        `_emit_call` on a computed status can reach a nested call of its own and
        a nested `exit(f())` is the PROGRAM's call, not a compiler trap.
        """
        before = len(self.asm.extern_refs)
        self._emit_call(F.CallExpr(func=F.IdentExpr(name="fflush"),
                                   args=[F.IntLiteral(0)]))
        self._compiler_trap_addrs.update(
            addr for sym, addr, _, kind in self.asm.extern_refs[before:]
            if kind == "bl" and sym == "fflush")

    def _emit_diverge(self, status: int | None = 1) -> None:
        """Leave the machine: run every enclosing finally, then `exit(status)`.

        The ONE way control stops on this path, and both of its callers share
        it rather than spelling the exit each: a `raise`, which has no unwinder
        to route to, and a dialect trap used as a statement
        (`model.mlir_effect_diverge_call`), which has no result and so leaves
        nothing else to emit. Two copies of the exit is how two of them come to
        differ, and the finally flush is the part that is easy to drop — a
        `raise` inside a `try` must still run the `finally` on its way out.

        `status` is a parameter rather than a constant because
        `raise SystemExit(3)` is CPython's way of saying "exit 3", and
        `model.raise_exit_status` is where that is decided. Every other caller
        passes nothing and gets the 1 the whole hierarchy leaves behind.

        **`None` is the COMPUTED status and the caller has already pushed the
        word**, which is what `_emit_exit` pops. The push is here rather than in
        `_emit_raise` because the finally flush is here: it is SP-balanced
        (`stp`/`ldp` around the bodies), so a word pushed before it survives, and
        a word held in a register would not be guaranteed to.
        """
        self._flush_pending_finally()
        self._emit_exit(status)

    def _emit_diverge_computed(self, value) -> None:
        """`raise SystemExit(<computed>)`: evaluate it, then leave with it.

        The status is `M.raise_exit_status`'s `None`, and this is the only place
        that answer reaches code. Three things have to happen in this order and
        the order is the whole of it:

        1. the argument is EVALUATED into X0, which is this backend's value
           register, and PUSHED before anything else can run — the arguments
           after it (CPython evaluates left to right, and `raise SystemExit(a,
           b())` is a `TypeError` at run time rather than something this path has
           to reproduce, so `b()` is evaluated for its effects and its word
           discarded) and the finally flush would both overwrite X0;
        2. the remaining arguments run for their effects, in source order;
        3. `_emit_diverge(None)`, which flushes the finallys and pops the word
           back into X0 for the trap.

        **`_flush_pending_finally` cannot lose the word and that is the reason the
        stack is used.** It brackets the finally bodies in `stp x0, xzr, [sp,
        #-16]!` / `ldp x0, xzr, [sp], #16`, so SP is the same before and after and
        the word this pushed is the word that comes back — measured on both
        architectures by `test_formal_exceptions.py`'s `systemexit_*` rows, which
        put a `print` in a `finally` and a `code()` call in the status so the two
        would have to come apart to disagree.
        """
        args = M.raise_arg_exprs(value)
        if not args:
            self._emit_diverge(0)
            return
        self._emit_expr(args[0])
        self.asm.emit(encode_stp_sp_pre(0, 31))
        for arg in args[1:]:
            self._emit_expr(arg)
        self._emit_diverge(None)

    def _emit_raise(self, stmt: F.RaiseStmt) -> None:
        """`raise <expr>` — run the expression's effects, then leave the process.

        Two shapes, and the difference is whether the raised expression is an
        exception CLASS this image cannot construct:

        * **a builtin exception class** (`raise ValueError('boom')`, or the bare
          `raise ValueError`) — `model.raise_class_name` recognises it, and
          there is no declaration of `ValueError` here to construct, so the
          call has no symbol to bind and the name has no home. Emitting it as
          an ordinary expression produced two refusals that both named a
          SYMBOL instead of the construct: `BL ValueError` caught by the link
          audit, and `'ValueError' has no home` from the name reader. What
          CPython's contract is for an uncaught one is short enough to state
          exactly — the ARGUMENT EXPRESSIONS run (so `raise ValueError(g())`
          calls `g`), the enclosing `finally` clauses run, the process leaves
          with status 1 and its output flushed — and none of that needs an
          instance, because there is no handler in the image to bind one to.
        * **anything else** — an instance the program built, a call's result, a
          subscript. The expression is emitted as written, which is what this
          path has always done and what makes `raise e` for a local `e` and
          `raise int('zz')` work.

        The two are one decision in `formal/model.py` rather than one per
        backend, and that is the point: the two architectures used to answer
        this question with the same two lines of code, which is exactly the
        arrangement under which they come to disagree.
        """
        value = getattr(stmt, "value", None)
        exc_name = M.raise_class_name(value, self._structs)
        if exc_name is None:
            declared = M.raise_declared_class_name(value, self._structs)
            if declared is not None:
                # `raise MyErr` in CPython instantiates `MyErr`, so it is
                # `raise MyErr()` — and going through the ordinary construction
                # arm is what keeps a class whose `__init__` PRINTS honest:
                # CPython runs the constructor, so this must too, and the
                # refusal for a constructor body this path cannot lower keeps
                # answering rather than being routed around. The status is 1,
                # because `MyErr` is not `SystemExit`.
                self._emit_expr(M.raise_zero_arg_construction(
                    declared, getattr(stmt, "line", 0) or 0))
                self._emit_diverge()
                return
            if value is not None:
                self._emit_expr(value)
            self._emit_diverge()
            return
        status = M.raise_exit_status(exc_name, value,
                                     argument_is_int=self._sys_exit_status_is_int(
                                         value))
        if status is None:
            # A COMPUTED status: the argument is the status, so it is evaluated
            # once and carried, not evaluated for its effects and then discarded
            # — and `_emit_diverge_computed` is where those three steps are.
            self._emit_diverge_computed(value)
            return
        for arg in M.raise_arg_exprs(value):
            self._emit_expr(arg)
        self._emit_diverge(status)

    def _sys_exit_status_is_int(self, value) -> bool:
        """Is `raise SystemExit(value)`'s argument an INTEGER this build can
        compute — `model.raise_exit_status`'s gate, asked with this function in
        hand.

        The one reader of it in this backend, and the reason it is a method and
        not a module function is that it needs `self._vkinds`: the answer is
        about the kinds of THIS function's names and calls, which
        `_scan_value_kinds` has already computed WITH this backend's
        `func_kind` hook and which `model.py` cannot rebuild — see
        `model.raise_status_argument_is_an_integer`'s measurement of what a
        hookless `ValueKinds` gets wrong about a `-> str` callee.
        """
        args = M.raise_arg_exprs(value) if value is not None else []
        if not args:
            return False
        return bool(M.raise_status_argument_is_an_integer(
            args[0], getattr(self, "_vkinds", None)))

    def _emit_try(self, stmt: F.TryStmt) -> None:
        """try/except/else/finally without an exception runtime.

        Handlers are skipped: formal has no unwinder, so there is no
        edge from a raise site to an except arm (RaiseStmt itself exits
        the process after flushing finallys). `else` runs on the success
        path (always, without EH). On fall-through the finally emits
        here; on return/break/continue/raise `_flush_pending_finally`
        already ran it — the frame stays on `_pending_finally` (the flush
        no longer truncates), so the pop below removes it exactly once.

        **The fall-through copy is emitted even when an exit edge inside
        the body already flushed this frame**, and that is a fix rather than
        an optimisation: the flush happens where the `return`/`break`/
        `continue`/`raise` is EMITTED, while the fall-through path is a
        different path through the same block, and it is still reachable. The
        old shape decided "was the frame flushed? then the end is unreachable"
        and dropped the copy, which is right for an UNCONDITIONAL `return` and
        wrong for every other case — measured on both architectures, with
        `try: if n > 0: return 1; … finally: print()` printing nothing at all
        when `n` was 0, and with a `continue` inside a `try` in a loop
        skipping the cleanup on every later iteration. Both are the failure
        this path exists to refuse elsewhere: a program that runs, exits 0 and
        has silently not done what its source says. The copy is dead code in
        the unconditional case, which costs bytes and nothing else.
        """
        fin = stmt.finally_body or []
        if fin:
            self._pending_finally.append(fin)
        try:
            for s in stmt.body:
                self._emit_stmt(s)
            for s in (stmt.else_body or []):
                self._emit_stmt(s)
        finally:
            if fin and self._pending_finally \
                    and self._pending_finally[-1] is fin:
                self._pending_finally.pop()
        for s in fin:
            self._emit_stmt(s)


    def _emit_tuple_assign(self, stmt: F.AssignStmt) -> None:
        """`a, b = rhs` — two shapes, matching GIMPLE's unpack split.

        Literal TupleExpr/ListExpr of matching length: evaluate each
        element independently (so swaps are safe), push, pop into targets.

        Anything else (CallExpr returning a tuple, IdentExpr holding a
        list, …): evaluate once — X0 is the stack-blob address
        `[count:i64][e0..en-1]` — check the runtime count against the
        target count (mismatch → exit(1), same signal as assert), then
        load each slot. The blob layout is the same one `_emit_list`
        builds and `return (…)` / `return […]` leaves in X0."""
        target = stmt.target

        def _tup_slot(el):
            if isinstance(el, F.IdentExpr):
                return el.name
            if isinstance(el, F.MemberExpr):
                key = _member_slot_key(el)
                if key is not None:
                    return key
                # Non-named base (`a[i].x, b = …`): REFUSED, with the words the
                # single-assignment arm above uses for the same store. This used
                # to "evaluate for effects, store nowhere", which is a SILENTLY
                # DISCARDED STORE in a program that then runs and computes an
                # answer nobody wrote — and x86-64's `_tuple_target_key` has
                # refused this shape since, so the same source built on one
                # architecture and was refused on the other. The base is emitted
                # first for the reason `model.member_access_refusal` gives.
                self._emit_expr(M.member_base_node(el))
                raise CodegenError(M.member_access_refusal(
                    el, self.func_name, self._frame_holders))
            if isinstance(el, F.TupleExpr):
                # Nested target `(a, b), c = rhs` — handled by the
                # recursive unpack below; this slot is a nested group.
                return ("nested", el)
            if isinstance(el, F.SubscriptExpr):
                # `a[i], b = rhs` — an element target keeps its own
                # bounds-checked store, the same one `a[i] = v` uses, so a
                # tuple unpack and a single store agree on what an
                # out-of-range index does (both exit(1)).
                return ("sub", el)
            raise CodegenError(
                "tuple assignment target elements must be plain names "
                f"(got {type(el).__name__})")

        slots = [_tup_slot(el) for el in target.elements]
        n_t = len(target.elements)
        value = stmt.value
        if isinstance(value, (F.TupleExpr, F.ListExpr)):
            if len(value.elements) != n_t:
                raise CodegenError(
                    f"tuple assignment length mismatch: {n_t} targets, "
                    f"{len(value.elements)} values")
            for el in value.elements:
                self._emit_expr(el)
                self.asm.emit(encode_stp_sp_pre(0, 31))
            for i in range(n_t - 1, -1, -1):
                self.asm.emit(encode_ldp_sp_post(0, 31))
                sl = slots[i]
                if sl is None:
                    continue
                self._store_tup_slot(sl, 0)
            return

        # Blob unpack: X0 = [count][e0..] after evaluating the RHS once.
        #
        # The container family's refusal, asked BEFORE the RHS is emitted so a
        # frame address cannot reach the arity check that reads a field's value
        # as an element count. Measured on both architectures: without it,
        # `p = P(2, 99); a, b = p` printed `a=99 b=0` on arm64 and
        # `a=99 b=171778048` on x86-64, and with `x = 1` the same program exited
        # 1 printing nothing — where CPython prints `a=2 b=99` and `a=1 b=2`.
        self._refuse_frame_unpack_operand(value)
        self._emit_expr(value)
        self.asm.emit(encode_mov_zr_xn(9, 0))          # X9 = blob base
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))   # X1 = count
        self.asm.emit(encode_sub_xd_xn_imm(2, 1, n_t)) # X2 = count - n_t
        self._tup_counter += 1
        tid = self._tup_counter
        fail_label = f"{self.func_name}_tup{tid}_bad"
        ok_label = f"{self.func_name}_tup{tid}_ok"
        self.asm.emit(encode_cbnz_xn(0, 2))            # offset placeholder
        self.asm.emit_label_rel(fail_label, here_offset=-4)
        self._emit_b_to(ok_label)
        self.asm.label(fail_label)
        # Darwin arm64 exit(1) — same signal as a failed assert, through the
        # one exit every site on this backend shares.
        self._emit_exit(1)
        self.asm.label(ok_label)
        # Push e0..e(n-1); pop assigns last target first.
        #
        # The STRIDE is `M.walk_stride`'s, not the element stride, and this is
        # the same bug `for k in d` had and `M.walk_stride` was written for: a
        # dict is `[npairs][k0][v0][k1][v1]…`, so CPython's `k, v = d` binds the
        # two KEYS and an element-stride read binds the key and the value — the
        # second target answers the first VALUE. Measured on both architectures
        # before this line: `d = {"a": 1, "b": 2}; k, v = d; print(k); print(v)`
        # printed `4376687999` and `1` on x86-64 and `4328785236` and `1` on
        # arm64 — two DIFFERENT addresses for the same key, so the two
        # architectures disagreed as well as disagreeing with CPython, all of
        # it exit 0. The count check above is already the right one (a dict's
        # count field holds its pair count), which is why only the loads move.
        stride = M.walk_stride(self._is_dict_subscript(value))
        for i in range(n_t):
            self._emit_blob_load(9, 8 + stride * i)
            self.asm.emit(encode_stp_sp_pre(0, 31))
        for i in range(n_t - 1, -1, -1):
            self.asm.emit(encode_ldp_sp_post(0, 31))
            sl = slots[i]
            if sl is None:
                continue
            self._store_tup_slot(sl, 0)

    def _store_tup_slot(self, slot, reg: int) -> None:
        """Store the unpacked value in X{reg} into one target slot.

        One dispatcher for both unpack paths (literal tuple RHS and blob
        RHS) and all three slot shapes, so a target kind can never be handled
        in one path and missed in the other."""
        if slot is None:
            return
        if isinstance(slot, tuple):
            if slot[0] == "nested":
                self._emit_tuple_assign_nested(slot[1], reg)
            else:
                self._emit_subscript_store_reg(slot[1], reg)
            return
        self._store_var(slot, reg)

    def _emit_tuple_assign_nested(self, elements, reg: int) -> None:
        """Unpack a nested tuple-target group against a blob pointer.

        `elements` is a TupleExpr/ListExpr target node (or a plain list).
        `reg` holds the nested blob pointer `[count][e0…]`. Compile-only:
        the outer unpack already validated top-level arity."""
        if isinstance(elements, (F.TupleExpr, F.ListExpr)):
            els = list(elements.elements)
        else:
            els = list(elements)
        self.asm.emit(encode_mov_zr_xn(9, reg))
        for i, el in enumerate(els):
            self._emit_blob_load(9, 8 * (i + 1))
            if isinstance(el, F.IdentExpr):
                self._store_var(el.name, 0)
            elif isinstance(el, F.MemberExpr):
                key = _member_slot_key(el)
                if key is not None:
                    self._store_var(key, 0)
            elif isinstance(el, (F.TupleExpr, F.ListExpr)):
                # Nested-nested: X0 is a pointer to a further blob.
                self._emit_tuple_assign_nested(el, 0)
            # else: leave value in X0 (dropped)

    def _emit_if(self, stmt: F.IfStmt) -> None:
        """if / elif / else — elifs lower to a chain of nested conditionals."""
        self._if_counter += 1
        if_id = self._if_counter
        end_label = f"{self.func_name}_endif_{if_id}"

        # Build the else-chain: else_body is the innermost; walk elifs
        # reversed so elifs[0] ends up as the first alternate test.
        # We emit sequentially: test; fail → next test; pass → body; B end.
        branch_labels = []
        # First: the main condition.
        # Collect (cond, body) pairs in source order: (main, elif0, elif1, ...)
        tests = [(stmt.condition, stmt.then_body)]
        for cond, body in (stmt.elifs or []):
            tests.append((cond, body))

        has_fallthrough_else = stmt.else_body is not None or bool(stmt.elifs)
        # For each test except possibly the last, a failed test jumps to the
        # next test's label (or to else/end).
        next_labels = []
        for i in range(len(tests)):
            next_labels.append(f"{self.func_name}_if{if_id}_alt_{i}")
        else_label = f"{self.func_name}_else_{if_id}"

        # The flagged names that may be unbound BEFORE this if: every arm
        # forks from that state, so each arm — condition first, because an
        # elif's condition runs in the pre-if state, not in the previous
        # arm's body state — is walked on a copy of it, and the join after the
        # if unions the arms' end states. With no else, the fall-through is a
        # third arm that ends where it started. A store one arm made is not a
        # store the other arm made, which is the whole reason the sets fork.
        if_base = set(self._mub) if self._lb_flags else None
        arm_ends = []
        for i, (cond, body) in enumerate(tests):
            self.asm.label(next_labels[i])
            fail = next_labels[i + 1] if i + 1 < len(tests) else (
                else_label if has_fallthrough_else else end_label)
            if if_base is not None:
                self._mub = set(if_base)
            if not self._emit_branch_unless(cond, fail):
                self._emit_truthy_word(cond)
                self.asm.emit(encode_cmp_xn_imm(0, 0))
                self._record_cond_branch()
                self.asm.emit(encode_cbz_xn(0, 0))
                self.asm.emit_label_rel(fail, here_offset=-4)
            for s in body:
                self._emit_stmt(s)
            if if_base is not None:
                arm_ends.append(set(self._mub))
            if i < len(tests) - 1 or stmt.else_body is not None:
                self._emit_b_to(end_label)

        if has_fallthrough_else:
            self.asm.label(else_label)
            if if_base is not None:
                self._mub = set(if_base)
            if stmt.else_body:
                for s in stmt.else_body:
                    self._emit_stmt(s)
            if if_base is not None:
                arm_ends.append(set(self._mub))
        elif if_base is not None:
            arm_ends.append(set(if_base))
        if if_base is not None:
            joined = set()
            for e in arm_ends:
                joined |= e
            self._mub = joined
        self.asm.label(end_label)

    def _emit_b_to(self, label: str) -> None:
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(label, here_offset=-4)

    def _emit_loop(self, cond, body, else_body, for_info) -> None:
        """while or for-range loop with optional else clause.

        A `while` is the obvious layout:

            start:  <condition>  --falsy--> false:
                    <body>
            step:   B start
            false:  [<else_body>]
            end:

        A `for … in range(…)` is NOT the same shape, and the whole difference is
        one rule: **CPython binds the loop variable to each value the iteration
        produces, so after the loop it holds the LAST one** — while this layout
        tests the counter before it is advanced, so its exit path arrives one
        past. Measured, both architectures, on a five-line program:
        `for i in range(0, 3): …` then `print(i)` is 2 under CPython and was 3.

            start:  <test>  --holds--> init:   i = start_val
                    B false                   (an empty range must not BIND
            init:   i = start_val             the counter at all — see below;
            body:   <body>                    it is CPython's rule, not an
            step:   i += step                 optimisation, and the emptiness
                    <test> --holds--> body     is a run-time fact as often as
                    i -= step                 not a compile-time one)
                    B false
            false:  [<else_body>]
            end:

        The counter is tested BEFORE the increment, so the loop-exit path
        arrives with the counter one past the last value the body saw, and the
        `i -= step` puts it back. Restoring on the exit path rather than testing
        differently is what makes `break` right too: `break` leaves the counter
        at the value the body last had, which is the last value CPython bound,
        and it jumps past the restore.

        The alternative — subtracting on every exit including the empty range —
        is one instruction shorter and is WRONG, and the case that shows it is
        `i = 0` before an `for i in range(0, 0)`: CPython prints 0 and a
        blanket `i -= step` prints `-step`. Hence the first test being emitted
        separately from the loop-back test.

        **The head test reads `start_val`, not the counter, and that is the
        second half of the same rule.** CPython's `for` binds the target only
        when the iteration produces a value, so a range that yields NOTHING must
        leave a name that already held one alone. Storing `start_val` into the
        counter before the test cannot express that: measured on both
        architectures, `i = 7; for i in range(0, 0): …` left `i == 0` where
        CPython leaves 7 — and the emptiness is a RUN-TIME fact as often as not
        (`for i in range(0, k)` with `k <= 0`), so it cannot be decided by
        looking at the arguments. Hence `init:`, between the head test and the
        body, which is where the store goes. It costs a second evaluation of
        `start_val`, so it is only emitted when `model.expr_is_repeatable` says
        the second one has the same answer; `for i in range(f(), 0)` keeps the
        store-then-test order, which is the old behaviour and the only sound one
        there. The instruction vocabulary is unchanged (CMP, B.cond, and the
        store the prologue already emitted), so the model needs no new step.

        `continue` → step (for-loops still advance the counter)."""
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        start_label = f"{fn}_loop{wid}_start"
        init_label = f"{fn}_loop{wid}_init"
        body_label = f"{fn}_loop{wid}_body"
        step_label = f"{fn}_loop{wid}_step"
        false_label = f"{fn}_loop{wid}_false"
        end_label = f"{fn}_loop{wid}_end"

        is_for = for_info is not None
        for_conds = None
        # Whether the head test can read `start_val` and leave the store for
        # `init:`. Set here so the prologue below knows not to store, and read
        # again inside the loop; `model.expr_is_repeatable` is the shared answer
        # and the x86-64 backend asks the same question for the same reason.
        bind_after_test = False
        if is_for:
            target, rargs = for_info
            start_val, end_val, step_val = self._range_info(rargs)
            bind_after_test = M.expr_is_repeatable(start_val)
            if not bind_after_test:
                self._emit_expr(start_val)
                self._store_var(target, 0)
            # The comparison has to follow the step's direction, or a descending
            # range exits immediately (and an ascending one would run away). A
            # step whose sign is only known at runtime is refused rather than
            # silently mis-compiled: the counter advances correctly but the loop
            # bound would be the wrong way round, which is a wrong answer, not a
            # slow one.
            _down = self._for_step_sign(step_val)
            if _down is None:
                raise CodegenError(
                    f"for-range step must be a literal or a negated "
                    f"literal, so the loop bound can be chosen at compile "
                    f"time (got {step_val!r})")
            for_conds = ("hi", "gt") if _down else ("cc", "lt")

        # The flagged names that may be unbound BEFORE the loop: the exit path
        # — and the join after it — arrives where the body never ran, so the
        # state there is the pre-loop one, and the restore below is what hands
        # it to the else body and to the code after the loop. Taken AFTER the
        # prologue store above because with `bind_after_test` false that store
        # runs on every path, empty range included: the target is bound there
        # wherever the loop goes, and the flag its hook sets says so, so a
        # check after such a loop would be dead code in the image. The body
        # needs no save of its own: the target's `init:` store (or the
        # prologue's) has already narrowed it out, and a name the body stores
        # is a name the flag SETS, through the same hook.
        saved_mub = set(self._mub) if self._lb_flags else None

        self._loops.append({"start": start_label, "step": step_label,
                            "break": end_label,
                            "fin_depth": len(self._pending_finally)})
        try:
            self.asm.label(start_label)
            if is_for:
                # The old lowering called `_emit_cmp` here and never branched
                # on the CSET it left behind: `for i in range(a, b)` computed
                # a boolean, dropped it, and looped forever. Compare and branch
                # on the flags directly.
                #
                # The left operand is `start_val` itself when the store was
                # deferred to `init:`, and the COUNTER otherwise. Both are the
                # same comparison with the same condition codes; the difference
                # is only which word answers it, and only the `init:` below
                # depends on that.
                self._emit_branch_if_cmp(
                    start_val if bind_after_test else F.IdentExpr(target),
                    end_val, for_conds[0], for_conds[1],
                    init_label if bind_after_test else body_label)
                self._emit_b_to(false_label)
                if bind_after_test:
                    self.asm.label(init_label)
                    self._emit_expr(start_val)
                    self._store_var(target, 0)
            elif not self._emit_branch_unless(cond, false_label):
                self._emit_truthy_word(cond)
                self.asm.emit(encode_cmp_xn_imm(0, 0))
                self._record_cond_branch()
                self.asm.emit(encode_cbz_xn(0, 0))
                self.asm.emit_label_rel(false_label, here_offset=-4)

            self.asm.label(body_label)
            for s in body:
                self._emit_stmt(s)

            self.asm.label(step_label)
            if is_for:
                self._emit_for_inc(target, step_val)
                self._emit_branch_if_cmp(F.IdentExpr(target), end_val,
                                         for_conds[0], for_conds[1],
                                         body_label)
                self._emit_for_restore(target, step_val)
                self._emit_b_to(false_label)
            else:
                self.asm.emit(encode_b(0))
                self.asm.emit_label_rel(start_label, here_offset=-4)

            self.asm.label(false_label)
            if saved_mub is not None:
                self._mub = saved_mub
            for s in (else_body or []):
                self._emit_stmt(s)
            self.asm.label(end_label)
        finally:
            self._loops.pop()

    def _emit_for_list(self, stmt, else_body) -> None:
        """for x in <list-blob iterable> (not range), including tuple targets.

        The iterable is evaluated once into `_fb{d}` (X0 → temp). The blob
        layout matches `_emit_list` / tuple return: [count:i64][elem…].
        Index lives in `_fi{d}`. Element address = blob+8+8*i via
        ADD #8 then ADD Xm,LSL #3 then LDR.

        Target may be a plain name or the parser's tuple spelling
        `"(a, b)"` — names come from the shared `_lbn_target_names` walk
        (same split GIMPLE/register allocation use). For a tuple target,
        each element must itself be a blob `[count][e0…]`; count is checked
        against the target arity (mismatch → exit(1), same as `a, b = rhs`).
        break → end; continue → step (increments i first)."""
        d = self._for_list_depth
        self._for_list_depth += 1
        try:
            it = stmt.iterable
            # Any expression that materializes a list/set/tuple blob (or a
            # string/byte view) is a legal iterable — `_emit_expr` under
            # container ctx produces the pointer `_emit_for_list` walks.
            # Previously a narrow allowlist rejected TernaryExpr /
            # MemberExpr / CallExpr shapes that lower fine.
            iter_ok = isinstance(it, (
                F.IdentExpr, F.ListExpr, F.TupleExpr, F.SetExpr,
                F.DictExpr, F.StringLiteral, F.SubscriptExpr, F.SliceExpr,
                F.Comprehension, F.MemberExpr, F.TernaryExpr, F.UnaryOp,
                F.CallExpr, F.BinaryOp, F.AwaitExpr, F.WalrusExpr))
            if not iter_ok:
                raise CodegenError(
                    "formal arm64 path only supports `for x in range(...)` "
                    f"loops (got iterable {type(it).__name__})")
            # The blob walk below reads the count at offset 0 of the iterable
            # and then elements at `base + 8 + 8k`, so a FRAME ADDRESS here
            # iterates the struct's fields.  Measured on both architectures:
            # summing a four-field struct gave 99 on arm64 and 53 on x86-64.
            self._refuse_frame_container_operand("a for-in iteration", it)
            self._refuse_scalar_container_operand("a for-in iteration", it)
            self._refuse_non_container_operand("a for-in iteration", it)
            self._refuse_frame_slot_element("a for-in iteration", it)
            self._refuse_string_iteration("a for-in iteration", it)
            ttree = M.for_target_tree(stmt.target) if isinstance(
                stmt.target, str) else None
            # The SHAPE's leaves, not `_lbn_target_names`: that reader STRIPS
            # the star from a `*rest` leaf, so `for a, *b in ...` passed
            # validation and the emitter stored under a name nothing
            # allocated, where x86-64 refuses it. Both backends now read the
            # same `M.for_target_leaves`.
            leaves = M.for_target_leaves(ttree) if ttree is not None else []
            if not leaves or any(not n.isidentifier() for n in leaves):
                raise CodegenError(
                    f"for-loop target must be a plain name or tuple of "
                    f"plain names (got {stmt.target!r})")
            is_tuple_target = isinstance(ttree, list)

            self._while_counter += 1
            wid = self._while_counter
            fn = self.func_name
            start_label = f"{fn}_fl{wid}_start"
            step_label = f"{fn}_fl{wid}_step"
            false_label = f"{fn}_fl{wid}_false"
            end_label = f"{fn}_fl{wid}_end"

            fi_name, fb_name = f"_fi{d}", f"_fb{d}"
            fi_reg = self._var_regs.get(fi_name)
            fb_reg = self._var_regs.get(fb_name)

            # Materialize the iterable once (also correct for `for x in x`).
            # Container ctx makes BinaryOp `+`/`|` lower as list/set ops.
            self._container_ctx += 1
            try:
                self._emit_expr(stmt.iterable)
            finally:
                self._container_ctx -= 1
            self._store_var(fb_name, 0)
            self.asm.emit(encode_movz_wd_imm(0, 0))
            self._store_var(fi_name, 0)

            # The `_emit_loop` twin: the body runs only past the count test,
            # where the per-element store has already bound the target (and
            # set its flag through the same hook), so the pre-loop state is
            # the one the false path and the join after the loop carry.
            saved_mub = set(self._mub) if self._lb_flags else None

            self._loops.append({"start": start_label, "step": step_label,
                                "break": end_label,
                                "fin_depth": len(self._pending_finally)})
            try:
                self.asm.label(start_label)
                self._load_var(fb_name, 9)
                self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
                if fi_reg is not None:
                    self.asm.emit(encode_cmp_xn_xm(fi_reg, 1))
                else:
                    self._load_var(fi_name, 0)
                    self.asm.emit(encode_cmp_xn_xm(0, 1))
                self.asm.emit(encode_cset_xd_cond(0, "lt"))
                self.asm.emit(encode_cbz_xn(0, 0))
                self.asm.emit_label_rel(false_label, here_offset=-4)

                self.asm.emit(encode_add_xd_xn_imm(
                    2, 9, M.BLOB_HEADER_BYTES))
                # `LSL #4` on a dict pair blob, `LSL #3` on a list blob, and
                # NEITHER on a byte blob (whose elements are one byte apart, so
                # the index is the offset): the x86-64 `_emit_for_list` comment is
                # the measurement, and this is the same question on the same
                # terms.  A dict is `[npairs][k0][v0][k1][v1]…`, so one COUNT is
                # one PAIR and the `#3` walk reads `k0, v0, k1` — `for k in d`
                # binding half the values.  The decision is `M.walk_stride`'s (the
                # same rule a membership test asks) over the iterable's OWN
                # element stride; `lsl3`/`lsl4` are two hand-encoded
                # instructions, so the stride is compared rather than shifted,
                # and a stride of 1 is the third answer and it is an ADD.
                stride = M.walk_stride(
                    self._is_dict_subscript(it),
                    M.blob_elem_stride(self._expr_str_kind(it)))
                if stride == M.PAIR_STRIDE:
                    step = encode_add_xd_xn_xm_lsl4
                elif stride == M.ELEM_STRIDE:
                    step = encode_add_xd_xn_xm_lsl3
                else:
                    step = encode_add_xd_xn_xm
                if fi_reg is not None:
                    self.asm.emit(step(2, 2, fi_reg))
                else:
                    self._load_var(fi_name, 0)
                    self.asm.emit(step(2, 2, 0))
                if stride == M.BYTE_ELEM_STRIDE:
                    # A byte blob yields BYTES, and a byte is the integer
                    # `0..255`, so this is `LDRB` — the same load
                    # `_emit_subscript_load` picks for a byte element and the
                    # same one a `char *` subscript uses. A word load here
                    # would bind `c` to seven bytes of whatever follows.
                    self.asm.emit(encode_ldrb_wd_wn(0, 2, 0))
                else:
                    self.asm.emit(encode_ldr_xt_xn_imm(0, 2, 0))

                if is_tuple_target:
                    # X0 = element (pointer to [count][e0…] blob).
                    # Nested groups are themselves blobs — recurse.
                    self._emit_for_unpack(ttree, f"{fn}_flt{wid}")
                else:
                    self._store_var(leaves[0], 0)

                for s in stmt.body:
                    self._emit_stmt(s)

                self.asm.label(step_label)
                if fi_reg is not None:
                    self.asm.emit(encode_add_xd_xn_imm(fi_reg, fi_reg, 1))
                else:
                    self._load_var(fi_name, 0)
                    self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))
                    self._store_var(fi_name, 0)
                self._emit_b_to(start_label)

                self.asm.label(false_label)
                if saved_mub is not None:
                    self._mub = saved_mub
                for s in else_body:
                    self._emit_stmt(s)
                self.asm.label(end_label)
            finally:
                self._loops.pop()
        finally:
            self._for_list_depth -= 1

    def _emit_for_unpack(self, tree, tag: str) -> None:
        """Unpack a for-target tree from the blob pointer in X0.

        `tree` is a leaf name (`str`) or a list of children (tuple target).
        Leaf: move X0 into the name's register. List: X0 must be a blob
        `[count][e0…]` with count == len(children); each child recurses with
        its element in X0. Arity mismatch → exit(1).

        A starred leaf (`*rest`) never reaches this method: the for- and
        comprehension-target validation asks `M.for_target_leaves`, whose
        leaves keep the star, and refuses the target at the identifier check
        with the one shared sentence the x86-64 site gives it. The rest-blob
        machinery this method used to own (`_emit_for_unpack_star_rest`) was
        deleted with that refusal — the option (1) resolution, pinned by
        `test_formal_run.py`'s `both_arch_refuse_a_starred_for_target` and its
        two sibling rows — rather than left as dead code that reads as
        support."""
        if isinstance(tree, str):
            self._store_var(tree, 0)
            return
        n_t = len(tree)
        self.asm.emit(encode_mov_zr_xn(9, 0))          # X9 = blob base
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))   # X1 = count
        self.asm.emit(encode_sub_xd_xn_imm(2, 1, n_t))  # count - n_t
        self.asm.emit(encode_mov_zr_xn(1, 2))           # reuse for test
        self.asm.emit(encode_cmp_xn_imm(1, 0))
        self._tup_counter += 1
        tid = self._tup_counter
        fail_label = f"{tag}_bad{tid}"
        ok_label = f"{tag}_ok{tid}"
        self.asm.emit(encode_cbnz_xn(0, 1))
        self.asm.emit_label_rel(fail_label, here_offset=-4)
        self._emit_b_to(ok_label)
        self.asm.label(fail_label)
        self._emit_exit(1)
        self.asm.label(ok_label)
        for i, child in enumerate(tree):
            self._emit_blob_load(9, 8 * (i + 1))
            self._emit_for_unpack(child, tag)

    def _range_info(self, rargs: list) -> tuple:
        """(start, end, step) expressions for range(): 1/2/3 args."""
        zero = F.IntLiteral(0)
        one = F.IntLiteral(1)
        if len(rargs) == 1:
            return zero, rargs[0], one
        if len(rargs) == 2:
            return rargs[0], rargs[1], one
        if len(rargs) == 3:
            return rargs[0], rargs[1], rargs[2]
        raise CodegenError(f"range() takes 1-3 arguments, got {len(rargs)}")

    def _for_step_sign(self, step):
        """True if `step` counts down, False if up, None if not decidable.

        Mirrors the forms `_for_inc_body` accepts, so the loop test and the
        counter advance always agree on the direction.
        """
        if isinstance(step, F.UnaryOp) and step.op == "-":
            if isinstance(step.operand, F.IntLiteral):
                return step.operand.value != 0
            return None  # `-x`: sign depends on the runtime value
        if isinstance(step, F.IntLiteral):
            return step.value < 0
        return None

    def _emit_for_inc(self, target: str, step) -> None:
        """Advance a for-range counter by `step`.

        Accepts IntLiteral / IdentExpr, and UnaryOp `-` of either (so
        `range(a, b, -1)` lowers — the parser keeps `-1` as
        `UnaryOp('-', IntLiteral(1))`, not a negative literal). Negative
        steps use SUB (ARM64 ADD imm12 is unsigned)."""
        self._emit_for_step(target, step, subtract=False)

    def _emit_for_restore(self, target: str, step) -> None:
        """Walk the for-range counter BACK by `step`, on the loop-exit path.

        The same arithmetic as `_emit_for_inc` with the direction flipped, and
        it shares that method's body rather than repeating it: the two must
        accept the same step spellings, because a step the advance can lower and
        the restore cannot would leave the loop's exit value undefined for
        exactly the spellings a program is most likely to use. See
        the loop's exit value is defined for exactly the spellings a program is
        most likely to use."""
        self._emit_for_step(target, step, subtract=True)

    def _emit_for_step(self, target: str, step, subtract: bool) -> None:
        # RMW on the counter: register home edits in place; spill home
        # loads to X11, operates, stores back (X12 holds a spilled step
        # operand when one is needed).
        if target in self._var_regs:
            self._for_inc_in(target, step, subtract)
            return
        self._load_var(target, 11)
        self._for_inc_scratch(step, 11, subtract)
        self._store_var(target, 11)

    def _for_inc_in(self, target: str, step, subtract: bool = False) -> None:
        ireg = self._var_regs[target]
        self._for_inc_body(ireg, step, subtract)

    def _for_inc_body(self, ireg: int, step, subtract: bool = False) -> None:
        # `subtract` flips which instruction each spelling reaches for, and the
        # pairing is by SIGN: advancing by a negative literal is SUB, so
        # restoring by one is ADD, and an ADD of the negated immediate is the
        # only spelling of that arm64 offers (its ADD imm12 is unsigned).
        def op_for(value: int):
            """(immediate encoder, immediate) for `+= value`."""
            add, sub = encode_add_xd_xn_imm, encode_sub_xd_xn_imm
            if subtract:
                return (sub, value) if value >= 0 else (add, -value)
            return (add, value) if value >= 0 else (sub, -value)

        if (isinstance(step, F.UnaryOp) and step.op == "-"
                and isinstance(step.operand, F.IntLiteral)):
            enc, imm = op_for(-step.operand.value)
            self.asm.emit(enc(ireg, ireg, imm))
            return
        if isinstance(step, F.IntLiteral):
            enc, imm = op_for(step.value)
            self.asm.emit(enc(ireg, ireg, imm))
            return
        if isinstance(step, F.UnaryOp) and step.op == "-" \
                and isinstance(step.operand, F.IdentExpr):
            sreg = self._var_reg_or_scratch(step.operand.name, 12)
            self.asm.emit(encode_sub_xd_xn_xm(ireg, ireg, sreg) if subtract
                          else encode_add_xd_xn_xm(ireg, ireg, sreg))
            return
        if isinstance(step, F.IdentExpr):
            sreg = self._var_reg_or_scratch(step.name, 12)
            self.asm.emit(encode_sub_xd_xn_xm(ireg, ireg, sreg) if subtract
                          else encode_add_xd_xn_xm(ireg, ireg, sreg))
            return
        if isinstance(step, F.BinaryOp) and step.op == "+" \
                and isinstance(step.left, F.IdentExpr):
            k = step.right
            if isinstance(k, F.IntLiteral) and k.value >= 0:
                sreg = self._var_reg_or_scratch(step.left.name, 12)
                if subtract:
                    self.asm.emit(encode_sub_xd_xn_xm(ireg, ireg, sreg))
                    self.asm.emit(encode_sub_xd_xn_imm(ireg, ireg, k.value))
                    return
                self.asm.emit(encode_add_xd_xn_xm(ireg, ireg, sreg))
                self.asm.emit(encode_add_xd_xn_imm(ireg, ireg, k.value))
                return
        raise CodegenError("for-loop step must be a literal or a variable")

    def _for_inc_scratch(self, step, dst: int, subtract: bool = False) -> None:
        """Same as _for_inc_body but counter lives in `dst` (already loaded)."""
        self._for_inc_body(dst, step, subtract)

    # ── Expressions (result in X0) ─────────────────────────────────

    def _emit_expr(self, expr) -> None:
        # An MLIR attribute/type template is refused HERE, at the top of the
        # walk, rather than at the subscript address computation below. The
        # address path is only reached for a `SubscriptExpr`, and the construct
        # has a THIRD spelling that reaches no subscript at all: the dotted
        # `__mlir_attr.`#kgen.param.expr<…>``, which is a plain member read and
        # so fell through to `_load_var` on a name nothing defines. It built,
        # it ran, and it printed a fabricated word — 10 here, 0 on x86-64, for
        # the same source, and 1 on this architecture if the program had five
        # more locals. `is_mlir_template` keys on the base name, so one call
        # covers all three spellings and both architectures (the text is the
        # shared arch-free one).
        why = M.mlir_template_refusal(expr)
        if why is not None:
            raise CodegenError(why)
        # Likewise a `...`, which used to reach the walk's tail and be named as
        # an AST node the author never wrote. Shared text, so x86-64 says the
        # same thing — and neither says the false thing x86-64 used to append
        # about containers and strings.
        why = M.ellipsis_refusal(expr)
        if why is not None:
            raise CodegenError(why)
        # The RECEIVER of an inlined `__init__`, and the FIELD of one.  Neither
        # is in the source: they are what `model.init_receiver_rewrite` turned
        # `self` into once the body's stores were decided to run at the
        # construction site, because the block that object is being built in is
        # THIS call site's and its address is what `self` meant.  Asked here,
        # at the top of the walk, because both are ARGUMENTS to a lifted
        # `Class_m(<receiver>, …)` call and everything downstream — the argument
        # binder, the spill-and-pop sequence, the callee's frame-holder
        # contract — is then the code a method call has always run.
        if isinstance(expr, (M.CtorReceiver, M.CtorField)):
            self._emit_ctor_receiver(expr)
            return
        if isinstance(expr, M.FloatPrintOperand):
            self._emit_float_print_operand(expr)
            return
        if isinstance(expr, M.TemplatePrintOperand):
            self._emit_template_print_operand(expr)
            return
        if isinstance(expr, F.IntLiteral):
            self._emit_mov_imm("X0", expr.value)
            return

        if isinstance(expr, F.IdentExpr):
            # A `comptime NAME = ...` binding is a compile-time constant, not
            # a local: no register or slot was ever assigned to it, so the
            # ordinary `_load_var` below would read whatever happens to be in
            # a register. Materialize the folded value instead — which is also
            # what makes the constant "dead-end" in a load-immediate, the same
            # place the gimple path's bare `(int64_t)N` literal dead-ends in
            # gcc. Consulted for EVERY expression context, not just other
            # comptime ones, for the reason mojo/middle/comptime.py gives.
            if expr.name in self._comptime_vals:
                self._emit_comptime_read(expr.name)
                return
            # Python singletons parse as bare idents (True/False become
            # BoolLiteral; None stays IdentExpr). Materialize them as
            # integers so `x is None` compares against 0, not a random var reg.
            if expr.name == "None":
                self.asm.emit(encode_movz_wd_imm(0, 0))
                return
            if expr.name == "True":
                self.asm.emit(encode_movz_wd_imm(0, 1))
                return
            if expr.name == "False":
                self.asm.emit(encode_movz_wd_imm(0, 0))
                return
            self._load_var(expr.name, 0)
            return

        if isinstance(expr, F.BoolLiteral):
            self._emit_mov_imm("X0", 1 if expr.value else 0)
            return

        if isinstance(expr, F.NoneLiteral):
            self.asm.emit(encode_movz_wd_imm(0, 0))
            return

        if isinstance(expr, F.StringLiteral):
            # ADRP+ADD loading the string literal's address into X0; bytes
            # appended after the code, immediates back-patched in resolve().
            # Interned by content so equal literals share one address —
            # makes pointer equality valid for dict string keys.
            label = self._intern_string(expr)
            self.asm.emit_adrp_add(0, label)
            return

        if isinstance(expr, F.TstringLiteral):
            self._emit_tstring(expr)
            return

        # A Template's array-field read (`t.strings[i]`, `t.interpolations[i]
        # .value`), asked before the member and subscript arms below, which
        # would read the Template's struct as a frame slot or a blob.
        if self._emit_template_field(expr):
            return

        if isinstance(expr, F.UnaryOp):
            # `-s` is negation of an address and `~s` is a bit complement of
            # one, and both are refused with `model.string_unary_refusal`,
            # which holds the message and the measurements; asking here is what
            # makes the two architectures refuse the same thing. `not` is not
            # in that table any more — the arm below is why.
            ureason = M.string_unary_refusal(
                expr.op, self._expr_str_kind(expr.operand),
                M.spelled(expr.operand))
            if ureason is not None:
                raise CodegenError(ureason)
            if expr.op == "not":
                # The TRUTHINESS conversion and its negation, so one table
                # answers `not s` and `if s:` and they cannot disagree:
                # `_emit_truthy_word` leaves a word whose ZERONESS is the answer
                # (`strlen(s)` for a string, a blob's count for a container, the
                # word itself for an integer or a frame address) and `eq`
                # against zero is `not`.
                #
                # Before this the operand was evaluated directly and compared
                # with zero, which is FALSE for every string including the
                # empty one — measured on both backends, `1 if not e else 0`
                # printed 0 where Python prints 1, so a program testing a
                # string for emptiness was told the empty string is non-empty.
                # `model.string_unary_refusal` used to hold that message; `-`
                # and `~` still need it, `not` no longer does.
                self._emit_truthy_word(expr.operand)
                self.asm.emit(encode_cmp_xn_imm(0, 0))
                self.asm.emit(encode_cset_xd_cond(0, "eq"))
                return
            if expr.op == "-":
                if self._expr_str_kind(expr.operand) == M.FLOAT_KIND:
                    # FNEG, and NOT `NEG` on the bit pattern.  `NEG` on
                    # 0xBFE0000000000000 (`-0.5`) produces the bit pattern of a
                    # DENORMAL — a different number that happens to be small,
                    # which is why the defect survives a test on ordinary values:
                    # `int(-0.5)` answered -8 where CPython answers 0, measured
                    # on both architectures before this arm.  FNEG flips the sign
                    # bit, which is what `-x` means, and it is the ONLY way to
                    # get `-0.0` from `+0.0` — `0.0 - 0.0` is `+0.0`.
                    self._emit_expr(expr.operand)
                    self.asm.emit(encode_fmov_gpr_to_v(0, 0))
                    self.asm.emit(encode_fneg_dd_dn(0, 0))
                    self.asm.emit(encode_fmov_v_to_gpr(0, 0))
                    return
                self._emit_expr(expr.operand)
                self.asm.emit(encode_neg_xd_xn(0, 0))
                self._emit_trunc(self._ttype(expr.operand))
                return
            float_ureason = M.float_unary_refusal(
                expr.op, self._expr_str_kind(expr.operand),
                M.spelled(expr), expr.operand)
            if float_ureason is not None:
                raise CodegenError(float_ureason)
            if expr.op == "+":
                self._emit_expr(expr.operand)
                return
            if expr.op == "~":
                # `~x` — bitwise NOT, one MVN. This branch is what made `~` a
                # refusal on arm64 for an integer: the x86-64 `_emit_unary` has
                # had one since before wave 5, this file did not, and so the
                # two backends would have answered `~5` differently (one -6,
                # one a CodegenError) for a construct that has one meaning.
                # `~` on a STRING is refused above, before this: the refusal is
                # about the operand, not the operator.
                self._emit_expr(expr.operand)
                self.asm.emit(encode_mvn_xd_xn(0, 0))
                self._emit_trunc(self._ttype(expr.operand))
                return
            if M.is_ownership_transfer(expr):
                # `x^` — see formal/model.py: a compile-time-only marker, so
                # the value flows straight through on every formal path.
                self._emit_expr(expr.operand)
                return
            raise CodegenError(
                f"unsupported unary operator {expr.op!r} on the formal "
                f"arm64 path")

        if isinstance(expr, F.BinaryOp):
            self._emit_binop(expr)
            return

        if isinstance(expr, F.CompareChain):
            self._emit_compare_chain(expr)
            return

        if isinstance(expr, F.Comprehension):
            self._emit_comprehension(expr)
            return

        if isinstance(expr, F.SliceExpr):
            self._emit_slice(expr)
            return

        if isinstance(expr, F.FloatLiteral):
            # The literal's IEEE BINARY64 PATTERN, as an ordinary 64-bit
            # immediate.  It used to be `int(expr.value)` — truncation toward
            # zero, which is what a C cast does and which is exactly wrong here:
            # `1.5` became the integer 1 and `2.25` became 2, so `printf("%f",
            # 1.5)` printed `1.000000` and `1.5 + 2.25` was `ADD` of 1 and 2.
            # `model.float_literal_bits` is the one reader of a literal's bits,
            # and `_emit_mov_imm`'s MOVZ/MOVK chain is what carries a full 64-bit
            # pattern, so nothing about a double needs storage this path lacks.
            self._emit_mov_imm("X0", M.float_literal_bits(expr.value))
            return

        if isinstance(expr, F.SetExpr):
            # Formal has no set runtime — lower as a list blob (membership
            # / iteration are the only uses seen on this path). A set's
            # elements are DISTINCT in CPython, and the elements whose word is
            # known at compile time are deduplicated here so the count word and
            # the walk agree with it; see `model.set_literal_distinct_elements`.
            kept, dropped = M.set_literal_distinct_elements(expr.elements)
            if kept is not None:
                self._emit_deduped_set(expr, kept, dropped)
                return
            self._emit_set_literal(expr)
            return

        if isinstance(expr, F.CallExpr):
            self._emit_call(expr)
            return

        if isinstance(expr, F.TernaryExpr):
            # x = a if c else b. With nothing observable in c/a/b this is one
            # CSEL instead of a branch: both arms are computed, one is chosen.
            # That is the whole point of the instruction, and it is also why
            # the arms must be pure — see _is_pure_expr.
            if (self._is_pure_expr(expr.condition)
                    and self._is_pure_expr(expr.then_val)
                    and self._is_pure_expr(expr.else_val)):
                self._emit_csel_ternary(expr)
                return
            # Otherwise: same branch shape as if/else, both arms leave their
            # value in X0, join at end.
            self._if_counter += 1
            tid = self._if_counter
            fn = self.func_name
            else_label = f"{fn}_tern{tid}_else"
            end_label = f"{fn}_tern{tid}_end"
            if not self._emit_branch_unless(expr.condition, else_label):
                self._emit_truthy_word(expr.condition)
                self.asm.emit(encode_cmp_xn_imm(0, 0))
                self._record_cond_branch()
                self.asm.emit(encode_cbz_xn(0, 0))
                self.asm.emit_label_rel(else_label, here_offset=-4)
            self._emit_expr(expr.then_val)
            self._emit_b_to(end_label)
            self.asm.label(else_label)
            self._emit_expr(expr.else_val)
            self.asm.label(end_label)
            return

        if isinstance(expr, F.MemberExpr):
            # `DType.<member>` is a VALUE naming a type — `dtype == DType.int32`
            # is how `std/testing/prop/random.mojo:304` asks a question — and
            # the value is the member's tag, the same word the bare `Int32` is.
            # Asked BEFORE the member path below, which would read the slot key
            # `DType.int32` and refuse it: this is a compile-time constant, not
            # a field of anything.
            tag = M.type_value_tag(expr)
            if tag is not None:
                self._emit_mov_imm("X0", tag)
                return
            if M.is_dtype_member_access(expr):
                # `DType.float8_e4m3fn` and its siblings: a real Mojo type whose
                # NAME is in no table on this path, so there is no tag to
                # compute. Refused by name here, because the arm below would
                # read the slot key `DType.<member>` and report a missing FIELD.
                raise CodegenError(M.dtype_member_refusal("DType", expr.member))
            if self._expr_str_kind(expr.obj) == M.TEMPLATE_KIND:
                # A Template FIELD (`t.strings`, `t.interpolations[i].value`
                # reaches here one hop at a time): the value is built, its
                # fields have no blob to convert into yet — refused by name
                # rather than read out of the struct as a frame slot, which
                # would answer with an array pointer. x86-64's twin asks
                # the same kind question at the same place.
                raise CodegenError(M.template_member_refusal(expr))

            # Handle enum variant access: EnumType.VariantName
            # Check if the base is an IdentExpr (type name) and that type is an enum
            if isinstance(expr.obj, F.IdentExpr):
                enum_name = expr.obj.name
                variant_name = expr.member
                if M.struct_is_enum(self._structs, enum_name):
                    enum_struct = self._structs.get(enum_name)
                    if enum_struct:
                        for const_name, const_default in M.struct_class_constants(enum_struct):
                            if const_name == variant_name:
                                # Emit the variant tag as an immediate integer
                                tag_value = M.class_constant_word(variant_name, const_default, ())[1]
                                if isinstance(tag_value, int):
                                    self._emit_mov_imm("X0", tag_value)
                                    return
            
            key = _member_slot_key(expr)
            if key is not None:
                # A chain DEEPER than a frame slot reaching a VALUE position is
                # the one shape the frame layout cannot answer, and it must not
                # fall through to `_load_var`: a name that is in no register
                # home and no spill slot reads X19, so `h.f.g` would quietly
                # become "whatever that scratch register holds" — a wrong answer
                # with no failure anywhere. `formal/build.py` refuses it in the
                # same shape, and this is the second line of that refusal: the
                # build pass is a whole-module judgement and this one is
                # per-emission, so a construct that reached here by some route
                # the build pass does not model is still stopped rather than
                # read. A `h.f.m(...)` CALL does not come through here — the
                # call path reads `h.f` as a value receiver and dispatches on
                # the method — so what is refused here is a genuine field of a
                # field.
                root = key.split(".", 1)[0]
                if "." in key and key not in self._frame_slots \
                        and key not in self._frame_nested_slots \
                        and root in self._frame_holders:
                    raise CodegenError(
                        f"{key} reads a field of a field through the receiver "
                        f"{root} and reached a value position, where a frame "
                        f"slot has no second layout to offer: the word in the "
                        f"slot is a value, and this path will not read a word "
                        f"as though it were a struct's storage")
                self._load_var(key, 0)
                return
            # A field read off a call that RETURNS A FRAME: `fwd(r).a`,
            # `r.give().x`.  The base is the block this function reserved for
            # that call's result, so the field is one load at `base + 8*slot`
            # — the same access a named holder gets, with the address arriving
            # from the call rather than from a register.  Without this branch
            # it fell into the "no object model, the field reads as 0" path
            # below, which is a plausible number and not the program's.
            if isinstance(expr.obj, F.CallExpr):
                site = self._ret_frame_sites.get(id(expr.obj))
                if site is not None:
                    st = site[0]
                    slot = M.struct_frame_slot(st, expr.member)
                    if slot is None:
                        raise CodegenError(
                            f"{M.spelled(expr)} reads {expr.member!r} out of a "
                            f"{st.name} this call returns, and that struct's "
                            f"{M.struct_field_summary(st)} has no such field: "
                            f"this path has no way to know which word that is, "
                            f"and reading the wrong one is a wrong answer "
                            f"rather than a failure")
                    self._emit_expr(expr.obj)
                    self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 8 * slot))
                    return
                # …and the same read off a POINTER's `.value()`, which is the
                # other way a frame arrives without a block to copy it into: the
                # address is the pointer's own word, so the field is one load at
                # `[X0, #8*slot]` straight after the receiver is evaluated.  The
                # arm above cannot serve this shape — it reserves and copies,
                # and there is nothing to copy, because the frame belongs to
                # whoever owns the memory the pointer names.
                #
                # `model.pointer_frame_expression`, which is the same decision
                # the holder tables and `_frame_return_status` are built from,
                # so the two spellings of `q.b` cannot disagree about what `q`
                # is.
                st, _why = M.pointer_frame_expression(
                    self._cur_fn, expr.obj, self._structs, self._structs)
                if st is not None:
                    slot = M.struct_frame_slot(st, expr.member)
                    if slot is None:
                        raise CodegenError(M.pointer_frame_member_refusal(
                            expr, st))
                    self._emit_expr(expr.obj)
                    self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 8 * slot))
                    return
            # A member read through a base this image cannot classify: REFUSED,
            # not answered with the word 0.  This used to evaluate the base for
            # its side effects and `mov x0, #0`, which is a plausible-looking
            # number and not the program's: `(7).foo` and `C.A.value` both
            # printed 0, `g().x` printed 0 where the source says the field's
            # value, and `a[0].foo` printed 0 — none of which is an error
            # anywhere, because CPython raises `AttributeError` for the first
            # two and the other two are real Python that reads a real field.
            # x86-64's arm at this same shape has refused with
            # `model.field_access_refusal` since, so the source built on one
            # architecture and was refused on the other from the same line;
            # these are the shared model's words, so both arches now print the
            # same thing.
            #
            # **The literal case is refused EARLIER**, by
            # `build.refuse_member_reads_through_a_literal_base`, with a message
            # that says what a literal is rather than what this path cannot
            # classify — so this arm is the second line, for a construct that
            # reached the emitter by a route the build pass does not model.
            #
            # The base is EMITTED first, for the reason the store arm above
            # gives and `model.member_access_refusal` argues: a base that is
            # itself unanswerable refuses with ITS message, which is the more
            # specific of the two (`p.value().b` is a pointer-width question,
            # not a field-layout one).
            self._emit_expr(M.member_base_node(expr))
            raise CodegenError(M.member_access_refusal(
                expr, self.func_name, self._frame_holders))

        if isinstance(expr, (F.ListExpr, F.TupleExpr)):
            # TupleExpr and ListExpr have identical `elements` shape and
            # one blob layout — same stack-allocated [count][e0..en-1]
            # emitter, not a parallel implementation.
            self._emit_list(expr)
            return

        if isinstance(expr, F.DictExpr):
            self._emit_dict(expr)
            return

        if isinstance(expr, F.SubscriptExpr):
            self._emit_subscript(expr)
            return

        if isinstance(expr, F.AwaitExpr):
            # No event loop: await e ≡ e.
            self._emit_expr(expr.value)
            return

        if isinstance(expr, F.YieldExpr):
            # Generator lowered as a plain function: yield e leaves e in X0
            # (the "send" result is not modeled — compile-only).
            if expr.value is not None:
                self._emit_expr(expr.value)
            else:
                self.asm.emit(encode_movz_wd_imm(0, 0))
            return

        if isinstance(expr, F.WalrusExpr):
            self._emit_expr(expr.value)
            self._store_var(expr.name, 0)
            self._note_binding(expr.name, expr.value)
            return

        if isinstance(expr, F.LambdaExpr):
            # Lifted by build._lift_lambdas for call/assign sites; a
            # residual bare lambda (argument position) materializes as the
            # address of its lifted symbol when registered, else 0.
            lam_name = getattr(expr, "_lifted_name", None)
            if lam_name and lam_name in self._functions:
                lam_func = self._functions[lam_name]
                capture_names = getattr(lam_func, "_capture_names", [])
                if capture_names:
                    # Capturing lambda: create closure struct [code_ptr, env_ptr]
                    self._emit_closure_creation(lam_name, expr)
                    return
                else:
                    # Non-capturing lambda: just the function address
                    self.asm.emit_adrp_add(0, lam_name)
                    return
            self.asm.emit(encode_movz_wd_imm(0, 0))
            return

        if isinstance(expr, F.DottedLiteral):
            # DottedLiteral: .VariantName - an enum variant reference without
            # the owning type. The formal backend has no type context to resolve
            # these at emission time. CPython resolves them against the expected
            # type in the surrounding context (assignment, match, etc.).
            raise CodegenError(
                f"unsupported expression DottedLiteral on the formal "
                f"arm64 path: dot-relative enum variant '{expr.path}' requires "
                f"type context to resolve. Use the fully qualified name "
                f"(e.g., EnumName.{expr.path}) or a type annotation.")

        raise CodegenError(
            f"unsupported expression {type(expr).__name__} on the formal "
            f"arm64 path")

    def _intern_string(self, s) -> str:
        """Return a stable data label for `s`, emitting bytes on first use.

        `s` is a `StringLiteral` node or a plain string. The node form is what
        carries `is_raw`, which is why it is accepted rather than only
        `node.value`: `r"a\\nb"` and `"a\\nb"` are the same four characters
        once `_strip_string_prefix_and_quotes` has done its work, so a decoder
        handed only the body cannot tell them apart and would decode the raw one
        as well. A plain string is already-decoded text — a fold, a manifest
        value, `GlobalDataImage.string_cells`, a comptime read — and is taken at
        face value.

        THE decode point for a string literal on this backend, and it is here
        rather than at the call sites because every byte of every string on this
        path goes through this one function — and because this path is the one
        engine in the repository that does NOT hand the literal's text to a C
        compiler, which is where `fire_compiler.py` leaves escapes decoded-by-
        proxy. `fire_compiler.decoded_literal` is the tree's one reader of that
        question (the interpreter and the x86-64 backend delegate to the same
        one); without it `len("a\\nb")` was 4 on a formal image and the printed
        bytes carried a literal backslash, on both architectures, while
        `fire.py run` and `fire.py build` both printed a real newline. See
        `fire_compiler.decode_c_escapes` and, for the measurement,
        `FORMAL_string_literal_escape_is_not_decoded` — deleted, since
        that is fixed.

        Decoding BEFORE the intern lookup is what makes interning by content
        right: two literals differing only in escape spelling (`"\\t"` and a
        spelled tab) now get the same key, which is what `==` on a string
        address already assumes.
        """
        s = F.decoded_literal(s)
        if s in self._str_intern:
            return self._str_intern[s]
        label = f"str_{self._str_counter}"
        self._str_counter += 1
        self._strings.append((label, s.encode() + b"\x00"))
        self._str_intern[s] = label
        return label

    def _scan_value_kinds(self, fn) -> M.ValueKinds:
        """What every local of `fn` holds, from its source alone.

        The decision is model.ValueKinds' (it has to come out the same on both
        backends); this only supplies the hooks that are this backend's:
        the annotation vocabularies from formal.type_vocab, a callee's kind from its
        declared return type or its return statements, the local-slot key for a
        field chain, and — since a field's DECLARED type is a fact about the
        struct rather than about this function — `_declared_kind` below."""
        return self._vkinds_for(fn.name, fn, frozenset())

    def _vkinds_for(self, name, fn, stack) -> M.ValueKinds:
        """A ValueKinds for `fn`, memoized across the whole module.

        `_functions` is fixed for a compile, so the answer for a callee does not
        change between call sites and is worth keeping; the `stack` is what
        stops `def a(): return b()` / `def b(): return a()` from recursing
        forever (a cycle is a word, like every other undecidable answer)."""
        if name in self._vkinds_cache:
            return self._vkinds_cache[name]
        vk = M.ValueKinds(
            fn,
            int_names=TYPE_NAMES,
            string_names=STRING_TYPE_NAMES,
            float_names=FLOAT_TYPE_NAMES,
            bool_names=BOOL_TYPE_NAMES,
            func_kind=lambda callee: self._callee_kind(callee, stack | {name}),
            slot_key=_member_slot_key,
            declared_kind=self._declared_kind_for(name),
            declared_is_dict=self._declared_is_dict_for(name),
ctor_field_value=self._ctor_field_value_for(name),
            callee_is_dict=lambda callee: self._callee_is_dict(
                callee, stack | {name}),
            callee_is_bool=lambda callee: self._callee_is_bool(
                callee, stack | {name}),
            callee_returns_value=self._callee_returns_value,
            callee_returns_none=self._callee_returns_none,
            callee_returned_parameter=self._callee_returned_parameter,
            dict_names=DICT_TYPE_NAMES,
            deref_kind=lambda e: M.pointer_deref_kind(
                fn, e, self._structs, self._functions),
            functions=self._functions,
            param_kind=self._param_kinds.for_function(name))
        self._vkinds_cache[name] = vk
        return vk

    def _pointee_kind_for(self, fn):
        """`pointee_kind` bound to `fn`, for `ValueKinds`.

        The seventh hook, and the one that lets a pointee's KIND flow into a
        dereference: `Int(p.value())` over a `Pointer[Float64]` is `FCVTZS` and
        `printf("%d", p.value())` is refused by name, rather than both treating
        the loaded word as an integer.  The decision is `model.pointee_kind_of`'s
        so x86-64 cannot answer it differently; this binds the two tables it
        reads (`self._structs`/`self._functions`, fixed for the compile) and the
        annotation vocabularies, and a `None` from it leaves every existing
        decision exactly where it was.  The tables are BOUND for the reason
        `_declared_kind_for`'s comment gives: `_vkinds_cache` outlives the
        function that was emitting when the hook was built.
        """
        structs = self._structs
        fdefs = self._functions

        def kind_of_deref(expr):
            return M.pointee_kind_of(fn, expr, structs, fdefs,
                                     int_names=TYPE_NAMES,
                                     string_names=STRING_TYPE_NAMES,
                                     float_names=FLOAT_TYPE_NAMES)
        return kind_of_deref

    def _declared_kind_for(self, fn_name):
        """`_declared_kind` bound to the function `fn_name`, for `ValueKinds`.

        Three shapes, and the third is the one that needed measuring.  A METHOD
        of a struct: `self.<field>` is that struct's field and `self` itself is
        the struct's only word when the struct has one field, so both are
        decided by `model.method_owner_struct` finding the owner from the
        lifted name.  A FRAME SLOT: `h.<field>` is a load at `base + 8k` out of
        a frame whose layout `formal/build.py` settled, so the holder's
        candidate structs are the declaration, and the agree-or-refuse in
        `model.frame_slot_field_kind` is what says they agree.

        The third shape is the CONSTRUCTOR of a one-word struct bound to a
        local: `r = B()` produces B's only word, so `len(r)` is the same
        question as `len(self.<f>)` asked one level out.  All three were
        answered "a word, therefore an integer" before this hook existed, so
        `var t = self.xs; len(t)` refused with "an integer has no length"
        about a list — a refusal whose reason is false, and one that sends the
        reader after an annotation which is already on the declaration line.
        A `None` from the struct table leaves the old default in place, so
        nothing that used to decide still decides differently.
        """
        owner = M.method_owner_struct(self._structs, fn_name)
        # BOUND, not read off `self` at query time: `_vkinds_cache` is keyed by
        # name and lives for the whole compile, so a closure that reached back
        # into `self._frame_candidates` would answer about whichever function
        # happened to be emitting when it was asked. The table is per function
        # and is fixed before `_scan_value_kinds` runs (see `_emit_function`).
        frame_candidates = dict(self._frame_candidates)
        fdefs = dict(self._functions)
        structs = self._structs

        def kind_of_slot(expr):
            if isinstance(expr, F.IdentExpr):
                name = expr.name
                if owner is not None and name in M.struct_receivers(owner):
                    return M.one_word_receiver_kind(
                        owner, TYPE_NAMES, STRING_TYPE_NAMES, structs,
                        DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES)
                cands = frame_candidates.get(name)
                if cands:
                    return M.one_word_receiver_kind(
                        cands[0], TYPE_NAMES, STRING_TYPE_NAMES, structs,
                        DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES)
                # LAST, and only for a PARAMETER of the function this table was
                # built for: the receiver and the frame slot are decided by the
                # BINDING above, and what is left is a name whose own signature
                # may say what it holds.  `len(keys)` where `keys: List[T]` is
                # refused without this while `keys[0]` in the same body lowers,
                # and two readers of one word that consult different evidence is
                # how a mismatch turns into a wrong answer rather than a
                # refusal.  `model.declared_param_kind`'s docstring says why the
                # scope is this narrow and why it is asked last.
                return M.declared_param_kind(
                    fdefs.get(fn_name), name, TYPE_NAMES, STRING_TYPE_NAMES,
                    DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES)
            if isinstance(expr, F.MemberExpr):
                # ONE level only.  `a.b.c` is a load of a load and the outer
                # field's declared type is the type of the WORD, not of
                # whatever that word points at, so a chain says nothing here.
                if not isinstance(expr.obj, F.IdentExpr):
                    return None
                root = expr.obj.name
                if owner is not None and root in M.struct_receivers(owner):
                    cands = [owner]
                else:
                    cands = frame_candidates.get(root)
                if not cands:
                    return None
                return M.frame_slot_field_kind(
                    cands, expr.member, TYPE_NAMES, STRING_TYPE_NAMES,
                    structs, DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES)
            if isinstance(expr, F.CallExpr) and isinstance(expr.func,
                                                            F.IdentExpr):
                return M.one_word_receiver_kind(
                    structs.get(expr.func.name), TYPE_NAMES,
                    STRING_TYPE_NAMES, structs, DTYPE_TYPE_NAMES,
                    FLOAT_TYPE_NAMES)
            return None

        return kind_of_slot

    def _declared_is_dict_for(self, fn_name):
        """`declared_is_dict` bound to the function `fn_name`, for `ValueKinds`.

        The dict-ness twin of `_declared_kind_for`, over the same three shapes
        and the same `model.method_owner_struct` lookup, because the question
        "which struct's field is `self.seen`" must have one answer in this
        emitter: `self` is the receiver of `fn_name`'s method, and the frame-slot
        tables have already settled which candidates a local holder has.

        `None` — "this path cannot say" — is the answer for every other case,
        and it is what leaves the emitter's dict dispatch exactly where it was:
        an unannotated field, a field two candidates disagree about, and a base
        that is not a frame slot all read None, and `is_dict_value`'s binding
        evidence still wins where both exist."""
        owner = M.method_owner_struct(self._structs, fn_name)
        frame_candidates = dict(self._frame_candidates)
        structs = self._structs

        def slot_candidates(expr):
            """The structs whose FIELD `expr.member` is, or None."""
            if not isinstance(expr, F.MemberExpr) \
                    or not isinstance(expr.obj, F.IdentExpr):
                return None
            root = expr.obj.name
            if owner is not None and root in M.struct_receivers(owner):
                return [owner]
            return frame_candidates.get(root)

        return lambda expr: M.frame_slot_field_is_dict(
            slot_candidates(expr), getattr(expr, "member", None),
            DICT_TYPE_NAMES, structs)

    def _ctor_field_value_for(self, fn_name):
        """`ctor_field_value` bound to `fn_name`, for `ValueKinds`.

        The hook that answers "what did the construction put in this field",
        and the whole of it is `model.struct_ctor_field_value` asked with THIS
        UNIT'S struct table. That table is the only reason a hook exists at all:
        `ValueKinds` reads one function's source and has no way to know that
        `Point` is a struct, what its `__init__` stores, or which of its methods
        write a field — and a backend that asked those questions itself would be
        a second implementation of `init_body_stores`, which is the one function
        the emitters build a construction from.

        Three gates, and each is a refusal rather than a guess:

          * the callee must be a struct THIS unit declares. A struct of another
            module has no `__init__` here to read, and a name that is a
            function rather than a type is not a construction at all.
          * it must be a FRAMED struct (more than one field). A one-word
            struct's receiver IS its field, which `_declared_kind_for` answers
            from the declaration, and this hook must not be a second opinion
            about the same word.
          * no OTHER method may write the field
            (`struct_field_written_outside_init`). The kind is about the slot,
            and a setter that ran between the construction and the read makes
            the constructor's argument a statement about the past.

        `fn_name` is accepted and unused, deliberately: the two `ValueKinds`
        hooks have the same signature because both are per-FUNCTION questions,
        and a hook that ignored the function it was asked about would be the
        kind of thing that looks right until two functions in one module
        disagree.
        """
        structs = self._structs

        def ctor_field_value(struct_name, call, field):
            st = structs.get(struct_name)
            if st is None:
                return None
            # No framed gate: a one-word struct's METHOD receiver is
            # answered by `_declared_kind_for` from the declaration, but
            # a plain LOCAL bound to a one-word construction has no
            # declaration answer -- its construction argument (read by
            # `struct_ctor_field_value`, unanimity enforced upstream in
            # `_constructed_field_kind`) is the only evidence, and the
            # framed-only gate left it artificially unclassified.
            if M.struct_field_written_outside_init(st, field):
                return None
            return M.struct_ctor_field_value(st, call, field, structs)

        return ctor_field_value

    def _slot_declared_annotation(self, expr):
        """`(annotation, kind)` a frame slot's field DECLARES, or None.

        The refusal half of `_declared_kind_for`: that one answers "what does
        this slot hold" and returns None when the VALUE is not established,
        which is the right answer for a lowering and the wrong one for a
        message — "the source does not say what this operand holds" is false
        about a field that says `var xs: List[Int]` two lines above.  So the
        annotation is reported separately, ungated by the value, and
        `model.len_refusal` decides what to do with it.  Same shapes and the
        same one-level limit as the kind hook; see there for why.

        The fourth shape is a bare NAME that IS a one-word struct's whole value:
        the receiver of a method of a single-field struct, and a local bound to
        such a struct's constructor.  `self.<field>` was rewritten to `self` by
        `_rewrite_self_fields` long before this runs, so without this arm the
        one-field list-backed struct — the shape 30 stdlib files are blocked on
        at `binary_heap.mojo` — is reported with no annotation at all, and the
        message is the "the source does not say" one that is false about
        `var _data: List[Self.T]`.
        """
        owner = M.method_owner_struct(
            self._structs, getattr(self._cur_fn, "name", None))
        if isinstance(expr, F.IdentExpr):
            if owner is not None and expr.name in M.struct_receivers(owner):
                return self._one_word_slot_ann([owner])
            cands = self._frame_candidates.get(expr.name)
            if cands:
                return self._one_word_slot_ann(list(cands))
            # A LOCAL bound to a one-word struct's constructor: `r = B()`, so
            # the name IS the struct's one field.  Found by walking the
            # function's own bindings rather than by guessing from the name —
            # the same walk and the same rule as `_one_word_field_map` in
            # formal/build.py, and it has to agree with it, because that is
            # what turned `r.<field>` into `r` in the first place.
            bound = None
            for node in M.iter_nodes(getattr(self._cur_fn, "body", None)):
                target = value = None
                if isinstance(node, F.VarDecl):
                    target, value = node.name, node.value
                elif isinstance(node, F.AssignStmt) and isinstance(
                        node.target, F.IdentExpr):
                    target, value = node.target.name, node.value
                if (target == expr.name and isinstance(value, F.CallExpr)
                        and isinstance(value.func, F.IdentExpr)):
                    bound = self._structs.get(value.func.name)
            return self._one_word_slot_ann([bound] if bound else None)
        if not isinstance(expr, F.MemberExpr) \
                or not isinstance(expr.obj, F.IdentExpr):
            return None
        root = expr.obj.name
        cands = [owner] if (owner is not None
                           and root in M.struct_receivers(owner)) \
            else self._frame_candidates.get(root)
        if not cands:
            return None
        ann = M.frame_slot_declared_annotation(cands, expr.member,
                                                self._structs)
        if ann is None:
            return None
        return self._slot_ann_pair(ann)

    def _optional_receiver_annotation(self, expr):
        """The `Optional[...]` annotation a method RECEIVER is declared with.

        The one reader of "is this receiver an `Optional`, and of what", and it
        is a reader of the DECLARED TYPE rather than of the value for the reason
        `formal/model.py`'s `optional_none_word` is a table about payload types:
        the word an `Optional` is empty at is a fact about `T`, and nothing
        about the word itself says which `T` it is.  `Some(2)` is the same word
        whether `T` is a `Bool` (where `2` is out of domain and so is the empty
        word) or an `Int8` (where `2` is a perfectly good payload and the empty
        word is 256).

        Four sources, in the order that puts the strongest evidence first, and
        they are the same four `formal/model.py`'s `param_annotation` and
        `frame_slot_declared_annotation` already read elsewhere in this file:
        a receiver name (`self.step` → the owner's field declaration), a
        PARAMETER's annotation, a LOCAL's own `var`, and a FRAME SLOT's field.
        A receiver that is none of those gets None, and every caller turns that
        into a refusal — which is the direction this has to fail in, because the
        alternative is answering an `Optional` question about a word whose type
        nothing stated.
        """
        owner = M.method_owner_struct(
            self._structs, getattr(self._cur_fn, "name", None))
        if isinstance(expr, F.IdentExpr):
            ann = M.param_annotation(self._cur_fn, expr.name)
            if ann is None:
                ann = getattr(self._cur_fn, M.OPTIONAL_RECEIVER_TYPES,
                              {}).get(expr.name)
            if ann is None:
                ann = M.optional_local_declared_annotation(self._cur_fn,
                                                           expr.name)
            return ann
        if isinstance(expr, F.MemberExpr) and isinstance(expr.obj, F.IdentExpr):
            if owner is not None and expr.obj.name in M.struct_receivers(owner):
                return M.frame_slot_declared_annotation([owner], expr.member,
                                                        self._structs)
            slot = self._slot_declared_annotation(expr)
            return slot[0] if slot else None
        return None

    def _emit_optional_unwrap(self, e, how: str, niche: int) -> None:
        """`recv.or_else(d)` / `recv.unsafe_value()` on an `Optional` receiver.

        Both lowerings are ONE-WORD operations on the value word, which is the
        whole reason this target answers them at all: `x == niche ? d : x` is a
        compare, a CSEL and nothing else, so `lib/ProofLib.lean` needs no new
        rule to verify it — it already models a compare against an immediate and
        a conditional register move.  See `formal/model.py`'s `Optional` section
        note for the representation itself and for the payload types that have
        no `niche` at all.

        The receiver is evaluated ONCE and both arms are evaluated (CSEL reads
        two registers at once, so a branch would need the default's size before
        it could be emitted).  That is not a behaviour change for `or_else`: its
        `default` is an ARGUMENT, and an argument is evaluated at the call site
        in this language and in the stdlib's own signature
        (`def or_else(self, default: Self.T) -> Self.T`).
        """
        recv = e.func.obj
        if how == M.OPTIONAL_UNWRAP_PAYLOAD:
            if e.args or e.kwargs:
                raise CodegenError(
                    f"{_dotted(e.func)}() takes no argument on the formal arm64 "
                    f"path (got {len(e.args) + len(e.kwargs)})")
            self._emit_expr(recv)
            return
        if len(e.args) != 1 or e.kwargs:
            raise CodegenError(
                f"{_dotted(e.func)}() takes exactly one argument on the formal "
                f"arm64 path — the default (got {len(e.args) + len(e.kwargs)})")
        # X0 = the word; it is the `then` arm of the select, so it goes on the
        # stack across the default's evaluation rather than in a register.
        self._emit_expr(recv)
        self.asm.emit(encode_stp_sp_pre(0, 31))
        self._emit_expr(e.args[0])
        self.asm.emit(encode_mov_zr_xn(1, 0))            # X1 = the default
        self.asm.emit(encode_ldp_sp_post(0, 31))        # X0 = the word
        self._emit_mov_imm("X2", niche)                 # X2 = the `None` word
        self.asm.emit(encode_cmp_xn_xm(0, 2))           # word - None
        # `ne`, so a word that is NOT the empty one keeps itself. Inverting this
        # is the `csel` mistake `_emit_csel_ternary`'s own note records, and it
        # would compile, run and answer with the other arm.
        self.asm.emit(encode_csel_xd_xm_cond(0, 0, 1, "ne"))

    def _one_word_slot_ann(self, cands):
        """`(annotation, kind)` for a struct that IS its one field, or None."""
        if not cands or M.struct_field_count(cands[0]) != 1:
            return None
        only = M.struct_sole_field_name(cands[0])
        if only is None:
            return None
        ann = M.frame_slot_declared_annotation(cands, only, self._structs)
        return self._slot_ann_pair(ann) if ann is not None else None

    def _slot_ann_pair(self, ann):
        """`(annotation, kind)`, with the kind UNGATED by the value.

        Ungated because `len_refusal` needs it to choose between the container
        row, the string row and the integer row, and the gate that suppressed
        the kind from the lowering decision is the reason the refusal is being
        reached at all.
        """
        if ann is None:
            return None
        return (ann, M.declared_type_kind(ann, TYPE_NAMES, STRING_TYPE_NAMES,
                                          self._structs,
                                          dtype_names=DTYPE_TYPE_NAMES,
                                          float_names=FLOAT_TYPE_NAMES))

    def _aliased_export(self, name: str):
        """The manifest export a bare callee reaches THROUGH an import alias.

        The forwarded table is passed because a package `__init__` is a NAMESPACE
        library with an empty export table, so the names it publishes are all in
        `forwarded` — which is what makes `from pkg import base as aliased`
        resolvable, and why this is asked of the same three tables in the same
        order as the DOTTED spelling (`model.dylib_aliased_export`).
        """
        return M.dylib_aliased_export(self._dylib_by_name,
                                      self._dylib_by_module, name,
                                      self._import_aliases,
                                      self._dylib_forwarded)

    def _extern_symbol(self, name: str) -> str:
        """The boundary symbol an unbound callee `name` is emitted against.

        The DECISION and the words are `model.dylib_extern_symbol`'s, shared
        with the x86-64 emitter: three spellings (a bare name from the flat
        map, a bare name bound by an import alias from the module the alias
        came from, and a dotted name from the library built for that module or
        from what it forwards), and a name that cannot be bound is refused by
        name here rather than emitted as a BL against a symbol nothing
        defines. This used to be a second copy of that rule, in two backends,
        which is two places for one language implementation to disagree about
        what a module call binds.
        """
        return M.dylib_extern_symbol(name, self._dylib_syms,
                                     self._dylib_by_name,
                                     self._dylib_by_module,
                                     self._dylib_forwarded,
                                     self._import_aliases)

    def _untyped_callee(self, name) -> bool:
        """Is `name` a MOJO function that does not say what it returns?

        The question `string_compare_word_refusal` needs and `ValueKinds` cannot
        answer: an unannotated call's result and an `-> int` call's result are
        both `INT_KIND` on this path, because a word is an integer, and the two
        are not the same thing — one of them may be a `char *`, and `f() == g()`
        on two of those compares two addresses.

        Two sources, because there are two kinds of Mojo callee, and the third
        kind is the one that must NOT be in this set:

          * a function of THIS image — the parser recorded its `return_type`,
            and `None` is the answer when the source has no `->`;
          * an export of a LINKED MODULE — its manifest signature carries the
            return type, and `reflect._c_signature` spells an unannotated
            function's as `void`, so `void` here is the same fact as `None`
            above. `dylib_export_return_kind` reads the `char *` case out of
            the same string, which is how a cross-image `-> str` classifies.
            An IMPORT ALIAS is that second kind under its local spelling, so
            it is asked about through `_aliased_export` — `dylib_export_lookup`
            reads the flat `{defining name: entry}` table and a call site
            spells the local name, which is exactly the lookup that misses;
          * and an UNBOUND EXTERN is NOT in this set at all. `memcmp(a, b, n)
            == 0` is in every `os` function on this path and is correct on
            every one of them; `getenv(name) == 0` is a NULL check. A C
            library function has no Mojo return annotation to be missing.
        """
        fn = self._functions.get(name)
        if fn is not None:
            return getattr(fn, "return_type", None) is None
        entry = M.dylib_export_lookup(self._dylib_by_name,
                                      self._dylib_by_module, name)
        if entry is None and "." not in name:
            entry = self._aliased_export(name)
        if entry is None:
            return False
        return M.signature_return_type(
            entry.get("signature") or "").strip() == "void"

    def _callee_returns_value(self, name, _seen=frozenset()):
        """Whether a call to the local function `name` produces a value at all.

        The seventh question `ValueKinds` asks about a callee, and the only one
        whose answer is not about a KIND: a function with no `return` produces
        nothing, CPython calls that `None`, and a value here is one 64-bit word,
        so the honest answer for such a call is "not a value this path can carry"
        rather than a kind.

        **The answer is the TRANSITIVE one.** `model.returnless_function_names`
        is the ONE reader, and it closes the question over bare-name
        `return <call>` chains, because `def f(a): return g(a)` with `g`
        return-less is the same `None` one hop out: reading the chain as a value
        is what let `print(f(1))` print a word nothing wrote. Its least fixed
        point is what keeps a cycle (two functions returning each other) reading
        as a value rather than as an unwritten word. The x86-64 backend asks the
        same reader, because two readings of "does this function return" is how
        the two machines come to disagree about a construct.

        The default for a name that is not a function of this unit is True, which
        is the safe direction: it leaves the caller with the answer it had, so a
        linked module's export (whose sources are not here to be read) changes
        nothing.
        """
        fn = self._functions.get(name)
        if fn is None:
            return True
        if self._returnless is None:
            self._returnless = M.returnless_function_names(
                self._functions.values())
        return name not in self._returnless

    def _callee_returns_none(self, name):
        """Whether EVERY path out of the local function `name` answers `None`.

        **Direction (b)'s question**, and the one `ValueKinds.is_none_value`
        asks a call before `print` (or a `printf`'s `%s`) renders it: a
        function that falls off its end, or whose every `return` is `None` or a
        call to one that answers `None`, is statically `None`, and the four
        characters are the only honest rendering this path has for it (a value
        here is one 64-bit word, and `None` is the absence of one).

        **The answer is the TRANSITIVE one, and the recursion lives in
        `model.function_returns_none_resolver`** — the same shape as
        `_callee_returns_value` above and for the same reason: `def h(a): return
        g(a)` with a return-less `g` is `None` one hop out, so a reader that
        stopped at the first function would print the word `g` never wrote.
        The resolver is built once over `self._functions` (the emitter's table)
        and its cycle/not-of-this-unit answers are the shared reader's, so
        arm64 and x86-64 cannot disagree about what a call to one function
        produces.
        """
        if self._returns_none is None:
            self._returns_none = M.function_returns_none_resolver(
                self._functions)
        return self._returns_none(name)

    def _callee_returned_parameter(self, name):
        """The positional index of a parameter `name` hands straight back.

        `model.returned_parameter_position` is the whole reader — every exit is
        a bare parameter name and they all name the same one — and this is the
        cache, because it walks the callee's body and every call site asks the
        same question about the same declaration. The answer is what lets
        `ValueKinds` carry a FOREIGN-BYTES argument through
        `def ident(s: String): return s`, which a declared `-> String` cannot
        say and whose loss was a wrong number on both architectures.

        `None` for a callee this image does not declare, which leaves the call
        result classified exactly as it was.
        """
        if name not in self._returned_parameter:
            fn = self._functions.get(name)
            self._returned_parameter[name] = (
                None if fn is None else M.returned_parameter_position(fn))
        return self._returned_parameter[name]

    def _callee_kind(self, name, stack):
        """What a call to the local function `name` produces, or None."""
        fn = self._functions.get(name)
        if fn is None or name in stack or len(stack) >= 3:
            if fn is not None:
                return M.INT_KIND
            # Not a function of this unit: it is a linked module's export, and
            # the manifest entry says what it returns. Without this the result
            # was unclassified, and `print(mod.name())` formatted a `char *` as
            # an integer — the pointer's own value, so the program printed
            # 4335747904 where it meant to print `darwin`.
            # The callee's OWN DECLARATION first, then the signature: one
            # word of C cannot say `-> List[Int]` from `-> Int`, and
            # `model.imported_callee_kind` is the one place that decides which
            # of the two answers a container return type gets. A library
            # shipped without its sources has no declaration, and the same
            # call then answers exactly what it answered before.
            return M.imported_callee_kind(
                M.dylib_callee_export(self._dylib_by_name,
                                      self._dylib_by_module,
                                      self._dylib_forwarded,
                                      self._import_aliases, name),
                M.callee_declaration(
                    {}, self._dylib_by_name, self._dylib_by_module,
                    self._dylib_forwarded, self._import_aliases,
                    self._extern_decls, name),
                int_names=TYPE_NAMES, string_names=STRING_TYPE_NAMES)
        vk = self._vkinds_for(name, fn, stack)
        ann = getattr(fn, "return_type", None)
        if ann in STRING_TYPE_NAMES:
            return M.STR_KIND
        if ann in TYPE_NAMES:
            return M.INT_KIND
        # Check if this function returns a heap container
        if getattr(fn, "_returns_heap", False):
            return M.HEAP_KIND
        return vk.return_kind

    def _callee_is_dict(self, name, stack):
        """Whether a call to this unit's function `name` produces a DICT, or
        None when the source does not say.

        `_callee_kind`'s evidence read on the other axis. That one answers what
        KIND a call result is, and on this path a dict and a list are one word
        pointing at a blob with the same 8-byte count header — so `return_kind`
        says "a blob" for both and `d["a"]` on the result of either took the
        sequence subscript. The two questions need two pieces of evidence, and
        this one is assembled from the same two: the callee's DECLARED return
        type first (`-> Dict[String, Int]` says it outright), then its RETURN
        STATEMENTS by unanimous agreement (`def mk(): … return d` states a dict
        without annotating anything).

        The stack and the memo are `_callee_kind`'s, deliberately: a
        `def a(): return b()` / `def b(): return a()` cycle is a word here and
        must be a word here too.
        """
        fn = self._functions.get(name)
        if fn is None or name in stack or len(stack) >= 3:
            return None
        if M.declared_type_is_dict(getattr(fn, "return_type", None),
                                   DICT_TYPE_NAMES):
            return True
        return self._vkinds_for(name, fn, stack).return_is_dict

    def _callee_is_bool(self, name, stack):
        """Whether a call to this unit's function `name` produces a BOOL.

        `_callee_is_dict`'s twin on the bool axis, and it is the same method for
        the same reason: a `Bool` result is `INT_KIND` here (a word holding 0 or
        1), so the KIND cannot say it, and what is observable about it is that
        CPython prints `True`/`False` where `is_number_kind` says `%lld` — so
        `b = flag(); print(b)` printed `1` where CPython prints `True`, on both
        architectures.

        Only the DECLARED return type is read, where `_callee_is_dict` also
        consults the RETURN STATEMENTS: `return_is_bool` would be a third
        `return_*` axis on `ValueKinds` for a second spelling of the same fact,
        and the declared type is what `_print_operand_is_bool` reads for the
        same question at the same call site. A callee that returns `True`
        without saying `-> Bool` claims nothing, which is the conservative
        direction and leaves `print` with the number it printed.

        The stack is `_callee_kind`'s, for the reason `_callee_is_dict`'s is: a
        `def a(): return b()` / `def b(): return a()` cycle must stop rather
        than recurse.
        """
        fn = self._functions.get(name)
        if fn is None or name in stack or len(stack) >= 3:
            return None
        if M.annotation_is_bool(getattr(fn, "return_type", None),
                                BOOL_TYPE_NAMES):
            return True
        return None

    def _scan_list_caps(self, fn, vkinds: M.ValueKinds):
        """({ListExpr node: slots}, {name: slots}) for `fn`'s appendable lists.

        A list blob is `[count:i64][elem0]…` carved out of the frame, so
        `xs.append(v)` needs room the literal's own element count does not
        promise — `xs = []` plus one append is the commonest shape there is and
        starts with nothing. The number of `append` call sites on a name in
        this function MULTIPLIED BY how many times each site can run is a sound
        compile-time bound, and the store is bounds-checked against it at run
        time. Counting SITES alone was the bug: `for i in range(70):
        s.append(x)` has one site and seventy appends, so it stopped with
        nothing printed at the second append on BOTH architectures
        (measured). `model.
        walk_stmt_trips` supplies the multiplier, and a site in a loop without
        a compile-time iteration count keeps the one-per-site bound it always
        had — the run-time guard (`model.list_append_overflow_message`) answers
        for that, which is what it is for.

        Two maps because the two ends of the operation are different places:
        `_emit_list` allocates, and it has only the literal NODE (an expression
        carries no name); `_emit_list_append` stores, and it has only the
        receiver's NAME. Both must agree on the number, and they are computed
        from one pass so they cannot. A name bound to more than one literal
        takes the smallest of their capacities, so the bound holds whichever
        blob is live."""
        appends: dict = {}
        trips_by_id = {id(node): trips for node, trips in M.walk_stmt_trips(
            getattr(fn, "body", None) or [], self._stmt_loop_trips)}
        for node, recv, method, _args in _walk_value_methods(fn):
            if method not in ("append", "add") \
                    or not isinstance(recv, F.IdentExpr):
                continue
            # `or 1`, not a refusal: a site inside a loop with no compile-time
            # iteration count keeps the one-per-site bound it always had, and
            # the run-time guard answers for it. See `_blob_site_growth` for
            # why an unbounded loop is not made into a build failure.
            trips = trips_by_id.get(id(node), 1) or 1
            appends[recv.name] = appends.get(recv.name, 0) + trips
        by_node: dict = {}
        by_name: dict = {}
        for name, count in appends.items():
            # A list the function appends to must also BE a list: if the name
            # is bound to something else anywhere, the capacity would be a
            # promise about the wrong blob, so the entry is dropped and the
            # append site refuses instead.
            if not M.is_list_kind(vkinds.name_kind(name)):
                continue
            literals = M.blob_nodes_bound_to(fn, name)
            if not literals:
                continue
            # `blob_reserved_slots`, not `len(lit.elements)`: a literal with a
            # `*` operand builds its blob by appending and occupies the cap it
            # reserved, so counting the `*` as ONE element made
            # `xs = [*a]; xs.append(3)` overflow the guard with `a` of length 2.
            # It is also the reader that answers for a CONSTRUCTOR node
            # (`bytearray()` occupies 0 slots and `bytearray(3)` occupies 3),
            # which is what makes a constructor-built blob appendable. One
            # rule, in the model, read by both backends.
            base = min(M.blob_reserved_slots(lit) for lit in literals)
            want = base + count
            for literal in literals:
                prev = by_node.get(id(literal))
                by_node[id(literal)] = want if prev is None else min(prev, want)
            by_name[name] = (base, count)
        return by_node, by_name

    def _note_global_kinds(self, fn) -> None:
        """Mark the module globals `fn` mentions, from their SLOTS.

        The counterpart of `_note_binding` for a name this function does not
        bind. A local gets its kind from the assignment it is bound by; a module
        global has no assignment in the function at all, so without this its
        kind is whatever a bare word defaults to — an integer — and the two
        things that ask go wrong in opposite directions:

          * `D["a"]` on a dict global was emitted as a SEQUENCE subscript, so
            the key's interned address became an element offset and the image
            exited 1 on the bounds check (measured, both architectures);
          * `print(NAME)` on a string global rendered the address as a decimal
            (measured) — see `model.global_slot_is_string`.

        Only marks what the SLOT says, and a name with no slot was refused by
        name long before here, so this cannot invent a kind."""
        for node in M.iter_nodes(getattr(fn, "body", None) or []):
            if not isinstance(node, F.IdentExpr):
                continue
            if M.global_slot_is_dict(node.name):
                self._dict_vars.add(node.name)
            elif M.global_slot_is_string(node.name):
                self._string_vars.add(node.name)

    def _note_binding(self, name: str, value) -> None:
        """Track whether `name` holds a string pointer or a dict pair-blob.

        Mutually exclusive marks: DictExpr RHS → dict var; StringLiteral
        (or alias of a known string) → string var; anything else clears
        both. Enables subscript dispatch (byte / key-lookup / list index).

        The descriptor mark is SEPARATE and not mutually exclusive, because it
        answers a different question: a descriptor is an int, so a name bound
        to one is also correctly an int, and clearing the string/dict marks for
        it is right. What it must not be is silently treated as an arbitrary
        int by `_emit_value_method`, which is what `model.VALUE_METHOD_RECEIVERS`
        is for."""
        if M.is_open_call(value):
            # `f = open(p, "w")` — the one binding that makes a word a
            # descriptor. Checked first because `open` is an ordinary call and
            # would otherwise fall to the clearing `else` below.
            self._fd_vars.add(name)
        elif isinstance(value, F.IdentExpr) and value.name in self._fd_vars:
            # An alias keeps it: `g = f`. Anything else below clears it.
            self._fd_vars.add(name)
        else:
            self._fd_vars.discard(name)
        # The CONVERSION mark, beside the descriptor one and for the same
        # reason: a name bound to a `.conversion` read holds its `char *`
        # text, which classifies as a string — but the None-sensitive
        # questions must refuse for it as they refuse for the direct read,
        # and nothing else in the word says where the text came from. An
        # alias of a marked name keeps the mark; anything else clears it.
        if self._is_template_conversion_read(value):
            self._conversion_vars.add(name)
        elif isinstance(value, F.IdentExpr) \
                and value.name in self._conversion_vars:
            self._conversion_vars.add(name)
        else:
            self._conversion_vars.discard(name)
        # `M.is_dict_expr` is the shared spelling of this rule (a dict
        # literal OR a dict comprehension); it used to be written out here
        # and in x86_64_codegen separately, and x86-64's copy was missing
        # the comprehension half.
        if M.is_dict_expr(value):
            self._dict_vars.add(name)
            self._string_vars.discard(name)
        elif isinstance(value, F.CallExpr) and self._callee_is_dict(
                M.subscript_callee_name(value) or M._flat_callee(value),
                frozenset()):
            # `d = mk()` where `mk` returns a dict. The binding has no literal
            # in it, so this arm used to fall through to the clearing `else`
            # below and the subscript that followed took the SEQUENCE path:
            # `d["a"]` was emitted as a load at the key's interned ADDRESS, and
            # the image exited 1 from a build that was green. Measured on both
            # architectures, for an annotated callee and for an unannotated one
            # whose `return` states a dict literal. See
            # “FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”
            # (deleted with the fix). The same shape as the `M.is_dict_expr`
            # arm above, so it clears the other two marks the same way.
            self._dict_vars.add(name)
            self._string_vars.discard(name)
            self._blob_vars.discard(name)
            self._blob_var_est.pop(name, None)
        elif self._is_container_expr(value):
            # A list/set/tuple literal, a comprehension, a SLICE and a `+`/`|`
            # of blobs all bind a blob — `var ys = xs[1:3]` is the case that
            # matters most, because a slice-bound name is the one a later `+`
            # has to recognise and it is not a literal anywhere.
            self._blob_vars.add(name)
            self._blob_var_est[name] = self._blob_est(value, exact=True)
            self._string_vars.discard(name)
            self._dict_vars.discard(name)
        elif isinstance(value, F.StringLiteral):
            self._string_vars.add(name)
            self._dict_vars.discard(name)
            self._blob_vars.discard(name)
            self._blob_var_est.pop(name, None)
            # NOT recorded in `_comptime_vals`: that table holds `comptime`
            # constants, and `_check_comptime_target` refuses any later store to
            # a name in it. A `var s = "lit"` is an ordinary mutable local, so
            # recording it there made every reassignment of a string variable a
            # build error (it broke 42 of 92 hostmods through `out = ...` in
            # os/_syscalls.mojo). A printf fold of a string VARIABLE would need
            # a once-assigned analysis; it does not exist yet.
        elif isinstance(value, F.IdentExpr):
            if value.name in self._dict_vars:
                self._dict_vars.add(name)
                self._string_vars.discard(name)
                self._blob_vars.discard(name)
                self._blob_var_est.pop(name, None)
            elif value.name in self._blob_vars:
                self._blob_vars.add(name)          # an alias keeps it: `b = a`
                self._blob_var_est[name] = self._blob_var_est.get(
                    value.name, M.BLOB_ESTIMATE_FALLBACK)
                self._string_vars.discard(name)
                self._dict_vars.discard(name)
            elif M.string_operand_is_string(self._expr_str_kind(value)):
                # `value.name in self._string_vars` OR a `comptime` binding
                # whose folded value is the text: `var t = OS` binds exactly the
                # `char *` `t = s` binds, and asking `_expr_str_kind` rather
                # than re-deriving the test here is what keeps the two paths
                # from disagreeing about the same read.
                self._string_vars.add(name)
                self._dict_vars.discard(name)
                self._blob_vars.discard(name)
                self._blob_var_est.pop(name, None)
            else:
                self._string_vars.discard(name)
                self._dict_vars.discard(name)
                self._blob_vars.discard(name)
                self._blob_var_est.pop(name, None)
        elif isinstance(value, F.CallExpr) and M.string_method_yields_string(
                value, M.string_operand_is_string(self._expr_str_kind(
                    value.func.obj if isinstance(value.func, F.MemberExpr)
                    else None))):
            # A lowered string method that yields a string: `m = s.lstrip()`
            # binds a `char *` exactly as `m = s` does. Without this the name
            # fell through to the clearing `else` below, and the consequence
            # was not a refusal — it was a WRONG ANSWER, because the two
            # things that consult `_string_vars` (a string `==`, and `print`)
            # then treated the pointer as a number. `"  hi".lstrip() == "hi"`
            # compared a pointer against an integer and said False.
            self._string_vars.add(name)
            self._dict_vars.discard(name)
            self._blob_vars.discard(name)
            self._blob_var_est.pop(name, None)
        else:
            self._string_vars.discard(name)
            self._dict_vars.discard(name)
            self._blob_vars.discard(name)
            self._blob_var_est.pop(name, None)
        # SET-NESS is its OWN block rather than a fourth arm of the chain
        # above, because it is not one of the mutually exclusive kinds: a set
        # lowers as a list here (`model.is_set_expr`'s docstring says why), so
        # `_blob_vars` holds a set and a list alike and this is the only record
        # of which one a name is.  `model.container_union_refusal` is its one
        # reader, and the only thing it can change is whether `|` is a union at
        # all — so this is one fact with one consumer, rather than a fourth
        # mark threaded through a chain whose every arm would then have to be
        # right about a question none of them is about.
        if self._expr_is_set_like(value):
            self._set_vars.add(name)
        else:
            self._set_vars.discard(name)
        # And TUPLE-NESS, for the same reason and asked by one consumer: a tuple
        # is the same blob as a list, and the one question that needs telling
        # them apart is whether a subscript may be WRITTEN — a tuple is
        # immutable in CPython, so `t[0] = 9` is a TypeError there.
        if self._expr_is_tuple_like(value):
            self._tuple_vars.add(name)
        else:
            self._tuple_vars.discard(name)

    def _expr_is_set_like(self, e) -> bool:
        """True when `e` is a set literal, a set comprehension, or a NAME this
        function has bound to one.

        The flow-sensitive half of `model.is_set_expr`, beside `_dict_vars` and
        for the reason `_note_binding`'s docstring gives for that one: a name
        gets its kind from the assignment it is bound by, and the assignment is
        not at the use.  `_blob_vars` cannot answer it — a set and a list are
        the same blob on this path, which is exactly why `|` needs this and
        `+` does not.
        """
        if M.is_set_expr(e):
            return True
        if isinstance(e, F.IdentExpr):
            return e.name in self._set_vars
        if isinstance(e, F.BinaryOp) and e.op in ("+", "|", "&", "^", "-"):
            # `+` is a concatenation, `|` a union and `&`/`^`/`-` set algebra;
            # all leave a SET a set where a side is one, and a set combined
            # with a non-set is a CPython `TypeError` this path refuses
            # downstream (so the predicate is only ever consulted on programs
            # that build).  The three set-algebra operators are here because
            # `c = a & b` must make `c` a set for `c - d` to lower next.
            return (self._expr_is_set_like(e.left)
                    or self._expr_is_set_like(e.right))
        if isinstance(e, F.BinaryOp) and e.op in M.SET_ALGEBRA_OPS:
            # `&`, `^` and `-` leave a SET only when BOTH sides are sets:
            # `s & [1]` is a CPython `TypeError`, so it is left for the refusal
            # the operator gate already owns rather than marked set-like here.
            return (self._expr_is_set_like(e.left)
                    and self._expr_is_set_like(e.right))
        return False

    def _is_dict_subscript(self, obj) -> bool:
        """True when `obj` is known to hold a dict pair-blob pointer.

        Three sources, and the ORDER is the same precedence `_expr_str_kind`
        uses for the string axis: the flow-sensitive `_dict_vars` first, since
        it is strictly better informed than the whole-function map, and
        `ValueKinds` after it for the shapes no BINDING statement can describe.

        * `M.is_dict_expr` and not `isinstance(obj, F.DictExpr)`: a dict
          COMPREHENSION is a `Comprehension` with kind='dict', and asking
          only about literals sent `d[k]` down the index path. See
          `M.is_dict_expr`.
        * `_dict_vars` — what the emission of this very function has bound.
        * `ValueKinds.is_dict_value` — the base with NO binding statement at
          all, which is a `Dict[String, Int]` PARAMETER. Measured: `def show(d:
          Dict[String, Int]): d["a"]` exited 1 with nothing printed on both
          architectures, because a parameter is bound by the signature and
          `_note_binding` never sees it. See
          `“FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”`.
        """
        if isinstance(obj, F.IdentExpr):
            if obj.name in self._dict_vars:
                return True
        if isinstance(obj, F.MemberExpr):
            key = _member_slot_key(obj)
            if key is not None and key in self._dict_vars:
                return True
        if M.is_dict_expr(obj):
            return True
        return self._vkinds.is_dict_value(obj) is True

    def _is_string_subscript(self, obj) -> bool:
        """True when `obj` is known to hold a char* (byte index path).

        One question, asked through the one authority that answers it:
        `_expr_str_kind`, so the flow-sensitive `_string_vars` map still wins
        where the two disagree and this cannot contradict the three call sites
        (`len`, `print`, a string method receiver) that were already right.

        The FALLBACK is the whole of a fixed silent wrong answer. A parameter is
        bound by the signature, so `_note_binding` never sees it and it was not
        in `_string_vars` — while the whole-function `ValueKinds` IS seeded from
        the parameter's annotation. Asking only the flow-sensitive set therefore
        gave one name two answers on this path: a `char *` to `len`/`print`, a
        LIST BLOB to this one. Falling through to the blob path is what made it
        silent AND wrong-shaped rather than a crash — a blob is
        `[count:i64][elem0]…`, so `s[0]` read the first eight CHARACTERS of the
        string as the element count and loaded `base + 8 + 8*count`, which for
        `"AB"` walks off the string and returns a text-section address. Measured
        before the fallback: `f(s: String): return s[0]` on `f("AB")` printed
        -8070450326089498624, where 65 is the answer. See
        “`s[i]` on a `String`-annotated PARAMETER reads the blob's count field”.
        """
        if isinstance(obj, F.StringLiteral):
            return True
        return M.string_operand_is_string(self._expr_str_kind(obj))

    def _emit_subscript(self, e: F.SubscriptExpr) -> None:
        """`obj[index]` → element/byte value in X0.

        List/tuple blobs: `[count:i64][e0…]`, unsigned bounds-checked
        (negative indices wrap like Python, then bounds-check); OOB →
        Darwin exit(1). String pointers (literal or tracked var): raw
        byte load, no header. A declared POINTER: a load of the pointee's
        width, which `_emit_subscript_addr` recorded in `_sub_width`.

        Every refusal lives in `_emit_subscript_addr`, which this calls: a
        read, a store and an augmented assignment all go through it, and a
        check that lives here covers only the read."""
        if isinstance(e.index, F.SliceExpr):
            # `obj[start:stop:step]` parses as SliceExpr with .obj attached;
            # a nested `base[sl]` form puts SliceExpr in .index.
            sl = e.index
            self._emit_slice_parts(e.obj, sl.start, sl.stop, sl.step)
            return
        # Try fold for string subscript first
        try:
            if self._is_string_subscript(e.obj):
                def _text_of(a):
                    t = self._printf_arg_text(a)
                    if t is not None:
                        return t
                    try:
                        if isinstance(a, F.IdentExpr):
                            nm = a.name
                            if nm in self._text_vals():
                                cv = self._text_vals()[nm]
                                if isinstance(cv, str): return cv
                                t2 = M.string_literal_text(cv)
                                if t2 is not None: return t2
                                t2 = self._printf_arg_text(cv)
                                if t2 is not None: return t2
                    except Exception:
                        pass
                    return None
                ch_f = M.string_element_fold(e.obj, e.index, _text_of)
                if ch_f is not None:
                    self._emit_expr(F.StringLiteral(ch_f))
                    return
                try:
                    pass
                except Exception:
                    pass
        except Exception:
            pass
        # A READ: the element's kind is the pointee's, which `ValueKinds` answers
        # (`pointee_kind_of`), so a float element is loaded here and answered as
        # a double by every consumer. The flag is what admits it; the store and
        # the augmented/del/tuple forms do not pass it.
        self._emit_subscript_addr(e, element_kind_ok=True)
        self._emit_subscript_load(0, 0)

    def _emit_subscript_load(self, reg: int, base: int) -> None:
        """Load one element through X{base} into X{reg}, at `_sub_width`.

        ONE place, because the read, the store's own read-modify and the
        augmented assignment each used to spell this choice separately and the
        pointer route made a third width possible. The four loads are the four
        `_emit_dereference` uses, chosen by the element's WIDTH and its
        SIGNEDNESS — both of which `_emit_subscript_addr` set from the same
        `pointee` tuple, so the address and the load cannot disagree.

        **`_sub_width == 1` used to be the whole of this test, and it read the
        SUB-WORD widths (2 and 4) with a full 64-bit `LDR`.** A
        `Pointer[Int32]` element is four bytes; an eight-byte load walked into
        the next element (or the next object), so `q[0]` read `q[1]`'s bytes as
        its own high half and `q[0] += 5` stored eight bytes over a four-byte
        slot. The parity differential's `aug_through_int32_pointer` case is the
        one that found it, on BOTH backends, once Rosetta could run the x86-64
        half.
        """
        if self._sub_width == 1:
            self.asm.emit(encode_ldrsb_xt_xn_imm(reg, base, 0) if self._sub_signed
                          else encode_ldrb_wd_wn(reg, base, 0))
        elif self._sub_width == 2:
            self.asm.emit(encode_ldrsh_xt_xn_imm(reg, base, 0) if self._sub_signed
                          else encode_ldrh_wt_wn_imm(reg, base, 0))
        elif self._sub_width == 4:
            self.asm.emit(encode_ldrsw_xt_xn_imm(reg, base, 0) if self._sub_signed
                          else encode_ldr_wt_wn_imm(reg, base, 0))
        else:
            self.asm.emit(encode_ldr_xt_xn_imm(reg, base, 0))

    def _emit_subscript_store_at(self, base: int, value: int) -> None:
        """Store the low `_sub_width` bytes of X{value} at [X{base}].

        The store half of `_emit_subscript_load`, and the same bug lived here:
        `_sub_width == 1` was the whole test, so a 2- or 4-byte element was
        written with a full 64-bit `STR` and clobbered the bytes after it. It is
        a silent corruption rather than a fault on a `malloc`'d buffer, which is
        why it needs a case that reads the NEXT element back. A store has no
        signedness to consult — it truncates to the width.
        """
        if self._sub_width == 1:
            self.asm.emit(encode_strb_wd_wn(value, base, 0))
        elif self._sub_width == 2:
            self.asm.emit(encode_strh_wt_wn_imm(value, base, 0))
        elif self._sub_width == 4:
            self.asm.emit(encode_str_wt_wn_imm(value, base, 0))
        else:
            self.asm.emit(encode_str_xt_xn_imm(value, base, 0))

    def _emit_dict(self, expr: F.DictExpr) -> None:
        """Stack-allocate a dict pair-blob: [count_pairs][k0][v0][k1][v1]…

        X0 exits holding the blob address. Keys/values are int64 or
        (interned) string/inner-blob pointers — same slot width as list
        blobs. Cursor reserves the full blob before any child is evaluated
        so nested containers sit above it. Star-unpack not applicable.

        **The blob is reserved for `pairs_written + store_sites`, and the
        count word holds only `pairs_written`.**  A dict LITERAL says which
        pairs were written; it said nothing about how many more there is room
        for, which is why `d["new"] = v` had nowhere to write and the miss arm
        stopped the program (`model.dict_store_capacity`, the same reservation
        `list.append` gets from `_scan_list_caps`, and the same bargain: one
        store SITE per reservation, every EXECUTION of it counted, and a store
        in a loop stops loudly rather than writing past the blob)."""
        # Static pairs only: `**other` / `*xs` are evaluated for side
        # effects then skipped (fixed pair-blob, no dynamic growth).
        static_pairs = []
        splat_exprs = []
        for k, v in expr.pairs:
            if isinstance(k, F.UnaryOp) and k.op in ("**", "*"):
                splat_exprs.append(k.operand)
                if v is not None:
                    splat_exprs.append(v)
                continue
            if v is None:
                # Parser marks ** with value None — operand already in k.
                splat_exprs.append(k)
                continue
            static_pairs.append((k, v))
        n = M.dict_literal_static_pairs(expr)
        assert n == len(static_pairs), (
            "dict_literal_static_pairs and _emit_dict disagree about what a "
            "literal writes: the reservation the store path is checked against "
            "is computed from the former and the blob from the latter")
        reserved = self._dict_caps.get(id(expr), n)
        size = 8 * (1 + 2 * reserved)
        if self._compr_reloc:
            # The per-iteration base for a dict pair literal in a relocated
            # element: the same slot as the list path, over a pair blob. The
            # splats write nothing into the pair blob, so the slot needs no
            # room for them and they run where the fixed path runs them.
            res_offset, slots = self._compr_reloc[-1]
            array_off = self._reserve_blob(slots * size,
                                           "comprehension element array")
            self._materialised[id(expr)] = (array_off, size)
            for se in splat_exprs:
                self._emit_expr(se)
            self._emit_relocated_list_base(res_offset, array_off, size)
            self._emit_mov_imm("X10", n)
            self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
            pair_i = 0
            for k, v in static_pairs:
                self._emit_expr(k)
                self._emit_relocated_list_base(res_offset, array_off, size)
                self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * (1 + 2 * pair_i)))
                self._emit_expr(v)
                self._emit_relocated_list_base(res_offset, array_off, size)
                self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * (2 + 2 * pair_i)))
                pair_i += 1
            if n == 0:
                self._emit_relocated_list_base(res_offset, array_off, size)
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return
        if self._list_cursor + size > self._blob_cap:
            raise CodegenError(M.frame_blob_refusal(
                "a dict literal", self._list_cursor + size, self._blob_cap))
        offset = self._list_cursor
        self._list_cursor += size
        self._materialised[id(expr)] = (offset, size)

        # Materialize splats first (may clobber X9/X0) so static stores
        # below run with a clean base recompute per store.
        for se in splat_exprs:
            self._emit_expr(se)

        self._emit_list_base(offset)
        self._emit_mov_imm("X10", n)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
        pair_i = 0
        for k, v in static_pairs:
            self._emit_expr(k)
            self._emit_list_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * (1 + 2 * pair_i)))
            self._emit_expr(v)
            self._emit_list_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * (2 + 2 * pair_i)))
            pair_i += 1
        if n == 0:
            self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _static_key_needle(self, e):
        """Element expressions of a statically-known container key, or None.

        The rule (and why a raw 64-bit compare is not value equality for a
        tuple key) is formal/model.py's, shared with the x86-64 path so both
        architectures agree on what "equal key" means."""
        return M.static_key_elements(e)

    def _emit_key_const(self, e, reg: int) -> None:
        """X{reg} = the canonical 64-bit value of a literal key element."""
        if isinstance(e, F.StringLiteral):
            self._emit_string_addr(reg, self._intern_string(e))
            return
        if isinstance(e, F.BoolLiteral):
            self._emit_mov_imm(f"X{reg}", 1 if e.value else 0)
            return
        self._emit_mov_imm(f"X{reg}", e.value)

    def _emit_key_eq(self, needle, cand: int, ok: int) -> None:
        """X{ok} = 1 iff the blob pointer in X{cand} is equal to `needle`.

        Element-wise for a static container key (count first, then each
        element against the element's own canonical value), raw 64-bit
        equality otherwise. Clobbers X10-X13 and `ok` only; every caller
        keeps its own live state in X0-X9.
        """
        elems = self._static_key_needle(needle)
        self.asm.emit(encode_movz_wd_imm(ok, 1))
        if elems is None:
            self._emit_key_const(needle, 11)
            self.asm.emit(encode_cmp_xn_xm(cand, 11))
            self.asm.emit(encode_cset_xd_cond(ok, "eq"))
            return
        # The blob header is the element count, so a length mismatch is the
        # cheapest rejection and needs no element compare at all.
        self.asm.emit(encode_ldr_xt_xn_imm(11, cand, 0))
        self._emit_mov_imm("X12", len(elems))
        self.asm.emit(encode_cmp_xn_xm(11, 12))
        self.asm.emit(encode_cset_xd_cond(13, "eq"))
        self.asm.emit(encode_and_xd_xn_xm(ok, ok, 13))
        for j, el in enumerate(elems):
            off = M.element_offset(j)
            if off <= 0xfff:
                self.asm.emit(encode_add_xd_xn_imm(11, cand, off))
            else:
                self._emit_mov_imm("X12", off)
                self.asm.emit(encode_add_xd_xn_xm(11, cand, 12))
            self.asm.emit(encode_ldr_xt_xn_imm(11, 11, 0))
            self._emit_key_const(el, 12)
            self.asm.emit(encode_cmp_xn_xm(11, 12))
            self.asm.emit(encode_cset_xd_cond(13, "eq"))
            self.asm.emit(encode_and_xd_xn_xm(ok, ok, 13))

    def _emit_key_blob_eq(self, n_elems: int, cand: int, ok: int) -> None:
        """X{ok} = 1 iff the blob in X{cand} equals the MATERIALISED needle.

        The needle blob pointer is at `[SP+0]` — both callers (the dict scan
        and the dict del scan) push the evaluated key there — and is loaded
        into X10, which is then preserved: X11-X13 are the only other
        registers touched, plus `ok` itself, so every caller's live scan
        state (the base, the count, the index, the candidate in X{cand})
        survives. `n_elems` is the needle literal's arity, known while
        emitting; the candidate's count word is still compared against it at
        run time, count first, then each element WORD — the run-time form of
        `_emit_key_eq`'s canonical compare, and the reason a computed element
        (a name, an arithmetic expression, a call) hits a key an equal
        literal inserted. Elements are words by the admission rule
        (`model.container_key_is_admissible`), the same model scalar keys
        use; a nested container element is refused there, not compared here.
        """
        self.asm.emit(encode_movz_wd_imm(ok, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(10, 31, 0))   # X10 = needle blob
        self.asm.emit(encode_ldr_xt_xn_imm(11, cand, 0))
        self._emit_mov_imm("X12", n_elems)
        self.asm.emit(encode_cmp_xn_xm(11, 12))
        self.asm.emit(encode_cset_xd_cond(13, "eq"))
        self.asm.emit(encode_and_xd_xn_xm(ok, ok, 13))
        for j in range(n_elems):
            off = M.element_offset(j)
            if off <= 0xfff:
                self.asm.emit(encode_add_xd_xn_imm(11, cand, off))
                self.asm.emit(encode_add_xd_xn_imm(12, 10, off))
            else:
                self._emit_mov_imm("X13", off)
                self.asm.emit(encode_add_xd_xn_xm(11, cand, 13))
                self.asm.emit(encode_add_xd_xn_xm(12, 10, 13))
            self.asm.emit(encode_ldr_xt_xn_imm(11, 11, 0))
            self.asm.emit(encode_ldr_xt_xn_imm(12, 12, 0))
            self.asm.emit(encode_cmp_xn_xm(11, 12))
            self.asm.emit(encode_cset_xd_cond(13, "eq"))
            self.asm.emit(encode_and_xd_xn_xm(ok, ok, 13))

    def _emit_key_blob_eq_dyn(self, cand: int, ok: int) -> None:
        """X{ok} = 1 iff the blob in X{cand} equals the MATERIALISED needle
        blob at `[SP+0]`, by RUN-TIME count then element words.

        The name-bound needle's twin of `_emit_key_blob_eq`: the needle is
        a blob a NAME holds (`t = (1, 2)`, then `d[t]`), so its arity is
        not known to this emitter and the static helper's unrolled loop
        has no bound to unroll to. The world this runs in is gated by the
        caller (`model.container_name_needle_is_blob` for the needle,
        `model.dict_scan_keys_are_containers` for the table): the needle
        word is a blob pointer, and every candidate in the table is a
        blob, so dereferencing either count — and, once the counts agree,
        either element run — is reading a blob this build established.
        On a table the census declines, the caller keeps the raw-pointer
        compare instead (the `t_hash_r` same-name model), and this helper
        is never reached.

        Registers: X10 holds the needle base until the cursors are built,
        X11 is the remaining count, X12/X13 the candidate/needle cursors,
        X14/X15 the two element temps — X10-X15 and `ok` only, so every
        caller's live scan state (the base, the count, the index, the
        candidate in X{cand}) survives, exactly `_emit_key_blob_eq`'s
        contract widened by the two temps a run-time loop needs.
        """
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_kbd{n}_loop"
        done = f"{fn}_kbd{n}_done"
        self.asm.emit(encode_movz_wd_imm(ok, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(10, 31, 0))   # X10 = needle blob
        self.asm.emit(encode_ldr_xt_xn_imm(11, 10, 0))   # X11 = needle count
        self.asm.emit(encode_ldr_xt_xn_imm(14, cand, 0))  # X14 = cand count
        self.asm.emit(encode_cmp_xn_xm(14, 11))
        self.asm.emit(encode_cset_xd_cond(13, "eq"))
        self.asm.emit(encode_and_xd_xn_xm(ok, ok, 13))
        self.asm.emit(encode_add_xd_xn_imm(12, cand, 8))  # cand cursor
        self.asm.emit(encode_add_xd_xn_imm(13, 10, 8))    # needle cursor
        self.asm.emit(encode_cmp_xn_xm(14, 11))
        self._emit_b_cond_to("ne", done)
        self.asm.label(loop)
        self.asm.emit(encode_cbz_xn(0, 11))
        self.asm.emit_label_rel(done, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(14, 12, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(15, 13, 0))
        self.asm.emit(encode_cmp_xn_xm(14, 15))
        self.asm.emit(encode_cset_xd_cond(14, "eq"))
        self.asm.emit(encode_and_xd_xn_xm(ok, ok, 14))
        self.asm.emit(encode_add_xd_xn_imm(12, 12, 8))
        self.asm.emit(encode_add_xd_xn_imm(13, 13, 8))
        self.asm.emit(encode_sub_xd_xn_imm(11, 11, 1))
        self._emit_b_to(loop)
        self.asm.label(done)

    def _emit_dict_lookup_addr(self, e: F.SubscriptExpr,
                                 store: bool = False) -> None:
        """X0 = &dict[key] value slot. A missing key on a READ stops the
        program; on a STORE it is CPython's INSERT.

        Pair-blob layout: [count][k0][v0]…; value i is at base+16+16*i.
        Key compare is raw 64-bit equality — valid for interned string
        literals and integer keys (the formal dict surface) — except for a
        container-literal key, which is MATERIALISED (its blob pointer is
        the pushed key, and the word an insert writes) and compared
        element-wise at run time against each candidate blob
        (`_emit_key_blob_eq`): a tuple key's blob pointer is not a value,
        and a computed element's word is compared as a word, cross-spelling.

        **`store` is what separates the two miss answers, and it is why the
        miss arm is three arms and not one.**  `d[k] = v` INSERTS in CPython,
        and before this it stopped the program having printed nothing, on both
        backends, with the diagnostic naming neither the key nor the table. The
        insert needs three facts, and only one of them was missing: the SCAN is
        the same scan, and the pair address is arithmetic on the base and the
        count, so what is new is the ROOM — `model.dict_store_capacity`
        reserves `pairs + store sites` at the literal, and the arm below is
        that capacity checked, a pair written at the count, and the count
        bumped. The arm that cannot insert says so in a sentence instead of
        exiting silently: no capacity (the blob was built by another function,
        so this build never saw its pairs to reserve room for). A container key
        inserts like any other now that its blob is materialised and pushed.

        `self._emit_subscript_addr` passes `store` down from the ONE caller
        that stores, so the read, the store and the augmented assignment cannot
        be told apart wrongly — and the augmented assignment
        (`d[k] += v`) deliberately keeps the READ arm, because it raises
        `KeyError` on a missing key and exiting is the right answer for it.

        Stack on entry to the scan (two STP pushes; the key is always pushed,
        materialised, because a container key's blob pointer is both its
        run-time compare needle and the word an insert writes):
          [SP+0]  key (lookup), [SP+8] XZR
          [SP+16] base,        [SP+24] junk
        On the store arm the CALLER's spilled value is above those two pushes —
        [SP+32] — which is where the insert reads it from. Hit path stashes the
        value address in X4 across the pops."""
        self._sub_counter += 1
        sid = self._sub_counter
        fn = self.func_name
        miss_label = f"{fn}_dlk{sid}_miss"
        hit_label = f"{fn}_dlk{sid}_hit"
        end_label = f"{fn}_dlk{sid}_end"
        loop_label = f"{fn}_dlk{sid}_loop"
        # The room this store may use, and None for the two arms that cannot
        # insert. Decided BEFORE the scan because the miss arm's shape depends
        # on it, and read from the NAME table for the reason
        # `_emit_list_append` reads its capacity from the name table.
        cap = None
        why_no_room = None
        # A container-literal key is materialised below and compared
        # element-wise at run time; an inadmissible one (a nested-container
        # or float element) is refused here rather than falling through to
        # the raw compare — placement asks the same rule first, so this is
        # defence in depth for a path placement did not walk.
        key_elems = M.container_key_elements(e.index)
        if key_elems is not None and not M.container_key_is_admissible(e.index):
            raise CodegenError(M.container_key_element_refusal(e.index))
        # Candidate safety, the same census placement asks — defence in
        # depth for the bases placement's loop skips (a call-result root is
        # not a name at all, so it never asks): the element-wise scan below
        # dereferences every candidate key as a blob, and a table with a
        # scalar key in it faulted (signal 11) on both architectures
        # rather than answering. `model.dict_scan_keys_are_containers` is
        # the one evidence both backends ask.
        if key_elems is not None and not M.dict_scan_keys_are_containers(
                self._vkinds, e.obj):
            raise CodegenError(M.container_key_candidate_refusal(
                M.spelled(e.obj), M.spelled(e.index)))
        # A NAME-bound blob needle (`d[t]`, `t = (1, 2)`) compares
        # element-wise at RUN time when both halves of the dereference
        # are established blobs — the needle's kind and this table's
        # writer census — and keeps the raw-pointer compare otherwise
        # (the `t_hash_r` same-name model: a miss where CPython answers
        # is a stop, never a fault). `_emit_key_blob_eq_dyn` is the
        # run-time-count form of the static compare below.
        dyn_needle = (key_elems is None
                      and M.dict_scan_keys_are_containers(self._vkinds, e.obj)
                      and M.container_name_needle_is_blob(self._vkinds,
                                                          e.index))
        if store:
            base_name = e.obj.name if isinstance(e.obj, F.IdentExpr) else None
            cap = self._dict_caps_by_name.get(base_name)
            if cap is None:
                why_no_room = M.dict_store_other_blob_message(
                    base_name or "<expr>", M.spelled(e.index))

        if isinstance(e.obj, F.DictExpr):
            self._emit_dict(e.obj)
        else:
            self._emit_expr(e.obj)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # push base
        self._emit_expr_to(e.index, "X1")               # X1 = key / needle blob
        self.asm.emit(encode_stp_sp_pre(1, 31))         # push key
        base_off = 16
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, base_off))  # X9 = base
        self.asm.emit(encode_ldr_xt_xn_imm(2, 9, 0))    # X2 = count
        self.asm.emit(encode_movz_wd_imm(3, 0))         # X3 = i

        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_xn_xm(3, 2))
        self.asm.emit(encode_cset_xd_cond(4, "ge"))     # 1 when i >= count
        self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(miss_label, here_offset=-4)
        # key_i addr = base + 8 + 16*i
        self.asm.emit(encode_add_xd_xn_imm(5, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl4(5, 5, 3))
        self.asm.emit(encode_ldr_xt_xn_imm(6, 5, 0))    # X6 = key_i
        if key_elems is not None:
            # Element-wise at run time against the materialised needle at
            # [SP+0]: the candidate blob's count, then each element word.
            self._emit_key_blob_eq(len(key_elems), 6, 8)
        elif dyn_needle:
            # A name-bound blob needle: the same compare at run-time
            # count (`_emit_key_blob_eq_dyn`), so the literal spelling
            # that inserted the pair and the name spelling that reads it
            # meet, as they already did in the other direction.
            self._emit_key_blob_eq_dyn(6, 8)
        else:
            self.asm.emit(encode_ldr_xt_xn_imm(7, 31, 0))   # X7 = lookup key
            self.asm.emit(encode_cmp_xn_xm(6, 7))
            self.asm.emit(encode_cset_xd_cond(8, "eq"))
        self.asm.emit(encode_cbnz_xn(0, 8))
        self.asm.emit_label_rel(hit_label, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(3, 3, 1))
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(loop_label, here_offset=-4)

        def _pop_scan():
            self.asm.emit(encode_ldp_sp_post(0, 31))        # pop key
            self.asm.emit(encode_ldp_sp_post(0, 31))        # pop base

        self.asm.label(hit_label)
        self.asm.emit(encode_add_xd_xn_imm(4, 5, 8))    # X4 = value slot
        if store:
            # A dict STORE puts the value here, out of the caller's spill, and
            # leaves NOTHING to store through afterwards: `_emit_subscript_addr`
            # is a "where does this live" question, and on a miss there is no
            # where — the store IS the insert. Handing a value slot back to a
            # caller that then stores through it is how the miss arm's `None`
            # became a write to address 0.
            self.asm.emit(encode_ldr_xt_xn_imm(7, 31, base_off + 16))
            self.asm.emit(encode_str_xt_xn_imm(7, 4, 0))
            _pop_scan()
            self.asm.emit(encode_mov_zr_xn(0, 0))    # the assignment's None
        else:
            _pop_scan()
            self.asm.emit(encode_mov_zr_xn(0, 4))
        self._emit_b_to(end_label)

        self.asm.label(miss_label)
        if cap is None:
            _pop_scan()
            # A bounded stop NAMES its bound, and this one had nothing to name
            # it with: the three dict STORE messages all need a capacity, and a
            # READ's base has no reservation to know one by.  Measured on this
            # tree, both backends, `d = {"a": 1}` then `d["z"]` exited 1 with
            # nothing on stdout and nothing on stderr, which a reader cannot
            # tell from an assert, a divide by zero or a crash.
            self._emit_stop_diagnostic(
                why_no_room if why_no_room is not None else M.dict_lookup_miss_message(
                    M.spelled(getattr(e, "obj", None)),
                    M.spelled(getattr(e, "index", None))))
            self._emit_exit(1)
        else:
            # THE INSERT. `X1` = base and `X2` = count come off the scan's own
            # pushes, the spilled VALUE is at [SP+32] (see the stack note), and
            # the pair lands at `base + 8 + 16*count` — the same address the hit
            # arm computes, one past the end.
            # The INSERT arm of a dict store, and it is the one that answers
            # `dict changed size during iteration`: whether the miss happens at
            # all is a RUN-TIME question, so this cannot be a build-time
            # refusal the way `del_during_walk_refusal` is for `del`, and the
            # walk depth is read here while emitting.  Only reached when the
            # emitter is inside a `for … in <blob>` walk, so a program that
            # does not do this pays one branch on an arm it never takes.
            if self._for_list_depth > 0:
                self._emit_stop_diagnostic(M.dict_walk_mutation_message(
                    "`d[k] = v`",
                    "INSERTS a pair that was not there"))
                self._emit_exit(1)
            oob_label = f"{fn}_dlk{sid}_oob"
            self.asm.emit(encode_ldr_xt_xn_imm(1, 31, base_off))
            self.asm.emit(encode_ldr_xt_xn_imm(2, 1, 0))     # X2 = count
            self._emit_mov_imm("X3", cap)
            self.asm.emit(encode_cmp_xn_xm(2, 3))
            self.asm.emit(encode_cset_xd_cond(4, "cs"))      # count >= cap
            self.asm.emit(encode_cbnz_xn(0, 4))
            self.asm.emit_label_rel(oob_label, here_offset=-4)
            self.asm.emit(encode_add_xd_xn_imm(5, 1, 8))
            self.asm.emit(encode_add_xd_xn_xm_lsl4(5, 5, 2))  # X5 = key slot
            self.asm.emit(encode_ldr_xt_xn_imm(6, 31, 0))    # X6 = key
            self.asm.emit(encode_str_xt_xn_imm(6, 5, 0))
            self.asm.emit(encode_ldr_xt_xn_imm(7, 31, base_off + 16))  # value
            self.asm.emit(encode_str_xt_xn_imm(7, 5, 8))
            self.asm.emit(encode_add_xd_xn_imm(2, 2, 1))
            self.asm.emit(encode_str_xt_xn_imm(2, 1, 0))     # count = n + 1
            _pop_scan()
            self.asm.emit(encode_mov_zr_xn(0, 0))    # the assignment's None
            self._emit_b_to(end_label)
            self.asm.label(oob_label)
            _pop_scan()
            self._emit_stop_diagnostic(
                M.dict_store_overflow_message(
                    e.obj.name if isinstance(e.obj, F.IdentExpr) else "<expr>",
                    cap))
            self._emit_exit(1)
        self.asm.label(end_label)

    def _is_dict_key_subscript(self, e: F.SubscriptExpr) -> bool:
        """True when this subscript is a dict lookup, key compare included.

        ONLY a known dict base qualifies. The rule used to be broader — a
        static container key qualified on its own, on the reasoning that a
        tuple index in Python is a dict key or a TypeError and never a list
        multi-index. That reasoning is right about Python and wrong about
        this corpus: `size_of[type, target]` and every other multi-element
        subscript in the stdlib is a compile-time parameter list on a generic,
        so the broader rule sent those down the dict path, where the "index"
        is a freshly materialized blob and the scan compares one address
        against another. It built, it ran, and it disagreed with x86-64."""
        return self._is_dict_subscript(e.obj)

    def _refuse_string_iteration(self, op: str, obj) -> None:
        """Refuse to ITERATE a `char *` as a container.

        The sibling of `_refuse_frame_container_operand`, and the same
        failure: the blob walk reads offset 0 of the operand and calls it a
        COUNT, and a string's first eight bytes are text. `M.
        string_iteration_refusal` owns the wording and the measurements (see
        there for what both architectures returned before this), and both
        backends ask it through their own `_is_string_subscript`, which is
        the one place that knows whether an expression holds a `char *`.
        """
        if self._is_string_subscript(obj):
            raise CodegenError(M.string_iteration_refusal(
                op, self.func_name or "<module>"))

    def _refuse_frame_container_operand(self, op: str, obj) -> None:
        """Raise if `obj` is a BARE NAME holding a frame address.

        The container family reads offset 0 of its operand and calls it a
        count, and it is the one lowering that never asked what the operand
        was — so a frame address went straight into the blob walk and `r[0]`
        returned the struct's second field.  See
        `model.frame_container_operand_refusal` for the measurement and
        `model.FRAME_KIND` for why the kind alone does not stop it.

        BARE NAME ONLY, deliberately and for the same reason
        `build._refuse_holder_use` is: `h.x` is a 64-bit FIELD and reading it
        as a blob is what a declared `List` field is FOR, while the address
        itself is the thing with no container reading.  The table is the
        frame-holder analysis's own, published per function by
        `formal/build.py`, so this asks the same question the hand-off checks
        ask rather than re-deriving what a name holds.

        **A CONSTRUCTION is the one non-name this extends to**, and it is not
        the exception above: `h.x` is a FIELD and a construction is not — it is
        the address, and `struct_is_framed(P)` decides that from `P`'s own field
        list with no fixpoint involved. Measured before it was asked,
        `for v in P(1, 2)` printed `v=2` on BOTH architectures where CPython
        prints `v=1` then `v=2`, and `P(1, 2)[0]` printed `2` where CPython
        prints `1` — the container walk reading offset 0 of the frame as a
        count. `M.frame_value_expr_structs` is the shared recognition, so the
        name arm stays the holder table this method already consulted.
        """
        if isinstance(obj, F.IdentExpr) and obj.name in self._frame_holders:
            cands = self._frame_candidates.get(obj.name) or ()
            raise CodegenError(M.frame_container_operand_refusal(
                op, M.spelled(obj), [st.name for st in cands]))
        for st in M.framed_construction_structs(obj, self._structs):
            raise CodegenError(M.frame_container_operand_refusal(
                op, M.spelled(obj), [st.name]))

    def _refuse_frame_unpack_operand(self, obj) -> None:
        """Raise if `obj` is a BARE NAME holding a frame address.

        The container family's fourth member, and it asks the SAME question as
        `_refuse_frame_container_operand` through the SAME table, so it is a
        second caller of that recognition rather than a second recognition of
        it. What is new is that the blob unpack reads its operand the way the
        other four do — offset 0 as an arity, `base + 8 + 8k` per target — so
        `a, b = p` was the one container operation that reached the frame walk
        unchecked.

        The bare-name half is the rule `_refuse_frame_container_operand`
        documents and inherits; the CONSTRUCTION half is
        `M.frame_value_expr_structs`, which the other four do not ask because
        they are all sites whose operand is written as a name. Without it
        `a, b = P(1, 2)` answered `a=2` where CPython answers `a=1`.

        `model.frame_unpack_operand_refusal` holds the measurement, which is the
        reason this is not merely tidiness: whether the program runs at all is
        decided by a FIELD'S VALUE, and the two architectures disagree on the
        answer (see there).
        """
        structs = M.frame_value_expr_structs(obj, self._frame_candidates,
                                             self._structs)
        if not structs:
            return
        raise CodegenError(M.frame_unpack_operand_refusal(
            M.spelled(obj), [st.name for st in structs]))

    def _refuse_frame_order_operand(self, op: str, operand) -> None:
        """Raise if `operand` is a bare name this function holds as a FRAME.

        The ORDERING sibling of `_refuse_frame_container_operand`, and asked
        from the same table for the same reason: `x < y` on two multi-field
        structs reached the flag-setting compare of two ADDRESSES, so which way
        it branched was decided by where the allocator put the two objects —
        measured on both architectures, `lt=1 gt=0 le=1 ge=0` for two objects
        holding EQUAL field values. `model.frame_order_operand_refusal` is the
        shared text, so x86-64 cannot describe the same construct differently,
        and both backends ask it at BOTH comparison sites (`_emit_binop` for a
        value and `_emit_branch_unless_cmp` for a condition) — the choke-point
        argument `bugs/FORMAL_string_value_model.md` makes for `if s < t:`
        bypassing `_emit_binop`, which is exactly how a string comparison came
        to be a diagnostic in one context and a branch in the other.
        """
        if (op not in M._FRAME_ORDER_OPS
                or not isinstance(operand, F.IdentExpr)
                or operand.name not in self._frame_holders):
            return
        cands = self._frame_candidates.get(operand.name) or ()
        reason = M.frame_order_operand_refusal(op, operand,
                                              [st.name for st in cands])
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_non_container_operand(self, op: str, obj) -> None:
        """Raise if `obj` is a plain WORD this function bound to an integer.

        The third arm of the container family, and the one that had no arm at
        all: `frame_container_operand_refusal` fires for a FRAME ADDRESS and
        the string paths fire for a `char *`, and `a = 5` is neither, so the
        blob walk read a count out of the integer and computed an element
        address of `5 + 8`. Measured on BOTH architectures, `a[0] = 1` builds,
        links and dies of SIGSEGV at run time with the build green. See
        `model.non_container_element_refusal` for the whole of it.

        BARE NAME ONLY, for the same reason `_refuse_frame_container_operand`
        is: `h.xs[i]` on a field declared `List[Int]` is what that declaration
        is FOR, and the frame-holder table is about addresses rather than
        fields.

        The kind is read from `own_shape_kind` and NOT from `_expr_str_kind`,
        and that is the whole of the narrowing: `INT_KIND` is this model's
        DEFAULT for a word, so a parameter (`def at(xs): return xs[0]`), a call
        result (`ys = h.get()`) and a loop variable (`for row in rows:`) all
        carry it while being containers, and reading it as a claim refuses
        three correct programs — `own_shape_kind`'s docstring has the measured
        table. What it answers is "did a statement of THIS function say so",
        which is the difference between `a = 5` and every one of them.
        """
        if not isinstance(obj, F.IdentExpr):
            return
        if self._vkinds.own_shape_kind(obj.name) != M.INT_KIND:
            return
        raise CodegenError(M.non_container_element_refusal(
            op, M.spelled(obj), self.func_name or "<module>"))

    def _refuse_scalar_container_operand(self, op: str, obj) -> None:
        """Raise if the source PROVES `obj` to be a number or a type.

        **The FIELD sibling of the two above, and the one they are both blind
        to by design**, plus the shapes that are not a field at all.
        `_refuse_frame_container_operand` and `_refuse_non_container_operand`
        are BARE-NAME-only, each saying why: `h.x` is a 64-bit field and
        reading it as a blob is what a declared `List` field is FOR. That is
        right about a field whose declared type says nothing, and it is how
        `s.n[0]` — `s.n` declared `Int` — reached the blob walk on one
        architecture and a SIGSEGV on the other. Its operand need not be a NAME
        at all, which is why it is asked of any expression where the first two
        are asked of a bare one.

        `M.scalar_container_base_evidence` is the whole of the decision and
        `M.scalar_container_base_refusal` the whole of the wording, so this is
        the same reader and the same sentence on both architectures — which is
        what `formal/model.py`'s `ValueKinds` docstring means by asking the
        container question from "both backends' single subscript/slice/
        membership/for-in choke point, so the two architectures cannot come to
        disagree about which bases are containers". That reader also carries the
        corpus census that says the gate is the KIND and that `None` stays out
        of it — which is why this asks `_expr_str_kind` and not
        `own_shape_kind`: an unclassified field is a word this image cannot
        read, and refusing it would refuse every `h.xs[i]` on a field declared
        in another module.

        **Asked at the same four choke points as the pair above and BETWEEN
        them**, so a read, a store, an augmented assignment, a slice, a
        membership test and a for-in iteration of one base all give one answer.
        Between them because the bare-name arm's own question is the narrower
        one: a name this function bound to a number is still that arm's
        business, and this one would not answer it.
        """
        kind = self._expr_str_kind(obj)
        evidence = M.scalar_container_base_evidence(
            obj, kind, getattr(self, "_vkinds", None))
        if evidence is None:
            return
        raise CodegenError(M.scalar_container_base_refusal(
            op, M.spelled(obj), evidence, self.func_name or "<module>"))

    def _refuse_frame_slot_element(self, op: str, obj) -> None:
        """Raise if `obj` is a struct FIELD the BLOB fallback would read through.

        **Asked where the blob fallback BEGINS, not beside
        `_refuse_scalar_container_operand`**, and the placement is the corpus:
        `model.NON_CONTAINER_SLOT_KINDS` is asked before the string and dict
        readings are dispatched, and a frame-typed field is exactly what a dict
        lookup's base looks like — `self._dict` in
        `std/collections/dict.mojo` is annotated `Dict[...]`, which
        `declared_type_kind` resolves against that module's own `struct Dict`, so
        the emitter's kind for it is a frame. Refusing from the earlier gate
        would refuse a dict lookup that works.

        `model.frame_slot_element_refusal`'s docstring has the arithmetic, the
        measured `4` where a reader means `3`, and why this is a refusal rather
        than a load at `base + 8i`. It has the corpus census too
        (`tools/formal_frame_slot_subscript_census.py`), whose whole frame row is
        two sites and both of them the dict case this placement routes around.
        """
        if not isinstance(obj, F.MemberExpr):
            return
        why = M.frame_slot_element_refusal(
            op, self._expr_str_kind(obj), M.spelled(obj))
        if why is not None:
            raise CodegenError(why)

    def _emit_subscript_addr(self, e: F.SubscriptExpr,
                             for_store: bool = False,
                             element_kind_ok: bool = False) -> None:
        """X0 = &obj[index]. Blob path bounds-checks, loudly (exit 1 on OOB).

        The single choke point for a subscript: a read, a store
        (`_emit_subscript_store_reg`) and an augmented assignment
        (`_emit_subscript_aug`) all come through here, so every refusal that
        belongs to a subscript belongs here too. Two did not, and both were
        reachable only through the store — `a[i, j] = v` and `a[x=1] = v` —
        because the checks sat in the read path. The first LIVELOCKED the
        proof generator (the emitted index is a frame address, so the
        bounds-check branch the step model has to follow is not one it has a
        contract for) and the second emitted a store through a computed
        address. Both now say no.

        `for_store` is the ONE thing that separates the three, because the
        dict lookup's answer does depend on it: `d[k] = v` INSERTS on a
        miss, while `d[k]` and `d[k] += v` do not (`_emit_dict_lookup_addr`
        has the arms). It is a parameter rather than a flag on the emitter
        because the augmented assignment must NOT inherit it — `+=` raises
        `KeyError` on a missing key, so stopping is the right answer there —
        and a flag the store caller sets and every other caller has to
        remember to clear is a flag that survives an exception path."""
        if self._expr_str_kind(e.obj) == M.TEMPLATE_KIND:
            # Here rather than in `_emit_subscript`, because this is the
            # address every subscript form (read, store, augmented) goes
            # through; x86-64's twin asks the same kind question in its
            # own `_emit_subscript_addr`.
            raise CodegenError(M.template_subscript_refusal(e))
        self._refuse_frame_container_operand("a subscript", e.obj)
        self._refuse_scalar_container_operand("a subscript", e.obj)
        self._refuse_non_container_operand("a subscript", e.obj)
        if M.is_external_call_template(e):
            # The ONE place an `external_call[...]` is a subscript that is not
            # the callee of a call, and `M.multi_index_refusal_for` above (and
            # in `build.py`) cannot see that, because `M.iter_nodes` has no
            # parent.  `_emit_call` intercepts the template BEFORE any address
            # is computed, so reaching here means the source used it as a
            # VALUE — and there is no such value: the bracket names a symbol and
            # a return type, and the word it would produce is the C function's,
            # which only a call can ask for.  Refused here rather than falling
            # through to the dict/frame address paths, which would answer with
            # an address into a frame that nobody asked for.
            raise CodegenError(M.external_call_value_refusal(
                M.external_call_spelling(e)))
        # The element width this subscript reads at, for the caller that emits
        # the load. A container element and a dict value are a word, a string
        # byte and a declared pointee are whatever the pointee is, and the
        # default here is the word because it is the answer for the two that
        # reach their own branch and set it before returning.
        self._sub_width = 8
        self._sub_signed = True
        if e.attrs is not None:
            raise CodegenError(
                "type-parameter subscript [...] is not supported on the "
                "formal arm64 path")
        # Unconditional, because `multi_index_refusal_for` now decides the MLIR
        # case on the BASE name rather than on a comma list — see its
        # docstring. A single-element `__mlir_type[x]` used to skip this call
        # entirely and fabricate a word.
        why = M.multi_index_refusal_for(e, self._is_dict_subscript(e.obj),
                                        self._functions, self._structs)
        if why is not None:
            raise CodegenError(why)
        # A TYPE index, before the base's own shape is asked: the base does not
        # decide this. `xs[bool]` took the blob's bounds check against a 63-bit
        # tag and exited 1 with nothing printed, and `s[bool]` added a tag to a
        # `char *`. One call here covers the read, the store and the augmented
        # assignment, and it is asked of the KIND rather than of the node so a
        # local bound to a type is refused as well as the bare name.
        why = M.type_index_refusal(self._expr_str_kind(e.index),
                                   M.spelled(e.index))
        if why is not None:
            raise CodegenError(why)
        if self._is_dict_key_subscript(e):
            self._emit_dict_lookup_addr(e, store=for_store)
            return
        # A string index against a base whose shape nothing states: the one
        # spelling of this subscript that neither the dict path nor the byte
        # path can answer, and the residue after
        # `“FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”`'s
        # other three (a module slot, a call result and a `Dict[…]`-annotated
        # parameter all have evidence now). Asked here — after the dict
        # dispatch and before the blob fallback — because those two are the
        # readings that DO exist and this is the pair the source does not
        # choose between.
        why = M.unstated_base_string_index_refusal(
            False, self._expr_str_kind(e.obj), self._expr_str_kind(e.index),
            M.spelled(e.obj), M.spelled(e.index))
        if why is not None:
            raise CodegenError(why)
        if self._is_string_subscript(e.obj):
            # A string INDEX would make this `s + i` with two addresses. Asked
            # HERE, in the single choke point a read, a store and an augmented
            # assignment all pass through, so all three are covered by one
            # call. Measured: `s[t]` printed 67 on arm64 — the low byte of a
            # text-section address — and segfaulted on x86-64.
            ireason = M.string_index_refusal(
                self._expr_str_kind(e.obj), self._expr_str_kind(e.index),
                M.spelled(e.index))
            if ireason is not None:
                raise CodegenError(ireason)
            # A byte is not a CHARACTER: the TEXT ENCODING half of the same
            # question, and asked here because this is the single choke point a
            # read, a store and an augmented assignment all pass through. The
            # declarations are passed because the refusal is about a `str` and
            # this function's own local is not one — see
            # `model.string_element_refusal`'s section on `bytes`.
            try:
                ch_fold = M.string_element_fold(e.obj, e.index, getattr(self, "_printf_arg_text", None))
                if ch_fold is not None:
                    self._emit_expr(F.StringLiteral(ch_fold))
                    return
            except Exception:
                pass
            why = M.string_element_refusal(e.obj, e.index, self._cur_fn,
                                           self._structs, self._functions)
            if why is not None:
                raise CodegenError(why)
            self._sub_width = 1
            self._sub_signed = False          # a string byte is a UInt8
            self._emit_expr(e.obj)
            self.asm.emit(encode_stp_sp_pre(0, 2))
            self._emit_expr_to(e.index, "X1")
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))  # base from [SP]
            self.asm.emit(encode_add_xd_xn_xm(0, 0, 1))
            self.asm.emit(encode_mov_zr_xn(2, 0))
            self.asm.emit(encode_ldp_sp_post(0, 31))
            self.asm.emit(encode_mov_zr_xn(0, 2))
            return
        # A FRAME-valued FIELD, asked HERE — after the dict and string
        # readings above and before `subscript_base_lowering`'s blob fallback,
        # which is the only reading left at this point. `_refuse_frame_slot_element`
        # has the arithmetic and the placement argument; the short version is
        # that the blob's COUNT is offset 0 of the base, and offset 0 of a frame
        # is its first FIELD, so `w.d[0]` read `w.d` as a container and
        # answered 4 where the frame held 3 in its first slot.
        self._refuse_frame_slot_element("a subscript", e.obj)
        shape, width, signed, sub_why = M.subscript_base_lowering(
            self._cur_fn, e.obj, self._structs, self._functions, self._structs,
            element_kind_ok=element_kind_ok)
        if shape is None:
            raise CodegenError(sub_why)
        if shape == "load":
            # A POINTER subscript is `base + index*width` and a load of `width`
            # bytes — `p[i]` and `p.value()` are the same question, and this is
            # the half of the pair that used to fall through to the blob walk
            # and read the element COUNT out of the pointer itself. Measured
            # before the route existed: `p[0]` on a `Pointer[UInt8]` holding
            # "ab" returned -1879048144 (0x9002_2E68 = "ab" plus the next two
            # bytes of __TEXT) and the same spelling on a `malloc`'d buffer
            # exited 1 with no message, because the count there is 0. See
            # FORMAL_subscript_of_a_pointer_reads_a_blob_count and
            # `model.subscript_base_lowering`, which owns the decision.
            self._sub_width = width
            self._sub_signed = signed
            self._emit_expr(e.obj)                    # X0 = the address
            self.asm.emit(encode_stp_sp_pre(0, 2))    # save it
            self._emit_expr_to(e.index, "X1")         # X1 = index
            self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 0))   # X9 = base
            if width != 1:
                # The scale is emitted, not assumed: `base + i` is right for a
                # one-byte element and is the SECOND element for any other
                # width, which is the same trap `_offset_scale` refuses rather
                # than guesses on the dereference path.
                self.asm.emit(encode_movz_wd_imm(2, width))
                self.asm.emit(encode_mul_xd_xn_xm(1, 1, 2))
            self.asm.emit(encode_add_xd_xn_xm(9, 9, 1))  # X9 = &elem
            self.asm.emit(encode_mov_zr_xn(0, 9))
            self.asm.emit(encode_ldp_sp_post(0, 31))  # restore SP (clobbers X0)
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return
        # A COMPREHENSION is in this list for the same reason the container
        # literals are: it produces a blob of exactly the shape the walk below
        # reads (`[count][e0…]`, reserved before any generator runs). Without
        # it, `[i * 2 for i in [1, 2, 3]][2]` was REFUSED here and computed on
        # x86-64 — the two backends disagreeing about one program, which is
        # the one thing this pair may not do. A string base is not here
        # because it never reaches this gate: `_is_string_subscript` above
        # takes it as a byte load.
        # A SLICE is here for the same reason the comprehension is:
        # `xs[1:3][0]` materialises the slice blob (`_emit_slice`) exactly as a
        # bound slice does, and refusing it here while this backend's own
        # `in`/`not in` gate accepts `F.SliceExpr` was a two-backend
        # disagreement over one program — x86-64 computed it, and the
        # `subscript` conformance cases pin the agreement.
        obj_ok = type(e.obj) in (F.IdentExpr, F.CallExpr, F.ListExpr,
                                 F.TupleExpr, F.Comprehension, F.MemberExpr,
                                 F.SubscriptExpr, F.SliceExpr)
        if not obj_ok:
            raise CodegenError(
                "subscript base must be a list/tuple name or literal on "
                f"the formal arm64 path (got {type(e.obj).__name__})")
        self._sub_counter += 1
        sid = self._sub_counter
        fn = self.func_name
        oob_label = f"{fn}_sub{sid}_oob"
        skip_neg_label = f"{fn}_sub{sid}_skipneg"
        end_label = f"{fn}_sub{sid}_end"

        self._emit_expr(e.obj)                 # X0 = blob base
        self.asm.emit(encode_stp_sp_pre(0, 2)) # save base
        self._emit_expr_to(e.index, "X1")      # X1 = index
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 0))  # X9 = base
        self.asm.emit(encode_ldr_xt_xn_imm(2, 9, 0))   # X2 = count
        # Python-style negative index: if index < 0, index += count.
        self.asm.emit(encode_cmp_xn_imm(1, 0))
        self.asm.emit(encode_cset_xd_cond(3, "lt"))
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(skip_neg_label, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_xm(1, 1, 2))
        self.asm.label(skip_neg_label)
        # OOB unless count > index (unsigned — covers still-negative).
        self.asm.emit(encode_cmp_xn_xm(2, 1))
        self.asm.emit(encode_cset_xd_cond(3, "hi"))
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(oob_label, here_offset=-4)
        # addr = base + header + index * stride.  The stride is the BLOB's own
        # (`model.blob_elem_stride` off the base's kind), so a byte blob steps
        # one byte per element and every other blob steps a word — and
        # `_sub_width` is set from the same number, so the ADDRESS and the LOAD
        # out of it cannot disagree about how wide an element is.  That pairing
        # is the whole of the byte blob: a right address with a word load would
        # read seven bytes of whatever follows, which is the wrong answer rather
        # than a crash.
        #
        # The base's KIND is read ONCE, here, and both readers take it from this
        # local: the stride above and, below, the word the out-of-range message
        # calls the container.  Two calls to `_expr_str_kind` were two walks of
        # the same declarations, and the diagnostic must not be able to name a
        # different container than the one whose stride was emitted.
        obj_kind = self._expr_str_kind(e.obj)
        stride = M.blob_elem_stride(obj_kind)
        self._sub_width = stride
        # A byte blob's element is a `UInt8` (hence `LDRB`), and a word blob's
        # width is 8 where the extension choice does not arise.
        self._sub_signed = False
        self.asm.emit(encode_add_xd_xn_imm(4, 9, M.BLOB_HEADER_BYTES))
        if stride == 1:
            self.asm.emit(encode_add_xd_xn_xm(4, 4, 1))
        else:
            self.asm.emit(encode_add_xd_xn_xm_lsl3(4, 4, 1))
        self.asm.emit(encode_mov_zr_xn(0, 4))
        self.asm.emit(encode_ldp_sp_post(0, 31))  # restore SP (clobbers X0)
        self.asm.emit(encode_mov_zr_xn(0, 4))
        self._emit_b_to(end_label)
        self.asm.label(oob_label)
        # The check above is CORRECT and was always here; what this arm did not
        # do was SAY SO, and it was the only bounded stop on this path that did
        # not — every other one calls `_emit_overflow_diagnostic` first and names
        # the bound it hit.  Measured before the message, both architectures
        # identical: two in-range lines, then exit 1 with 0 bytes on stderr.
        self._emit_stop_diagnostic(
            M.subscript_out_of_range_message(
                M.spelled(e), M.subscript_container_name(e.obj, obj_kind)))
        self._emit_exit(1)
        self.asm.label(end_label)

    def _emit_subscript_store(self, target: F.SubscriptExpr, value) -> None:
        """`obj[index] = value` — evaluate addr once, then store.

        A STORE through a FLOAT pointee's element is answered only when the
        value's kind agrees with the pointee (`pointer_store_lowering`, the same
        check `p.value() = v` makes): a double's bits are the element's word,
        and an integer's are a denormal the element would read back as."""
        if M.subscript_float_element(self._cur_fn, target.obj, self._structs,
                                     self._functions):
            how, why = M.pointer_store_lowering(
                self._cur_fn, target, self._structs, self._functions,
                self._structs, value=value,
                class_of=self._printf_arg_conversion_class)
            if how is None:
                raise CodegenError(why)
            self._emit_expr(value)              # X0 = value
            self._emit_subscript_store_reg(target, 0, element_kind_ok=True)
            return
        self._emit_expr(value)                  # X0 = value
        self._emit_subscript_store_reg(target, 0)

    def _emit_subscript_store_reg(self, target: F.SubscriptExpr,
                                  reg: int, element_kind_ok: bool = False) -> None:
        """Store the value already in X{reg} into `target[index]`.

        Split from `_emit_subscript_store` so a caller that already HAS the
        value in a register — a tuple unpack popping its elements — does not
        have to invent an AST node to carry it. The address is computed once
        and survives the store, exactly as in the statement form.

        The VALUE is spilled across the address computation, and that is the
        whole point of this function. `_emit_subscript_addr` builds its answer
        in X0 out of X0..X4 and X9, so with `reg == 0` — which is what both
        callers pass, the statement form and the tuple unpack alike — the
        value was destroyed before the store and the ADDRESS is what got
        written: `xs[2] = 9` left a frame pointer at element 2, and reading it
        back printed that address as if it were the program's data. It built,
        it ran, and it disagreed with the x86-64 backend, which spills the
        value for exactly this reason. The spill is unconditional rather than
        special-cased on `reg == 0` because the register set the address
        computation clobbers is the backend's business, not this caller's.
        """
        # A STORE INTO A TUPLE is a TypeError in CPython and this gate is
        # what stops it being one here.  Asked FIRST, before the value is
        # spilled and before the address is computed, because the refusal costs
        # nothing and the spill is not free.  `_is_dict_key_subscript` is not
        # consulted for this: a dict store is correct and a dict is not a
        # tuple, so the two questions do not overlap.
        self._refuse_tuple_store(target)
        self.asm.emit(encode_stp_sp_pre(reg, 31))   # push the value
        if self._is_dict_key_subscript(target):
            # The one subscript whose store is not "compute an address and
            # store through it": `d[k] = v` INSERTS on a miss, so there is no
            # address to return and the value is written inside the lookup's own
            # arms (`_emit_dict_lookup_addr`). Everything before this — the
            # multi-index, type-index and string-index refusals — still runs,
            # because it goes through `_emit_subscript_addr` like every other
            # subscript.
            self._emit_subscript_addr(target, for_store=True)
            self.asm.emit(encode_ldp_sp_post(reg, 31))   # pop the value
            self.asm.emit(encode_mov_zr_xn(reg, 0))      # the assignment's None
            return
        self._emit_subscript_addr(target, for_store=True,
                                  element_kind_ok=element_kind_ok)  # X0 = address
        self.asm.emit(encode_stp_sp_pre(0, 2))      # save addr
        self.asm.emit(encode_mov_zr_xn(9, 0))       # X9 = addr
        # X5 is outside the set the address computation above uses, and
        # nothing is emitted between the load and the store. The value is at
        # [sp+16]: the addr pair pushed just above took [sp+0] and [sp+8].
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 16))  # X5 = value
        self._emit_subscript_store_at(9, 5)
        self.asm.emit(encode_ldp_sp_post(0, 31))    # pop addr
        self.asm.emit(encode_ldr_xt_xn_imm(reg, 31, 0))  # value back in X{reg}
        self.asm.emit(encode_ldp_sp_post(0, 31))    # pop value

    def _emit_float_subscript_aug(self, stmt, op: str) -> None:
        """`p[i] <op>= v` on a FLOAT pointee: the element's own double operation.

        The element is read as its bits, combined with the value through the FP
        unit (`_emit_float_op_on_vregs`), and stored back at the same address.
        The integer ALU is never used: it would add the PATTERNS, so `p[0] +=
        1.0` on a double 2.0 would store a number nobody wrote. The address is
        computed once, so an index with a call in it is evaluated once.

        Both operands must be doubles. `float_binary_refusal` is the one table
        that says which mixed pairs and which operators are refused, by name,
        for every binary form, so the augmented form reads it rather than
        keeping its own list.
        """
        target = stmt.target
        spelled_expr = (f"{M.spelled(target)} {stmt.op} "
                        f"{M.spelled(stmt.value)}")
        reason = M.float_binary_refusal(
            op, M.FLOAT_KIND, self._expr_str_kind(stmt.value), spelled_expr,
            left=target, right=stmt.value)
        if reason is not None:
            raise CodegenError(reason)
        # The element's own width, captured before the RHS can overwrite it (a
        # subscript on the right has its own `_sub_width`), and restored for
        # the store — the same discipline the integer form keeps.
        self._emit_subscript_addr(target, element_kind_ok=True)  # X0 = address
        width = self._sub_width
        self.asm.emit(encode_stp_sp_pre(0, 31))           # push addr
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 0))     # X9 = addr
        self._emit_subscript_load(0, 9)                   # X0 = old bits
        self.asm.emit(encode_stp_sp_pre(0, 31))           # push old
        self._emit_expr_to(stmt.value, "X1")              # X1 = value bits
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))     # X0 = old (re-load)
        self.asm.emit(encode_fmov_gpr_to_v(0, 0))         # D0 = old
        self.asm.emit(encode_fmov_gpr_to_v(1, 1))         # D1 = value
        self._emit_float_op_on_vregs(op)                  # X0 = old op value
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 16))    # X9 = addr
        self._sub_width = width
        self._emit_subscript_store_at(9, 0)
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))

    def _emit_subscript_aug(self, stmt) -> None:
        """`obj[index] <op>= value` — addr and old value evaluated once."""
        op = stmt.op[:-1] if stmt.op.endswith('=') and stmt.op != '==' \
            else stmt.op
        if M.subscript_float_element(self._cur_fn, stmt.target.obj,
                                     self._structs, self._functions):
            self._emit_float_subscript_aug(stmt, op)
            return
        ops = {"+": encode_add_xd_xn_xm,
               "-": encode_sub_xd_xn_xm,
               "*": encode_mul_xd_xn_xm,
               "&": encode_and_xd_xn_xm,
               "|": encode_orr_xd_xn_xm,
               "^": encode_eor_xd_xn_xm}
        want_shift = op in ("<<", ">>")
        if op not in ops and not want_shift:
            raise CodegenError(
                f"unsupported augmented operator {stmt.op!r} "
                f"(formal arm64 path supports + - * & | ^ << >>)")
        target = stmt.target
        # A `char *` base has no element type to add a number to, and the store
        # at the end of this routine writes THROUGH the base — so over a string
        # literal, which lives in a read-only __TEXT page, `s[0] += 1` built an
        # image that died on SIGBUS on the assignment. Measured on this tree
        # before the check existed. The plain-name path above already asked
        # `model.string_binary_refusal` for exactly this question and this one
        # did not, which is the same "a second emitter that never went through
        # the check" shape `s += t` was; x86-64's twin asks it as well, so the
        # two architectures now refuse the same source for the same stated
        # reason instead of one crashing and one declining.
        reason = M.string_binary_refusal(
            op, self._expr_str_kind(target),
            self._expr_str_kind(stmt.value), spelled_op=stmt.op)
        if reason is not None:
            raise CodegenError(reason)
        # `&`/`-`/`^` between two BLOBS are set algebra and the shared gate now
        # DEFERS them, but a subscript TARGET is an element, not a whole set
        # variable: there is no fresh-blob lowering to store back here, and
        # without this the deferral would let `a[0] &= b` reach the integer ALU
        # as two blob addresses — the exact wrong answer the gate exists for.
        if op in M.SET_ALGEBRA_OPS and (
                M.container_operand_is_blob(self._expr_str_kind(target))
                or M.container_operand_is_blob(self._expr_str_kind(stmt.value))):
            raise CodegenError(M.set_algebra_refusal(
                op, M.spelled(target), M.spelled(stmt.value),
                self._expr_is_set_like(target),
                self._expr_is_set_like(stmt.value), backend_has_emitter=False))
        self._emit_subscript_addr(target)
        # The element's width and sign belong to the TARGET, and the RHS below
        # can itself be a subscript (`q[0] += r[1]`) whose address computation
        # overwrites `_sub_width`/`_sub_signed`. The store at the end would then
        # write at the RHS's width — eight bytes into a `Pointer[Int32]` — so the
        # two are captured here, after the target's address is decided and
        # before anything else can run, and restored before the store.
        width = self._sub_width
        self.asm.emit(encode_stp_sp_pre(0, 31))   # push addr (X0, XZR)
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 0))  # X9 = addr
        self._emit_subscript_load(0, 9)           # X0 = old, at the element's width
        self.asm.emit(encode_stp_sp_pre(0, 31))   # push old (stack: old, addr)
        self._emit_expr_to(stmt.value, "X1")      # X1 = value
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))  # X0 = old (re-load)
        if want_shift:
            # As above: the thing being shifted decides the fill, and for a
            # subscript target that is the ELEMENT, which is what `target`
            # types as.
            self._emit_shift_reg(op, signed=cmp_signed(
                M.shift_signedness(self._ttype(target))))
        else:
            self.asm.emit(ops[op](0, 0, 1))       # X0 = old op value
        # addr is at [SP+16] after the two pushes.
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 16))
        self._sub_width = width                   # the TARGET's, not the RHS's
        self._emit_subscript_store_at(9, 0)
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))

    def _emit_len(self, e: F.CallExpr) -> None:
        """`len(x)` — a blob's count field, or a string's `strlen`.

        A builtin, and it has to be intercepted here for the same reason
        `range` is: nothing else on this path knows the name. Left to the
        extern path it became a BL against a symbol `len` that libSystem does
        not define, so the image built and then aborted in the loader with
        "Symbol not found: _len" (or, where a `len` happened to exist, called
        it and returned whatever was in the result register).

        TWO lowerings, chosen by `model.len_operand_lowering` on the operand's
        kind, and the choice is the model's so the two architectures cannot
        make it differently:

          BLOB   the blob is `[count:i64][elem0]...` (see _emit_list) and a
                 list value IS its address, so this is one load from offset 0
                 — no traversal.

          STRING a string is a bare `char *` to NUL-terminated bytes, so its
                 length is not a field but a COMPUTATION: `strlen` is the
                 length of a NUL-terminated `char *` by definition. Same libc
                 call `endswith`, `count` and `f.write(s)` already make here.

        The string half used to be a refusal, and the refusal was narrower than
        the bug: it fired on a SYNTACTIC `StringLiteral` and on an identity
        type-constructor, and for every other shape it fell through to the
        count-field load — which for a `char *` reads the first eight
        CHARACTERS. Measured on this backend and on x86-64, `len(m)` where
        `m = "hello"` returned 1819043176 (0x6C6C6568, `hell` little-endian),
        and `len("  hi".lstrip())` returned 536897896 (0x20006869, `hi` plus
        the trimmed spaces). Both built, both ran, both were wrong.

        So the unclassified case is now a REFUSAL naming itself rather than a
        read, which is the third row of `len_operand_lowering` and the reason
        it exists: there is no shape for which reading offset 0 is right unless
        the source has said what the operand holds.

        THE THIRD ROW, and it is `model.string_codepoint_verdict` rather than
        this function: a `strlen` counts BYTES and Python's `len()` counts
        CHARACTERS, which are the same number only for ASCII.  Measured on this
        backend and on x86-64, all of it building and running with exit 0:
        `len("héllo")` answered 6 where CPython says 5, `len("日本")` answered
        6 where CPython says 2, and `len("a\U0001F600b")` answered 6 where
        CPython says 3.  Two answers and neither is a machine operation:
        a literal's text is known HERE, so the character count is a folded
        immediate, and an operand whose bytes the build cannot see is refused
        by name rather than given the byte count — which is the whole of the
        TEXT ENCODING block in `model.py` and the reason it is asked from both
        backends rather than decided here.
        """
        args = list(e.args)
        if len(args) != 1 or e.kwargs:
            raise CodegenError(
                f"len() takes exactly one argument on this path "
                f"(got {len(args) + len(e.kwargs)})")
        operand = args[0]
        # A `.conversion`'s text has no length to answer: `None` has none
        # in CPython and its spelling is four characters, so the strlen
        # row below would answer 4 for the no-conversion case (and the
        # codepoint verdict behind it would refuse with a sentence about
        # unseen bytes, false about a value this build spelled). Refused
        # by name, ahead of both.
        if self._is_template_conversion_value(operand):
            raise CodegenError(M.template_conversion_refusal(
                operand, "measured with len()"))
        how = M.len_operand_lowering(self._expr_str_kind(operand), operand)
        if how is None:
            slot = self._slot_declared_annotation(operand)
            raise CodegenError(M.len_refusal(
                self._expr_str_kind(operand), M.spelled(operand),
                slot[0] if slot else None,
                slot[1] if slot else None))
        if how == M.LEN_FROM_STRLEN:
            verdict, folded = M.string_codepoint_verdict(
                f"len({M.spelled(operand)})", operand, M.spelled(operand))
            if verdict is None:
                raise CodegenError(folded)
            if verdict == M.LEN_FROM_CODPOINT_FOLD:
                # `_emit_mov_imm` rather than a bare `MOVZ`: it is this
                # backend's one wide-immediate materialiser (MOVZ + MOVK), and
                # a character count is a length, so truncating one to sixteen
                # bits would be a wrong answer in a program long before it was
                # a plausible one.
                self._emit_mov_imm("X0", int(folded))
                return
            self._emit_expr(operand)          # X0 = the char *
            self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
            return
        self._emit_expr(operand)
        # X0 holds the blob address; the count is its first 8 bytes.
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))

    def _emit_text_builtin(self, e: F.CallExpr, name: str) -> None:
        """`ord(x)` / `chr(n)` / `hash(s)` — ord folds, chr folds for small ASCII literals, hash refused.

        Delegation and nothing else: `model.ord_fold`/`model.chr_fold` decide
        answers that exist and `model.text_builtin_refusal` words the others.
        """
        args = list(e.args or [])
        if getattr(e, "kwargs", None):
            raise CodegenError(M.text_builtin_refusal(
                name, list(e.args or [])))
        if name == "ord":
            fold = M.ord_fold(args)
            if fold is not None:
                self._emit_mov_imm("X0", fold)
                return
            raise CodegenError(M.text_builtin_refusal(name, args))
        if name == "chr":
            s = M.chr_fold(args)
            if s is not None:
                self._emit_expr(F.StringLiteral(s))
                return
            raise CodegenError(M.text_builtin_refusal(name, args))
        fold = M.ord_fold(args) if name == "ord" else None
        if fold is not None:
            self._emit_mov_imm("X0", fold)
            return
        raise CodegenError(M.text_builtin_refusal(name, args))

    def _emit_text_conversion_literal(self, e: F.CallExpr) -> bool:
        """`str(<integer literal>)` / `repr(<integer literal>)` — fold or decline.

        The literal's decimal text, interned like any string literal: no
        buffer, no pointer arithmetic, same on both architectures. Returns
        False for every other shape — `str(n)` of a RUN-TIME integer stays
        refused downstream (`model.string_conversion_refusal`), because
        formatting needs a buffer that outlives the call, which this path
        does not have. Named in `model.EMITTER_BUILTINS` for both names, so
        the table's suffix is a method both emitters define rather than a
        spelling only the dispatch chain knows."""
        if len(e.args or []) != 1 or getattr(e, "kwargs", None):
            return False
        lit = M.integer_literal_text(e.args[0])
        if lit is None:
            return False
        self._emit_expr(F.StringLiteral(lit))
        return True

    # ── print ────────────────────────────────────────────────────────────

    # ── what a value is, for the paths that must decide before emitting ──

    def _expr_str_kind(self, expr):
        """What `expr` holds: "str", "int", "float64", or None if undecidable.

        Three sources, and `_string_vars` WINS where they disagree. It is
        flow-sensitive and tracks what the emission of this very function has
        bound so far, so it is strictly better informed than the whole-function
        `ValueKinds`; the whole-function map is what covers the shapes
        `_note_binding` does not see (a parameter's annotation, a function's
        return type, a subscript's element kind). A `comptime` binding is the
        third source and it is neither: `ValueKinds` never scans a
        `comptime NAME = …` statement, so a folded binding reached this as an
        unclassified read — and a STRING one, which `_emit_comptime_read`
        materializes as the interned literal, was then emitted as an INTEGER,
        differently on each architecture. The binding is a compile-time
        constant the emission already holds, so what it holds is known rather
        than guessed; `model.comptime_val_kind` is the one reader of it.

        Named for what it answers rather than for the first caller: `print`,
        the method-receiver guard and `_note_binding` all need the same
        question, and three copies of this precedence rule is three chances for
        one of them to decide that a `char *` is a number.

        `_compr_scopes` is consulted LAST and only for a bare name, and it is
        the answer rather than a fallback while it is in force: a comprehension
        has its own scope in Python 3, so `var x = 5` beside `[x for x in
        ["a", "b"]]` does not make the two bindings disagree, and a site inside
        the comprehension must see the loop variable and not the outer `x`.
        Measured on both architectures, `[x for x in ["p", "", "q"] if x]`
        returned 3 elements where CPython returns 2: the comprehension's `x`
        was in no kind map at all, so `if x:` fell to `TRUTHY_NONZERO` and
        tested the ADDRESS of the empty string for zeroness."""
        # A Template's `strings[i]` and `.expression` are `char *` words; asked
        # first, because the shapes are Template-rooted and no name table holds
        # them (`_template_field_kind`).
        tkind = self._template_field_kind(expr)
        if tkind is not None:
            return tkind
        # A name bound to a `.conversion` read holds that read's text:
        # it classifies as a string (so `%s`, `print` and a string `==`
        # take it), and `_is_template_conversion_value` is what still
        # refuses the None-sensitive questions for it. Asked here, ahead
        # of every other name table, because `_note_binding` clears the
        # string mark for a MemberExpr RHS — without this arm `c` bound
        # from a conversion would classify as an integer and `%s` of it
        # would be refused as a number wrapping an address.
        if isinstance(expr, F.IdentExpr) \
                and expr.name in self._conversion_vars:
            return M.STR_KIND
        try:
            if isinstance(expr, F.SubscriptExpr):
                try:
                    if M.string_element_fold(expr.obj, expr.index, getattr(self, "_printf_arg_text", None)) is not None:
                        return M.STR_KIND
                except Exception:
                    pass
        except Exception:
            pass
        if isinstance(expr, F.MemberExpr):
            key = _member_slot_key(expr)
            if key is not None and key in self._string_vars:
                return M.STR_KIND
        elif isinstance(expr, F.IdentExpr):
            if expr.name in self._string_vars:
                return M.STR_KIND
            bound = M.comptime_val_kind(self._comptime_vals, expr.name)
            if bound is not None:
                return bound
        return self._vkinds.kind_of(expr, scopes=self._compr_scopes)

    def _expr_is_fd(self, expr) -> bool:
        """True when `expr` is known to be a FILE DESCRIPTOR.

        The one fact the KIND cannot carry. A descriptor is an int, so
        `ValueKinds` calls it `int` and is right to — but `write(2)` needs more
        than "a number", it needs "a number open(2) handed back", and nothing
        but where the word was bound says so. `_fd_vars` is the whole test: a
        name bound from `open` in an earlier statement of this very function,
        and its aliases (`_note_binding`).

        Two shapes are deliberately NOT covered, and both refuse rather than
        guess:

        * A FRAME SLOT. Proving a field holds a descriptor is cross-field flow,
          which is the hand-off question and not this one, so `self._fd.write(s)`
          refuses with the receiver's SHAPE in the message rather than being
          lowered on the strength of a name it does not have.
        * A CALL RESULT, and this arm was here for a long time as a stated
  non-coverage — "so `open(p, "w").write(s)` refuses … because a method on a
  call result never reaches this code at all". **It was not a refusal: the
  method arm was not taken, so the chain reached the extern path as the C
  library's `write(2)` on whatever the argument registers held, and the program
  built, exited 0, printed its next line and wrote nothing.** `_is_value_receiver`
  now answers True for a `CallExpr` (see its own docstring), so the method call
  reaches here at all, and `model.is_open_call` — which already answers the
  DESCRIPTOR question for this spelling — is what makes this arm fire rather
  than refuse. The earlier note's other half still stands: the RECEIVER also has
  to be lowered by whatever emits the call, which is `_emit_open`, and it is."""
        if isinstance(expr, F.CallExpr):
            return M.is_open_call(expr)
        if isinstance(expr, F.IdentExpr):
            return expr.name in self._fd_vars
        if isinstance(expr, F.MemberExpr):
            key = _member_slot_key(expr)
            return key is not None and key in self._fd_vars
        return False

    def _print_call(self, args: list):
        """`(format, operands)` for a `print` of `args`.

        TWO LINES OF DELEGATION, and `model.print_call_spelling` is where the
        decision and every reason for it live: which operand is a fragment and
        which is a value, that a `bool` is `True`/`False` rather than the word's
        own `1`/`0`, that `None` is the four characters rather than a `0`, that a
        `bytes` literal is CPython's `repr()` of it, and the four shapes this
        path refuses with a sentence that says what CPython prints. This method
        was the whole of that once, and `x86_64_codegen.py` had the same method
        again — two copies of a rendering rule is how two architectures come to
        print one program differently, and before the move both of them printed
        `1` for `True`.

        The three facts only an emitter has are passed as hooks: this backend's
        flow-sensitive `_expr_str_kind`, its own signedness for `_ttype`, and
        `ValueKinds.no_value_callee_of` for the value this path cannot carry."""
        return M.print_call_spelling(
            args,
            no_value_callee=self._vkinds.no_value_callee_of,
            kind_of=self._expr_str_kind,
            is_signed=lambda a: cmp_signed(self._ttype(a)),
            is_bool=self._print_operand_is_bool,
            is_none=self._vkinds.is_none_value,
            is_bytes=self._vkinds.is_bytes_value,
            backend="arm64")

    def _print_operand_is_bool(self, e) -> bool:
        """Whether `print` must render `e` as `True`/`False`.

        `model.bool_valued_shape` covers the three shapes that are bools
        whatever any declaration says (a literal, a comparison, a `not`), and
        `ValueKinds.is_bool_value` covers a NAME a signature or a statement of
        this function declared `Bool`. Two shapes are left, and both need the
        EMITTER's tables rather than the model's — which is why they are here
        and not in `is_bool_value`:

          * a CALL to a function of this module, whose declared return type is
            `formal/arm64_codegen.py`'s own `_functions` table to read. The
            model cannot: `formal/build.py` lifts a method to one flat name
            (`Box.put`), so only the emitter knows which flat name is a `Bool`
            one;
          * a FIELD read, whose declared type is a fact about the STRUCT —
            `_frame_candidates` and `_structs`, the same tables
            `_declared_kind_for` reads, and for the same reason.

        False is the answer for everything else, and False here is not "is an
        integer": it is "this build does not say it is a bool", which leaves the
        operand to be printed as the number it is, exactly as before."""
        if M.bool_valued_shape(e):
            return True
        if isinstance(e, F.IdentExpr):
            return bool(self._vkinds.is_bool_value(e))
        if isinstance(e, F.CallExpr):
            fn = self._functions.get(M._flat_callee(e) or "")
            if fn is None:
                return False
            return M.annotation_is_bool(getattr(fn, "return_type", None),
                                        BOOL_TYPE_NAMES)
        if isinstance(e, F.MemberExpr):
            root = e.obj
            if not isinstance(root, F.IdentExpr):
                return False
            cands = self._frame_candidates.get(root.name) or []
            if not cands:
                return False
            return M.frame_slot_field_is_bool(cands, e.member,
                                             BOOL_TYPE_NAMES)
        return False

    def _printf_arg_is_text(self, arg):
        """True / evidence / None: does this `printf` vararg hold text.

        Delegation, and nothing else: `model.printf_arg_text_evidence` is the
        decision, so x86-64's copy of this method cannot come to disagree with
        this one about what a format string means. What is passed in is the
        three facts only an emitter has — this function's `ValueKinds`, the
        flow-sensitive `_expr_str_kind`, and the one-field candidates
        `formal/build.py` published for the function (`None` for a name the FRAME
        table owns, which is the precedence `_seed_one_word_bindings` states:
        a name in both tables is a name with two layouts and the frame one is
        the truth).
        """
        return M.printf_arg_text_evidence(
            arg, self._vkinds,
            is_text=lambda e: M.string_operand_is_string(self._expr_str_kind(e)),
            one_word_text=lambda name: (
                None if name.name in self._frame_holders else
                M.one_word_value_text_evidence(
                    self._one_word_candidates.get(name.name),
                    TYPE_NAMES, STRING_TYPE_NAMES, self._structs)),
            container_of=lambda e: self._vkinds.kind_of(e))

    def _printf_arg_text(self, arg):
        """The DECODED TEXT of a `printf` vararg, or None when unseen."""
        t = M.string_literal_text(arg)
        if t is not None:
            return t
        try:
            import fire_compiler as F
            if isinstance(arg, F.IdentExpr):
                name = arg.name
                try:
                    if name in self._text_vals():
                        cv = self._text_vals()[name]
                        if isinstance(cv, str):
                            return cv
                        t2 = M.string_literal_text(cv)
                        if t2 is not None:
                            return t2
                        try:
                            if hasattr(cv, 'value') and isinstance(getattr(cv, 'value'), str):
                                return cv.value
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception:
            pass
        return None

    def _printf_arg_conversion_class(self, arg):
        """`"float"` / `"int"` / `"container"` / None — see
        `model.printf_arg_float_evidence`.

        The third hook of `model.printf_format_refusal`, and the same two facts
        the other two ask for: this function's `ValueKinds` and the flow-
        sensitive `_expr_str_kind`. The DECISION about which conversions
        disagree with which operand is the model's, so x86-64's copy of this
        method cannot come to disagree with this one about what `%d` means — it
        can only be edited in one place.
        """
        return M.printf_arg_float_evidence(
            arg, self._vkinds,
            is_float=lambda e: self._expr_str_kind(e) == M.FLOAT_KIND)

    def _printf_arg_container_kind(self, arg):
        """The operand's own KIND, or None — the evidence `printf_container_
        conversion_refusal` reads.

        The fourth hook of `model.printf_format_refusal`, and the one fact it
        needs that the model cannot derive: this function's `ValueKinds`. A
        container's kind is what says its one word is a blob's ADDRESS, so the
        decision about which conversions may not read it as a number is the
        model's, and this method is the same two lines arm64 and x86-64 both
        write. None when there is no `ValueKinds` to ask, which is the
        permissive direction the other hooks take and never refuses.
        """
        return None if self._vkinds is None else self._vkinds.kind_of(arg)

    def _refuse_word_position_kind_mismatch(self, name, e: F.CallExpr) -> None:
        """Raise when an argument's kind contradicts the callee's OWN annotation.

        A no-op for every callee this image does not declare (a C symbol has no
        `params` to contradict), and for any argument position the callee's
        parameter list cannot be lined up with — a receiver, a keyword, a
        varargs. Both are the permissive direction and both are the reason this
        is safe to add to a path with 664 stdlib files behind it: **it can only
        fire where the source contradicts itself.**

        **The receiver is dropped rather than counted**, because
        `method_function_name` lifts `Box.put` to one flat name and its `params`
        still carry `self` in position 0 while `b.put(1, 2)`'s `args` do not. A
        misalignment there would compare 1.0 against `self` and 2.0 against the
        first REAL parameter — which can refuse a correct program, so the
        receiver is removed by name and only a name that is not there is
        left misaligned (and then the check simply claims nothing).

        Asked beside `_refuse_unusable_printf_format` rather than inside it
        because it is a different rule about a different half of the call: that
        one reads the FORMAT and this one reads the callee's DECLARATION, and
        neither can answer for the other. The decision and the words are
        `model.call_argument_kind_refusal`, read by x86-64 from the same one, so
        the two architectures cannot disagree about what `g(d)` means.
        """
        callee = self._functions.get(name)
        if callee is None:
            return
        params = list(getattr(callee, "params", None) or [])
        if params and params[0][0] == "self":
            params = params[1:]
        if not params:
            return
        reason = M.call_argument_kind_refusal(
            name, list(e.args or ()), [p[1] for p in params],
            self._printf_arg_conversion_class, TYPE_NAMES)
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_foreign_bytes_into_text_parameter(self, name, e: F.CallExpr) -> None:
        """Raise when KERNEL BYTES are passed into a parameter the callee `len`s.

        The `FOREIGN_BYTES_KIND` kind is attached to the expression that read the
        kernel's bytes and not to the word, so it is dropped the moment a value
        crosses a call boundary: the DIRECT `len(x)` is refused, and
        `def nchars(s: String): return len(s)` emitted a `strlen` that answered
        6 for `héllo` where CPython answers 5. This is the call boundary's half
        of that refusal, and the decision and the words are
        `model.foreign_bytes_into_text_parameter_refusal`, read by x86-64 from
        the same one, so the two architectures cannot disagree about one call.

        A no-op unless the callee is a function THIS image declares and its body
        indeed measures the parameter as text — directly, or through the
        transitive closure `model.text_measured_parameters` computes over the
        image's calls — so it can only fire where a kernel string is handed to
        a `len`, which is exactly the wrong answer it exists to stop. The
        RETURNED spelling (`def ident(s): return s`, then `len(y)`) is carried
        by `ValueKinds` through `_callee_returned_parameter` instead, because
        the wrong answer there is at the caller's `len` and not at this call.
        """
        callee = self._functions.get(name)
        if callee is None:
            return
        if self._text_measured is None:
            self._text_measured = M.text_measured_parameters(
                self._functions.values())
        reason = M.foreign_bytes_into_text_parameter_refusal(
            name, callee, list(e.args or ()), self._expr_str_kind,
            measured=self._text_measured.get(name))
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_return_annotation_kind_mismatch(self, value) -> None:
        """Raise when this function returns a double under an integer annotation.

        The SECOND consumer of a `Float64` in integer position, and the one that
        makes the kind hook load-bearing rather than cosmetic: `func_kind`
        reads a callee's DECLARED return type first, so `def f() -> Int:
        return h()` looks like an integer producer to every consumer of the
        call and is holding a bit pattern. Measured on both architectures it
        printed 3.9 as a decimal.

        Asked at the `ReturnStmt` in `_emit_stmt`, where `self._cur_fn` is this
        function and its annotation is one attribute read. **The annotation is
        the only evidence** — an unannotated `return h()` may well be an integer
        this build cannot see, so nothing is claimed without it — and the words
        are `model.return_annotation_kind_refusal`, shared with x86-64.
        """
        fn = self._cur_fn
        ann = getattr(fn, "return_type", None)
        if not ann:
            return
        reason = M.return_annotation_kind_refusal(
            fn.name, ann, value, self._printf_arg_conversion_class, TYPE_NAMES)
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_unusable_printf_format(self, name, e: F.CallExpr) -> None:
        """Raise when `e`'s FORMAT cannot be used, for any of its reasons.

        A no-op for every callee the model's set does not name, and for a call
        whose format is not a LITERAL: a format in a variable cannot be scanned.
        Both are the model's decision rather than this one's — it is asked with
        the callee name, the format and the arguments and answers for itself, so
        x86-64's copy of this method is two lines of delegation and the two
        cannot come apart.

        The reasons are a `%s` conversion handed something that is not text, a
        conversion with no argument behind it, a WIDTH on a non-ASCII `%s`, a
        conversion whose class disagrees with its operand's kind, and a NUMBER
        conversion handed a CONTAINER; which one is reported when more than one
        could apply is `printf_format_refusal`'s decision too.

        **The format text handed over is the DECODED one**, and that is not a
        tidiness: `fire_compiler.decoded_literal` is what `_intern_string` runs
        on, so it is what the format bytes will be at the call — and a `%` can
        ARRIVE from an escape. `printf("\\x25s", 5)` is `printf("%s", 5)` at run
        time, and handing this check the raw body `\\x25s` finds no conversion in
        it at all. The pre-existing `%s` refusal had that hole; the decode
        closes it, and it is the same decode-then-transform order
        `model.print_literal` states its own reason for.
        """
        args = list(e.args or [])
        idx = M.printf_format_arg_index(name)
        fmt = args[idx] if idx is not None and idx < len(args) else None
        reason = M.printf_format_refusal(
            name, F.decoded_literal(fmt) if isinstance(fmt, F.StringLiteral)
            else None,
            args[idx + 1:] if idx is not None else args[1:],
            self._printf_arg_is_text, self._printf_arg_text,
            self._printf_arg_conversion_class,
            self._printf_arg_container_kind,
            conversion_of=self._is_template_conversion_value)
        if reason is not None:
            raise CodegenError(reason)

    def _print_kwargs(self, e: F.CallExpr):
        """`print`'s `sep=` / `end=` / `file=` / `flush=`, as (sep, end, flush).

        **Two lines of delegation**, and `M.print_kwargs`'s docstring is where
        the decision and its reasons are: `flush=` is answered there (the
        largest `codegen-refused` family in this repository's own source, per
        the 2026-10-03 proof-coverage census, §0.2), and the rule
        that the keyword is dispatched BEFORE its value is inspected is what
        stops a bool from being refused with a sentence about `sep`."""
        return M.print_kwargs(e, "arm64")

    def _emit_print(self, e: F.CallExpr) -> None:
        """`print(...)` — a real call to the C library's `printf`.

        Not a stub and not a dropped call: the format string is built here out
        of what each operand statically is, and the operands themselves are
        passed as `printf`'s varargs, so what lands on stdout is what the
        source says. Left to the extern path this was `BL _print`, which is not
        a C symbol: the image built and then aborted in the loader with
        "Symbol not found: _print", which is how the most ordinary program in
        the tree failed to run.

        `print()` with no arguments still prints a blank line, and the call's
        value is `None` — the format string's `%`-count is zero, so printf
        reads no varargs and the register state afterwards is irrelevant.

        **`flush=True` IS A REAL `fflush` AND NOT A DROPPED KEYWORD**, after the
        `printf`: the one thing a formal image cannot see by not flushing is a
        program whose output has not reached the pipe yet, which is a missing
        line rather than a wrong one. `fflush(NULL)` is the C library's own
        "every stream"; there is exactly one stream this model writes, which is
        the fact `print(file=…)`'s refusal is stated on (`M.print_kwargs`)."""
        sep, end, flush = self._print_kwargs(e)
        frags, operands = self._print_call(list(e.args))
        fmt = M.print_format(frags, sep, end)
        # The float-repr buffers, ONE reservation per print call, made HERE
        # rather than in the operand: this block sits ABOVE everything
        # `_emit_call` then does — the 16-byte argument spill each operand
        # takes, the printf's variadic area, and a nested `print` inside an
        # operand's own expression, all of which push and pop strictly below
        # the current SP and so cannot land in it. A buffer the operand
        # reserved for itself would sit BELOW the next operand's spill, and
        # the fixed-count pop walk reads a 64-byte reservation as two slots —
        # measured: the format string's slot came back holding the repr's
        # ASCII bytes and the printf read a pointer into its own output.
        # `n_floats` comes off `operands`, the very list the call below
        # evaluates, and the release after the `printf` (and `fflush`) is
        # this same count, so the block's lifetime is the call's.
        n_floats = sum(1 for o in operands if isinstance(o, M.FloatPrintOperand))
        if n_floats:
            self.asm.emit(encode_sub_xd_xn_imm(31, 31, 64 * n_floats))
        self._emit_call(F.CallExpr(func=F.IdentExpr(name="printf"),
                                   args=[F.StringLiteral(fmt)] + operands))
        if flush:
            self._emit_call(F.CallExpr(func=F.IdentExpr(name="fflush"),
                                       args=[F.IntLiteral(0)]))
        if n_floats:
            self.asm.emit(encode_add_xd_xn_imm(31, 31, 64 * n_floats))

    # ── `print` of a float: the backend's half of the shared decision ──────
    #
    # `model.print_call_spelling` made the DECISION — a float renders through
    # a `%s` whose operand is a `FloatPrintOperand`, and the one helper that
    # computes CPython's spelling lives at `M.FLOAT_REPR_SYMBOL` — and this
    # method pair is the ARM half of the branch and the buffer, the machine
    # part only this backend can spell. The algorithm is the validated one
    # (shortest-round-trip decimal spelling): the
    # specials from the bits, then `%.*g` at the smallest precision n that
    # parses back to the same 64 bits (a `snprintf`/`strtod` round trip),
    # laid out in CPython's own notation — scientific iff E >= 16 or
    # E <= -5, so `1e16` and `1e-4` are the switch points — with `-0.0`
    # coming out of the same reader rather than a special case.

    def _emit_float_repr_helper(self) -> None:
        """Emit the `FLOAT_REPR_SYMBOL` helper, once, after the function bodies.

        `char *f(double_bits X0, char *out X1) -> out`. The frame is 112
        bytes: the saved FP/LR pair at the top, then the working set —
        the 32-byte `snprintf` buffer, the 17 significant digits, `strtod`'s
        end pointer, and the four words that must survive the `snprintf` and
        `strtod` calls (every caller-saved register the calls clobber is
        reloaded from here rather than kept live across them):

          [sp+0..15]   saved FP/LR     [sp+16..47]  snprintf buffer
          [sp+48..64]  significant digits   [sp+64..71] endptr
          [sp+72..79]  a_bits           [sp+80..87]  out
          [sp+88..95]  bits             [sp+96..103] sign
        """
        a = self.asm
        a.label(M.FLOAT_REPR_SYMBOL)
        a.emit(encode_stp_sp_pre(29, 30, 112))
        a.emit(encode_str_xt_xn_imm(0, 31, 88))      # [sp+88] = bits
        a.emit(encode_str_xt_xn_imm(1, 31, 80))      # [sp+80] = out
        a.emit(encode_lsr_xd_xn_imm(12, 0, 63))      # x12 = sign
        a.emit(encode_lsl_xd_xn_imm(13, 12, 63))
        a.emit(encode_sub_xd_xn_xm(11, 0, 13))       # x11 = a_bits
        a.emit(encode_str_xt_xn_imm(11, 31, 72))
        a.emit(encode_str_xt_xn_imm(12, 31, 96))     # sign
        # The specials live at the 0x7ff exponent of a_bits (the sign bit out,
        # so the compare sees the 11-bit field only): one unsigned compare
        # splits the finite values from the infinities and NaNs, and the
        # mantissa splits those two — a zero mantissa at the top exponent is
        # the ±inf the sign decides, a nonzero one is the `nan` CPython
        # spells with no sign. (Reading the field out of x0, the sign IN,
        # misclassed every negative finite value: its sign bit sat in the
        # compare's top bit.)
        a.emit(encode_lsr_xd_xn_imm(14, 11, 52))   # x14 = exponent
        a.emit(encode_cmp_xn_imm(14, 0x7ff))
        a.emit(encode_b_cond("cc", 0))
        a.emit_label_rel("fr_zero_or_general", -4)
        a.emit(encode_lsl_xd_xn_imm(15, 14, 52))   # x15 = exponent << 52
        a.emit(encode_sub_xd_xn_xm(15, 11, 15))    # x15 = mantissa
        a.emit(encode_cbz_xn(0, 15))
        a.emit_label_rel("fr_inf", -4)
        # NaN — CPython spells it `nan`, with no sign.
        self.asm.emit_adrp_add(16, self._intern_string("nan"))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy", -4)
        a.label("fr_zero_or_general")
        a.emit(encode_cmp_xn_imm(11, 0))
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("fr_zero", -4)
        a.emit(encode_b(0))
        a.emit_label_rel("fr_general", -4)
        a.label("fr_inf")
        a.emit(encode_cbz_xn(0, 12))
        a.emit_label_rel("fr_inf_pos", -4)
        self.asm.emit_adrp_add(16, self._intern_string("-inf"))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy", -4)
        a.label("fr_inf_pos")
        self.asm.emit_adrp_add(16, self._intern_string("inf"))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy", -4)
        a.label("fr_zero")
        a.emit(encode_cbz_xn(0, 12))
        a.emit_label_rel("fr_zero_pos", -4)
        self.asm.emit_adrp_add(16, self._intern_string("-0.0"))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy", -4)
        a.label("fr_zero_pos")
        self.asm.emit_adrp_add(16, self._intern_string("0.0"))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy", -4)
        # Copy a NUL-terminated string at x16 onto the out buffer. x9 is the
        # out address and the cursor moves x15, so the copy advances the
        # cursor rather than the return value.
        a.label("fr_copy")
        a.emit(encode_ldr_xt_xn_imm(9, 31, 80))      # x9 = out
        a.emit(encode_mov_zr_xn(15, 9))              # x15 = cursor
        a.label("fr_copy1")
        a.emit(encode_ldr_xt_xn_imm(8, 16, 0))   # byte, in a word
        a.emit(encode_sxtb_wd_wn(8, 8))
        a.emit(encode_strb_wd_wn(8, 15, 0))
        a.emit(encode_cbz_xn(0, 8))
        a.emit_label_rel("fr_ret", -4)
        a.emit(encode_add_xd_xn_imm(15, 15, 1))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_copy1", -4)
        a.label("fr_ret")
        a.emit(encode_ldr_xt_xn_imm(0, 31, 80))      # x0 = out
        a.emit(encode_ldp_sp_post(29, 30, 112))
        a.emit(encode_ret())

        # ── the general path ───────────────────────────────────────────────
        #
        # The scan: n = 1..17, `snprintf(buf, 32, "%.*g", n, a)` and then
        # `strtod` of the same buffer, and the winner is the first n whose
        # parse comes back to the same 64 bits. The variadic tail is the
        # Apple arm64 area — unnamed arguments at [SP + 8i] ascending, the
        # convention `_emit_variadic_area` spells — so `n` is a word there
        # and `a` the double's bit pattern beside it.
        a.label("fr_general")
        a.emit(encode_movz_xd_imm(13, 1))            # x13 = n = 1
        a.label("fr_scan")
        a.emit(encode_add_xd_xn_imm(0, 31, 16))      # x0 = buf
        a.emit(encode_movz_xd_imm(1, 32))            # x1 = size
        self.asm.emit_adrp_add(2, self._intern_string("%.*g"))
        a.emit(encode_str_xt_xn_imm(13, 31, 104))    # n, frame slot: x13 is caller-saved and both calls clobber it
        a.emit(encode_sub_xd_xn_imm(31, 31, 64))     # variadic area
        a.emit(encode_str_xt_xn_imm(13, 31, 0))      # [area+0] = n
        a.emit(encode_ldr_xt_xn_imm(11, 31, 136))    # a_bits, frame is +64
        a.emit(encode_str_xt_xn_imm(11, 31, 8))      # [area+8] = a
        a.emit_extern_bl("snprintf")
        self._float_repr_call_addrs.append(a.extern_refs[-1][1])
        a.emit(encode_add_xd_xn_imm(31, 31, 64))
        a.emit(encode_add_xd_xn_imm(0, 31, 16))      # x0 = buf
        a.emit(encode_add_xd_xn_imm(1, 31, 64))      # x1 = &endptr
        a.emit_extern_bl("strtod")
        self._float_repr_call_addrs.append(a.extern_refs[-1][1])
        a.emit(encode_fmov_v_to_gpr(14, 0))          # x14 = parsed bits
        a.emit(encode_ldr_xt_xn_imm(11, 31, 72))
        a.emit(encode_cmp_xn_xm(14, 11))
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("fr_found", -4)
        a.emit(encode_ldr_xt_xn_imm(13, 31, 104))    # x13 = n, back from the frame
        a.emit(encode_add_xd_xn_imm(13, 13, 1))
        a.emit(encode_cmp_xn_imm(13, 18))
        a.emit(encode_b_cond("ne", 0))
        a.emit_label_rel("fr_scan", -4)
        # 17 significant digits always round-trip a binary64, so the fall-
        # through keeps n=17's spelling rather than looping on.

        # The parse: one pass over the buffer collecting the significant
        # digits (leading zeros are the exponent, not digits: in `0.00123`
        # they are after the point, in `123` there are none) and, in the
        # e-form, the exponent itself. x10 walks the characters; x16 keeps
        # the base so an index is `cursor - base` when the state needs one.
        # Every register the parse and layout hold is caller-saved: the helper
        # saves nothing else, so it must not touch x19-x28 at all.
        a.label("fr_found")
        a.emit(encode_add_xd_xn_imm(17, 31, 48))     # x17 = digits
        a.emit(encode_add_xd_xn_imm(16, 31, 16))     # x16 = buf base
        a.emit(encode_mov_zr_xn(10, 16))             # x10 = cursor
        a.emit(encode_movz_xd_imm(13, 0))            # i
        a.emit(encode_movz_xd_imm(14, 0))            # has_e
        a.emit(encode_movz_xd_imm(15, 0))            # E10
        a.emit(encode_movz_xd_imm(3, 0))             # n_sig
        a.emit(encode_movz_xd_imm(4, 0))             # q, dot index (0: none)
        a.emit(encode_movz_xd_imm(5, 0))             # p, first sig index
        a.emit(encode_movz_xd_imm(6, 0))             # sign_e
        a.emit(encode_movz_xd_imm(18, 0))            # n_dot_before
        a.emit(encode_movz_xd_imm(7, 10))            # x7 = 10
        a.label("fr_parse")
        a.emit(encode_ldr_xt_xn_imm(8, 10, 0))   # c = *cursor
        a.emit(encode_sxtb_wd_wn(8, 8))
        a.emit(encode_cmp_xn_imm(8, 0))
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("fr_parse_done", -4)
        a.emit(encode_cbnz_xn(0, 14))
        a.emit_label_rel("fr_exp", -4)
        a.emit(encode_cmp_xn_imm(8, 0x65))           # 'e'
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("fr_set_e", -4)
        a.emit(encode_cmp_xn_imm(8, 0x2e))           # '.'
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("fr_set_dot", -4)
        a.emit(encode_cmp_xn_imm(8, 0x30))           # '0'
        a.emit(encode_b_cond("cc", 0))
        a.emit_label_rel("fr_pnxt", -4)              # c < '0'
        a.emit(encode_cmp_xn_imm(8, 0x39))           # '9'
        a.emit(encode_b_cond("hi", 0))
        a.emit_label_rel("fr_pnxt", -4)              # c > '9'
        # A mantissa digit.
        a.emit(encode_cbz_xn(0, 4))
        a.emit_label_rel("fr_inc_dot", -4)           # no dot yet
        a.emit(encode_b(0))
        a.emit_label_rel("fr_sig_test", -4)
        a.label("fr_inc_dot")
        a.emit(encode_add_xd_xn_imm(18, 18, 1))
        a.label("fr_sig_test")
        a.emit(encode_cmp_xn_imm(8, 0x30))
        a.emit(encode_b_cond("ne", 0))
        a.emit_label_rel("fr_store", -4)             # non-zero: a digit
        a.emit(encode_cbz_xn(0, 3))
        a.emit_label_rel("fr_pnxt", -4)              # leading zero
        a.label("fr_store")
        a.emit(encode_cbz_xn(0, 3))
        a.emit_label_rel("fr_set_p", -4)
        a.emit(encode_strb_wd_wn_xm(8, 17, 3))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_inc_sig", -4)
        a.label("fr_set_p")
        a.emit(encode_sub_xd_xn_xm(13, 10, 16))      # index = cursor - base
        a.emit(encode_mov_zr_xn(5, 13))
        a.emit(encode_strb_wd_wn_xm(8, 17, 3))
        a.label("fr_inc_sig")
        a.emit(encode_add_xd_xn_imm(3, 3, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_set_e")
        a.emit(encode_movz_xd_imm(14, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_set_dot")
        a.emit(encode_cbz_xn(0, 4))
        a.emit_label_rel("fr_set_q", -4)             # first dot only
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_set_q")
        a.emit(encode_sub_xd_xn_xm(13, 10, 16))
        a.emit(encode_mov_zr_xn(4, 13))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_exp")
        a.emit(encode_cmp_xn_imm(8, 0x2b))           # '+'
        a.emit(encode_b_cond("ne", 0))
        a.emit_label_rel("fr_exp_m", -4)
        a.emit(encode_movz_xd_imm(6, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_exp_m")
        a.emit(encode_cmp_xn_imm(8, 0x2d))           # '-'
        a.emit(encode_b_cond("ne", 0))
        a.emit_label_rel("fr_exp_d", -4)
        a.emit(encode_movz_xd_imm(6, 2))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_pnxt", -4)
        a.label("fr_exp_d")
        a.emit(encode_sub_xd_xn_imm(8, 8, 0x30))
        a.emit(encode_mul_xd_xn_xm(15, 15, 7))       # E10 = E10*10 + c
        a.emit(encode_add_xd_xn_xm(15, 15, 8))
        a.label("fr_pnxt")
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_parse", -4)

        # The layout. E: the exponent digits in the e-form, or `n_dot_before
        # - 1` when the first significant digit is in the integer part, or
        # `q - p` when it is in the fraction (`0.00123`: the point is at 1,
        # the first digit at 4, so E = -3). CPython's notation is scientific
        # iff E >= 16 or E <= -5 and fixed otherwise, and the two layouts
        # below are that rule spelled out byte by byte.
        a.label("fr_parse_done")
        a.emit(encode_ldr_xt_xn_imm(16, 31, 80))     # x16 = out cursor
        a.emit(encode_ldr_xt_xn_imm(12, 31, 96))     # x12 = sign
        a.emit(encode_cbz_xn(0, 14))
        a.emit_label_rel("fr_fix_e", -4)             # no 'e'
        a.emit(encode_cmp_xn_imm(6, 2))
        a.emit(encode_b_cond("ne", 0))
        a.emit_label_rel("L_e_pos", -4)
        a.emit(encode_neg_xd_xn(15, 15))
        a.label("L_e_pos")
        a.emit(encode_b(0))
        a.emit_label_rel("L_sci_test", -4)
        a.label("fr_fix_e")
        a.emit(encode_cbz_xn(0, 4))                   # q == 0: no dot
        a.emit_label_rel("L_no_dot", -4)
        a.emit(encode_cmp_xn_xm(5, 4))               # p >= q?
        a.emit(encode_b_cond("hs", 0))
        a.emit_label_rel("L_fix_frac", -4)
        a.label("L_no_dot")
        a.emit(encode_sub_xd_xn_imm(15, 18, 1))      # E = n_dot_before - 1
        a.emit(encode_b(0))
        a.emit_label_rel("L_sci_test", -4)
        a.label("L_fix_frac")
        a.emit(encode_sub_xd_xn_xm(15, 4, 5))        # E = q - p (negative)
        a.label("L_sci_test")
        a.emit(encode_cmp_xn_imm(15, 16))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_write_sign", -4)
        a.emit(encode_neg_xd_xn(8, 15))
        a.emit(encode_cmp_xn_imm(8, 5))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_write_sign", -4)
        a.emit(encode_b(0))
        a.emit_label_rel("L_write_sign", -4)
        a.label("L_write_sign")
        a.emit(encode_cbz_xn(0, 12))
        a.emit_label_rel("L_nosign", -4)
        a.emit(encode_movz_xd_imm(8, 0x2d))          # '-'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.label("L_nosign")
        a.emit(encode_cmp_xn_imm(15, 16))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("fr_sci", -4)
        a.emit(encode_b(0))
        a.emit_label_rel("L_fix_body", -4)

        # `d0[.d1..dn]e±XX` — the exponent two digits, three when it is 100
        # or more, and the magnitude always runs to at most 324.
        a.label("fr_sci")
        a.emit(encode_ldr_xt_xn_imm(11, 17, 0))      # d0
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_cmp_xn_imm(3, 1))
        a.emit(encode_b_cond("eq", 0))
        a.emit_label_rel("L_sci_e", -4)              # one digit: no point
        a.emit(encode_movz_xd_imm(8, 0x2e))          # '.'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_movz_xd_imm(10, 1))            # k = 1
        a.label("L_sci_d")
        a.emit(encode_cmp_xn_xm(10, 3))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_sci_e", -4)
        a.emit(encode_ldr_xt_xn_xm(11, 17, 10))      # dk
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_sci_d", -4)
        a.label("L_sci_e")
        a.emit(encode_movz_xd_imm(8, 0x65))          # 'e'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_cmp_xn_imm(15, 0))
        a.emit(encode_b_cond("mi", 0))
        a.emit_label_rel("L_exp_neg", -4)
        a.emit(encode_movz_xd_imm(8, 0x2b))          # '+'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_ae", -4)
        a.label("L_exp_neg")
        a.emit(encode_movz_xd_imm(8, 0x2d))          # '-'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.label("L_ae")
        a.emit(encode_cmp_xn_imm(15, 0))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_ae_ok", -4)
        a.emit(encode_neg_xd_xn(15, 15))             # ae = -E
        a.label("L_ae_ok")
        a.emit(encode_cmp_xn_imm(15, 100))
        a.emit(encode_b_cond("lt", 0))
        a.emit_label_rel("L_exp2", -4)
        a.emit(encode_movz_xd_imm(18, 100))
        a.emit(encode_udiv_xd_xn_xm(10, 15, 18))     # q = ae/100
        a.emit(encode_mul_xd_xn_xm(11, 10, 18))
        a.emit(encode_sub_xd_xn_xm(11, 15, 11))      # r = ae%100
        a.emit(encode_add_xd_xn_imm(10, 10, 0x30))
        a.emit(encode_strb_wd_wn(10, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_movz_xd_imm(18, 10))
        a.emit(encode_udiv_xd_xn_xm(10, 11, 18))     # q2 = r/10
        a.emit(encode_mul_xd_xn_xm(9, 10, 18))
        a.emit(encode_sub_xd_xn_xm(9, 11, 9))        # r2 = r%10
        a.emit(encode_add_xd_xn_imm(10, 10, 0x30))
        a.emit(encode_strb_wd_wn(10, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(9, 9, 0x30))
        a.emit(encode_strb_wd_wn(9, 16, 0))
        a.emit(encode_b(0))
        a.emit_label_rel("L_tail", -4)
        a.label("L_exp2")
        a.emit(encode_movz_xd_imm(18, 10))
        a.emit(encode_udiv_xd_xn_xm(10, 15, 18))
        a.emit(encode_mul_xd_xn_xm(9, 10, 18))
        a.emit(encode_sub_xd_xn_xm(9, 15, 9))
        a.emit(encode_add_xd_xn_imm(10, 10, 0x30))
        a.emit(encode_strb_wd_wn(10, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(9, 9, 0x30))
        a.emit(encode_strb_wd_wn(9, 16, 0))
        a.label("L_tail")
        a.emit(encode_movz_xd_imm(8, 0))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_b(0))
        a.emit_label_rel("fr_ret", -4)

        # The fixed layout: `D` plus zeros plus `.0` when the point falls
        # past the last digit, `D[:m]` + `.` + `D[m:]` when it falls inside,
        # and `0.` plus leading zeros plus `D` below one.
        a.label("L_fix_body")
        a.emit(encode_cmp_xn_imm(15, 0))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_fix_pos", -4)            # E >= 0
        a.label("L_fix_neg")
        a.emit(encode_movz_xd_imm(8, 0x30))          # '0'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_movz_xd_imm(8, 0x2e))          # '.'
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_neg_xd_xn(10, 15))
        a.emit(encode_sub_xd_xn_imm(10, 10, 1))      # zeros = -E-1
        a.label("L_fz")
        a.emit(encode_cbz_xn(0, 10))
        a.emit_label_rel("L_fd", -4)
        a.emit(encode_movz_xd_imm(8, 0x30))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_sub_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_fz", -4)
        a.label("L_fd")
        a.emit(encode_movz_xd_imm(10, 0))            # k = 0
        a.label("L_fd1")
        a.emit(encode_cmp_xn_xm(10, 3))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_tail", -4)
        a.emit(encode_ldr_xt_xn_xm(11, 17, 10))
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_fd1", -4)
        a.label("L_fix_pos")
        a.emit(encode_add_xd_xn_imm(18, 15, 1))      # m = E+1
        a.emit(encode_cmp_xn_xm(3, 18))              # n <= m?
        a.emit(encode_b_cond("le", 0))
        a.emit_label_rel("L_fix_zeros", -4)
        a.emit(encode_movz_xd_imm(10, 0))
        a.label("L_c1")
        a.emit(encode_cmp_xn_xm(10, 18))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_dot", -4)
        a.emit(encode_ldr_xt_xn_xm(11, 17, 10))
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_c1", -4)
        a.label("L_dot")
        a.emit(encode_movz_xd_imm(8, 0x2e))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_mov_zr_xn(10, 18))
        a.label("L_c2")
        a.emit(encode_cmp_xn_xm(10, 3))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_tail", -4)
        a.emit(encode_ldr_xt_xn_xm(11, 17, 10))
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_c2", -4)
        a.label("L_fix_zeros")
        a.emit(encode_movz_xd_imm(10, 0))
        a.label("L_d")
        a.emit(encode_cmp_xn_xm(10, 3))
        a.emit(encode_b_cond("ge", 0))
        a.emit_label_rel("L_z", -4)
        a.emit(encode_ldr_xt_xn_xm(11, 17, 10))
        a.emit(encode_sxtb_wd_wn(11, 11))
        a.emit(encode_strb_wd_wn(11, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_add_xd_xn_imm(10, 10, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_d", -4)
        a.label("L_z")
        a.emit(encode_mov_zr_xn(11, 18))
        a.emit(encode_sub_xd_xn_xm(11, 11, 3))       # zeros = m - n
        a.label("L_zz")
        a.emit(encode_cbz_xn(0, 11))
        a.emit_label_rel("L_dot0", -4)
        a.emit(encode_movz_xd_imm(8, 0x30))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_sub_xd_xn_imm(11, 11, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_zz", -4)
        a.label("L_dot0")
        a.emit(encode_movz_xd_imm(8, 0x2e))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_movz_xd_imm(8, 0x30))
        a.emit(encode_strb_wd_wn(8, 16, 0))
        a.emit(encode_add_xd_xn_imm(16, 16, 1))
        a.emit(encode_b(0))
        a.emit_label_rel("L_tail", -4)

    def _emit_float_print_operand(self, fp) -> None:
        """The `FloatPrintOperand` arm: the value's bits to the helper, the
        helper's buffer back as the `%s`'s argument.

        The buffer is the 64-byte slot this float owns in the block
        `_emit_print` reserved for this print call, and its address is a
        fixed offset from the SP this operand starts with. The offset is
        `16 * (1 + position) + 64 * index`, and every term of it is the call
        machinery's own arithmetic rather than this method's:

        * the block's base is the SP `_emit_print` held when it reserved it,
          i.e. the SP `_emit_call` starts with;
        * the format string is argument 0 and this operand is argument
          `1 + position` of the call, and the argument loop spills each
          earlier argument with exactly one 16-byte `STP [SP, #-16]!`, so
          this operand is evaluated `16 * (1 + position)` below that base
          (a printf call has no outgoing stack area: more than eight
          arguments is the variadic-callee refusal above, and the Apple
          varargs area is reserved at the `bl`, after every spill);
        * `index` is the slot in the block, `64 * index` into it.

        So the buffer is computed AFTER the value, not reserved before it:
        the evaluation pushes and pops strictly below this SP and returns
        to it, the block is above that SP and untouched, and the one
        `ADD X1, SP, #imm` between the evaluation and the `bl` reads the
        SP the arithmetic above names. X0 holds the double's bit pattern
        (the emitter's float contract) and X1 the buffer, so those are the
        whole of the argument passing — the helper answers with the
        buffer's address, which is what the `printf`'s `%s` reads as text.
        """
        self._emit_expr(fp.expr)
        self.asm.emit(encode_add_xd_xn_imm(
            1, 31, 16 * (1 + fp.position) + 64 * fp.index))
        self._float_repr_used = True
        self.asm.emit(encode_bl(0))
        self.asm.emit_label_rel(M.FLOAT_REPR_SYMBOL, here_offset=-4)

    def _emit_template_print_operand(self, tp) -> None:
        """The `TemplatePrintOperand` arm: the struct pointer to the repr.

        `model.print_call_spelling` made the DECISION — a Template
        operand renders through the runtime's repr walk — and this is
        the ARM half: evaluate the Template into X0 (where the helper
        takes its one argument) and call `mojo_template_repr`
        (`M.TSTRING_REPR_HELPER`), so X0 comes back holding a fresh
        `char *` the printf's `%s` reads as text. No buffer arithmetic
        like the float twin's: the helper allocates its answer, so
        there is no slot in `_emit_print`'s reservation to number and
        nothing for a second Template operand in the same print to
        collide with. x86-64's twin calls the same symbol over the
        same pointer for the same bytes.
        """
        self._emit_expr(tp.expr)            # X0 = the Template pointer
        self._emit_extern_call(M.TSTRING_REPR_HELPER)

    def _emit_debug_assert(self, e: F.CallExpr) -> None:
        """`debug_assert(cond, *messages)` — evaluate `cond`, and on falsy exit.

        The same SHAPE as the `AssertStmt` arm, and deliberately: that arm's own
        comment says the nonzero exit status is the signal and the message is
        not formatted, which is also true here — this backend has one output
        stream and the interpreter's contract for a failed assert is an
        `AssertionError`, whose observable part is the status. What differs is
        that this one is a CALL (`debug_assert(cond, m)` reaches here, not the
        statement form), so it has to handle the arguments, and it has to
        refuse a bracket it cannot bind.

        The message arguments are EVALUATED on the failing path only. That is
        not a shortcut: they are ordinary argument expressions, so evaluating
        them is what keeps a side effect from being dropped, and a program whose
        condition HOLDS never evaluates them because the real `debug_assert`
        does not either — its own docstring says so ("make sure there are no
        side effects in your message and condition expressions", which is
        exactly why that is true). Formatting them is
        `FORMAL_string_value_model.md`'s question and not this one's; see
        `model.debug_assert_is_call`.

        The condition is evaluated through `_emit_truthy_word`, so the empty
        string and the empty list are falsy for the reason they are elsewhere
        rather than by a null test.
        """
        bracket_why = M.debug_assert_bracket_refusal(e.func)
        if bracket_why is not None:
            raise CodegenError(bracket_why)
        args = list(e.args)
        if e.kwargs:
            raise CodegenError(
                f"debug_assert() takes no keyword arguments on the formal "
                f"arm64 path (got {[k for k, _v in e.kwargs]}); the only "
                f"keyword the builtin declares is `location`, which is a "
                f"source location for a diagnostic this path does not format")
        if not args:
            raise CodegenError(
                "debug_assert() takes the condition as its first argument, and "
                "got none: there is nothing to test, and lowering the empty call "
                "as a check that always passes would be an assert that can "
                "never fail, which is a program whose assertion says nothing")
        self._emit_truthy_word(args[0])
        self.asm.emit(encode_cmp_xn_imm(0, 0))
        self._assert_counter += 1
        aid = self._assert_counter
        fail_label = f"{self.func_name}_assert{aid}_fail"
        ok_label = f"{self.func_name}_assert{aid}_ok"
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(fail_label, here_offset=-4)
        self._emit_b_to(ok_label)
        self.asm.label(fail_label)
        # The messages, for their effects, and only on the path that exits —
        # so a program that passes pays nothing for them and a program that
        # fails runs exactly the expressions the source wrote.
        for msg in args[1:]:
            self._emit_expr(msg)
        # The same `_emit_exit(1)` `AssertStmt` and `RaiseStmt` use, so the status a
        # failed `debug_assert` leaves behind is the one every other failing
        # check on this path leaves behind — and what it printed before it is
        # still what the reader gets.
        self._emit_exit(1)
        self.asm.label(ok_label)

    # ── methods on a value ───────────────────────────────────────────────

    def _is_value_receiver(self, obj) -> bool:
        """True when `obj` is a VALUE, so `obj.m(...)` is a method call.

        A module path (`os.path.join`) roots at a name too, so the test is
        whether that name is one of this function's own. Register allocation
        knows every local of the function being emitted, including its
        parameters, so membership there is the whole answer for a name.

        A string LITERAL is a value as unambiguously as a name is: it is
        interned into a `char *` and `s.strip()` on one means exactly what it
        means on a local. It has to be here, and the reason it was not is
        worth recording: with only `append`/`write`/`close` lowerable, every
        one of them needs a NAME to mutate or to file-descriptor, so a literal
        receiver was never a case that could arise — and `"x".strip()` fell
        through to the extern path and became `BL _strip`, the flat-symbol call
        to a method this path is supposed to refuse. Adding the string methods
        made the hole reachable, and a method on a literal is the most ordinary
        method call there is.

        A FRAME SLOT is a value here too, and has to be: `h.f.m(...)` reads
        `mem[h + 8k]` and hands that word to the callee, so it is a method call
        on a value and `model.value_method_refusal` is what decides it. The
        build pass used to refuse the chain outright as a field of a field,
        which meant the case never got here — and if it had got here without
        this, `_callee_symbol` would have flattened `h.f.m` to a dotted name,
        found no such function, and emitted `BL h.f.m`: an image that builds
        and then dies in the loader. A frame slot is explicitly NOT a
        register or spill home (`_collect_var_names` leaves it out for
        exactly that reason), so the membership test below has to be extended
        rather than left to find it by accident.

        **A CALL RESULT is a value too, and leaving it out was a SILENT WRONG
        ANSWER rather than a refusal** — which is the worst of the three and is
        why it is worth stating what happened. `open(path, "w").write(s)` is a
        method call on the descriptor `open` returned; `_is_value_receiver`
        answered False, so the method arm was never taken, `_callee_symbol`
        flattened the chain to the bare name `write`, and the extern path called
        the C library's `write(2)` with whatever was in the argument registers.
        Measured on both architectures:

            def main(n) -> Int:
                open("/tmp/fw.txt", "w").write("hello\\n")
                printf("done\\n")
                return 0

        builds green, exits 0, prints `done`, and **writes nothing** — no file
        is created, because the inner `open` never ran in a way the outer call
        could use. The identical program with the descriptor bound to a NAME
        writes the file on both machines. So this was `write(2)` on a register
        that held the address of the path string, which is the "program runs,
        writes nothing and exits 0" outcome `VALUE_METHOD_RECEIVERS`'s own
        comment describes for a descriptor this path cannot establish.

        It is a value because a call returns one — `model.receiver_shape`'s own
        table says so ("a call result is whatever that call was declared to
        produce"), and the two backends share that reader, so the arm is a
        shared decision rather than one emitter's. `model.is_open_call` already
        answers the DESCRIPTOR question for `open`, so `_expr_is_fd` is asked
        about this spelling too (its docstring records that it deliberately was
        not, and why — that is the note this arm supersedes)."""
        if isinstance(obj, F.StringLiteral):
            return True
        if isinstance(obj, F.CallExpr):
            return True
        if isinstance(obj, F.IdentExpr):
            return obj.name in self._var_regs or obj.name in self._var_spills
        if isinstance(obj, F.MemberExpr):
            key = _member_slot_key(obj)
            if key is None:
                return False
            return (key in self._var_regs or key in self._var_spills
                    or key in self._frame_slots)
        return False

    def _emit_value_method(self, e: F.CallExpr, method: str) -> None:
        """`recv.method(...)` where `recv` is a local value."""
        obj = e.func.obj if isinstance(e.func, F.MemberExpr) else None
        # An `Optional` unwrap, asked FIRST because `UNWRAP_METHODS` in
        # `formal/model.py` refuses these four names by name and its own note
        # says the refusal is standing in for a representation that did not
        # exist. It does now: `optional_unwrap_lowering` is that
        # representation, it returns the niche with the lowering so the two
        # cannot come apart, and this table is not reached for a receiver whose
        # payload has one. A receiver that is an `Optional` and has NO niche
        # raises that refusal with `optional_no_niche_refusal`'s text instead,
        # which is the message that names the payload type.
        if method in M.OPTIONAL_METHOD_LOWERINGS:
            ann = self._optional_receiver_annotation(obj)
            if M.optional_payload_annotation(ann) is not None:
                how, word = M.optional_unwrap_lowering(method, ann,
                                                       self._structs)
                if how is None:
                    raise CodegenError(word)
                self._emit_optional_unwrap(e, how, word)
                return
        # THE STRING-METHOD PLAN, asked for EVERY string method and BEFORE the
        # receiver guard, because the order is what lets the two coexist: a
        # method that FOLDS has no receiver question to ask (its receiver is a
        # literal by definition) and a method that does not is refused by
        # whichever of the two has the more specific thing to say. Before the
        # guard it can reach the thirty-five methods `model.STRING_FOLDED_
        # METHODS` computes from text the build can see; after it, every one of
        # them would already have been refused by name for want of a buffer.
        #
        # The DECISION is the model's and is shared by both backends; the kinds
        # are this backend's, and the plan needs them only for the five methods
        # whose arguments are read as `char *`.
        accept = None
        recv_kind = self._method_recv_kind(e)
        if M.is_string_method(method) and M.string_operand_is_string(recv_kind):
            args = list(e.args)
            plan, payload = M.string_method_call_plan(
                method, _dotted(e.func), obj, args,
                [self._expr_str_kind(a) for a in args])
            if plan is None:
                raise CodegenError(payload)
            if plan == M.STRING_PLAN_FOLD_INT:
                self._emit_mov_imm("X0", payload)
                return
            if plan == M.STRING_PLAN_FOLD_TEXT:
                self._emit_expr(F.StringLiteral(payload))
                return
            accept = payload
        reason = M.value_method_refusal(
            method, recv_kind, _dotted(e.func),
            receiver_is_fd=self._expr_is_fd(obj),
            receiver_shape=M.receiver_shape(obj))
        if reason is not None:
            raise CodegenError(reason)
        if e.kwargs:
            raise CodegenError(
                f"{_dotted(e.func)}() takes no keyword arguments on the formal "
                f"arm64 path (got {[k for k, _v in e.kwargs]})")
        how = (M.builtin_value_method(method)
               or M.pointer_bounded_method(method)
               or M.string_identity_method(method))
        if how == "list_append":
            self._emit_list_append(e)
        elif how == "set_add":
            if not self._expr_is_set_like(obj):
                raise CodegenError(M.set_add_receiver_refusal(
                    _dotted(e.func), M.receiver_shape(obj)))
            self._emit_list_append(e, distinct=True)
        elif how == "list_clear":
            self._emit_list_clear(e)
        elif how == "file_write":
            self._emit_file_write(e)
        elif how == "file_close":
            self._emit_file_close(e)
        elif how == "str_lstrip":
            self._emit_str_lstrip(e, accept=accept)
        elif how == "str_strip":
            self._emit_str_trim(e, leading=True)
        elif how == "str_rstrip":
            self._emit_str_trim(e, leading=False)
        elif how in ("str_startswith", "str_endswith"):
            self._emit_str_affix(e, at_end=how == "str_endswith")
        elif how == "str_find":
            self._emit_str_find(e)
        elif how == "str_identity":
            # A string -> `char *` conversion, which is the IDENTITY here: a
            # `String` on this path is its own address, and the `CStringSpan` it
            # becomes is a ONE-FIELD struct whose value IS that field
            # (`model.STRING_IDENTITY_METHODS`).  Emitting the receiver is the
            # whole lowering, and it is `std/os/env.mojo`'s every `external_call`
            # argument — measured, that file's terminal cause before this arm.
            self._emit_expr(e.func.obj)
        elif how == "str_count":
            # EXPLICIT, and it was implicit until this wave: `count`'s lowering
            # was the `else` below, so every method name with no lowering of its
            # own was answered by calling `str.count` on its receiver.  See the
            # comment on the `else`.
            self._emit_str_count(e)
        elif how in ("str_upper", "str_lower"):
            self._emit_str_case(e, "toupper" if how == "str_upper" else "tolower")
        else:
            # `_emit_str_count` WAS this arm, and the fall-through was invisible
            # in two directions at once.  `how` is
            # `builtin_value_method(method) or pointer_bounded_method(method)`,
            # so a name in NEITHER table reaches the arm; and `count`'s own
            # lowering was the arm rather than an explicit case, so the arm
            # meant two different things at different times.
            #
            # The consequence, measured: any method name that `value_method_
            # refusal` above let through with no `how` of its own was answered
            # by calling `str.count` on its receiver.  For a zero-argument
            # method that surfaced as `str.count() takes exactly one argument on
            # this path (got 0)` — which is how a `value()` newly made
            # answerable by this wave's pointer value model reported `str.count`
            # as its blocker, and a reader would have gone looking for a
            # counting bug in a module with no counting in it.  For a
            # ONE-argument method it would have counted the receiver's bytes
            # and returned the number.
            #
            # `count` is now an explicit arm above, and this arm means what it
            # says: a method with no lowering is refused as one.  It should be
            # unreachable — every `how` all three tables produce is covered by
            # an arm above — and saying so is the point: an unreachable arm that
            # once silently did the wrong thing is worth making a loud one.
            raise CodegenError(
                f"{_dotted(e.func)}() is a method call on a value and this "
                f"backend has no lowering for {method!r}, which reached the "
                f"value-method dispatch with `how` = {how!r}. Every lowering "
                f"every table names is matched by an explicit arm above, so this "
                f"is a table entry with no arm rather than a construct: "
                f"`method` resolved to {how!r} and nothing claimed it. Refused "
                f"rather than lowered as the nearest arm, which is how a "
                f"zero-argument method came to be reported as "
                f"`str.count() takes exactly one argument (got 0)`")

    # ── the pointer value model: a DEREFERENCE ─────────────────────────────
    #
    # `recv.value()` / `recv.unsafe_value()` on a POINTER is a load, and the
    # load's WIDTH is the pointee's — which `model.dereference_lowering` has
    # established from a declared type, or has refused.  There is no width this
    # emitter is allowed to choose, and that is the entire point: the pre-change
    # tree could only have emitted an 8-byte load, which over-reads a `UInt8`
    # pointee by seven bytes and faults at a page edge.
    #
    # The two answers and the two instructions:
    #
    #   ("load", 1, unsigned)  LDRB Wt, [Xn]          — `UInt8`/`Byte`
    #   ("load", 1, signed)    LDRSB Xt, [Xn]         — `Int8`/`c_char`
    #   ("load", 2, signed)    LDRSH Xt, [Xn]         — `Int16`/`c_short`
    #   ("load", 2, unsigned)  LDRH  Wt, [Xn]          — `UInt16`
    #   ("load", 4, signed)    LDRSW Xt, [Xn]         — `Int32`/`c_int`
    #   ("load", 4, unsigned)  LDR   Wt, [Xn]          — `UInt32`/`SIMDSize`
    #   ("load", 8, signed)    LDR   Xt, [Xn]          — `Int64`/`c_long`
    #   ("load", 8, unsigned)  LDR   Xt, [Xn]          — `Int`/UInt64/a pointer
    #
    # A STRUCT pointee has no load and that is the derivation rather than an
    # omission: a struct's value on this path IS its frame address, so the word
    # in the receiver IS the pointee and nothing is loaded — the same identity
    # `Pointer()` gives.  It is emitted as the receiver and nothing else, and
    # the fields are read off that word through the holder tables
    # (`model.pointer_frame_bindings` seeds them; `_emit_frame_load` reads
    # them), so the field read is one `LDR` at `+8*slot` whichever of the two
    # spellings the source used.  `model.dereference_lowering` says why the
    # answer was refused until the holder analysis could see the name.
    #
    # A 1-byte and a 2-byte load are sign- or zero-EXTENDED into the 64-bit X
    # register, because a formal value is one 64-bit word and the program will
    # treat the result as one: `UInt8 200` must read back as 200 and `Int8 -1`
    # as 2^64-1.  `LDRB` is already a zero-extend and `LDRSB` the sign-extend,
    # so the unsigned and signed 1-byte cases are the same instruction with a
    # different mnemonic, and the 2-byte pair likewise.
    def _emit_dereference(self, e: F.CallExpr, method: str) -> None:
        # The operand refusal is `model`'s and shared, so the two machines
        # cannot describe one construct differently — and so the arm that names
        # `unsafe_load(i)` as an OFFSET reads the same here as on x86-64.
        operands = M.dereference_operands_refusal(
            _dotted(e.func), method, e.args)
        if operands is not None:
            raise CodegenError(operands)
        obj = e.func.obj
        how, why = M.dereference_lowering(
            self._cur_fn, obj, self._structs, self._functions, self._structs)
        if how is None:
            raise CodegenError(M.dereference_refusal(
                method, why,
                M.receiver_declared_is_pointer(self._cur_fn, obj, self._structs)
            ).format(dotted=_dotted(e.func)))
        _load, width, signed = how
        self._emit_expr(obj)                    # X0 = the address
        if _load == "identity":
            # A NULLABLE POINTER's `value()` is `Optional.value()`, the UNWRAP,
            # and the receiver IS the pointer (`model.nullable_pointer_unwrap`).
            # Nothing is emitted after the receiver: the answer is the word that
            # is already in X0. The load below would read the FIRST BYTE of the
            # pointee instead, which is what this used to do — measured, SIGSEGV.
            return
        if _load == "frame":
            # A POINTER TO A STRUCT: the receiver word IS the frame's address
            # (`model.pointer_frame_pointee`), so X0 already holds the answer
            # and a load would read the frame's FIRST SLOT as though it were a
            # pointee — `p.value().b` would answer `a`, not `b`.
            return
        if width == 1:
            self.asm.emit(encode_ldrsb_xt_xn_imm(0, 0, 0) if signed
                          else encode_ldrb_wd_wn(0, 0, 0))
        elif width == 2:
            self.asm.emit(encode_ldrsh_xt_xn_imm(0, 0, 0) if signed
                          else encode_ldrh_wt_wn_imm(0, 0, 0))
        elif width == 4:
            self.asm.emit(encode_ldrsw_xt_xn_imm(0, 0, 0) if signed
                          else encode_ldr_wt_wn_imm(0, 0, 0))
        else:
            self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))

    # ── the pointer value model: a STORE through a dereference ─────────────
    #
    # `p.value() = v` is `_emit_dereference`'s mirror, and the WIDTH is
    # `model.pointer_store_lowering`'s — the same table, the same reader and
    # the same refusal words as the load, because a store at a width the load
    # does not use would make one pointee two different sizes on one machine
    # and disagree with the other machine besides.  The four instructions:
    #
    #   ("store", 1, *)  STRB Wt, [Xn]      — UInt8/Byte/Int8/c_char
    #   ("store", 2, *)  STRH Wt, [Xn]      — UInt16/Int16
    #   ("store", 4, *)  STR  Wt, [Xn]      — UInt32/Int32/c_int
    #   ("store", 8, *)  STR  Xt, [Xn]      — Int64/a pointer
    #
    # The signedness in the tuple is the pointee's declared signedness and is
    # not consulted: a store has no result to sign-extend, and the width is what
    # it truncates to.  Truncation rather than a refusal is the decision, and
    # `model.py`'s section on it carries the argument — the short form is that
    # `p[i] = v` over the same pointee has always emitted `strb` on both
    # backends, so the two spellings of one store must answer alike, and
    # `*(UInt8 *)p = v` is C.
    #
    # The register discipline is `_emit_subscript_store_reg`'s, and it is not
    # tidiness: the address computation builds its answer in X0 out of X0..X4
    # and X9, so the VALUE has to be across the stack before the address is
    # computed or the address is what gets stored.  Measured on the subscript
    # path: `xs[2] = 9` left a frame pointer at element 2.  The value comes back
    # into X0 afterwards for the same reason it is put there first — every
    # `_emit_expr` leaves its answer in X0, and a statement's value is what the
    # next statement reads.
    def _emit_pointer_store(self, target: F.CallExpr, value) -> None:
        obj = target.func.obj
        # The VALUE's kind decides whether a store through a DOUBLE pointee is
        # exact (a double: store its bits) or a silent wrong answer (an integer:
        # `p.value() = 1` writes a denormal). `_expr_str_kind` is the same
        # reader the LOAD's consumers ask, so the two sides agree.
        how, why = M.pointer_store_lowering(
            self._cur_fn, target, self._structs, self._functions, self._structs,
            value=value, class_of=self._printf_arg_conversion_class)
        if how is None:
            raise CodegenError(M.pointer_store_refusal(
                target.func.member, why
            ).format(dotted=_dotted(target.func)))
        _store, width, _signed = how
        self._emit_expr(value)                    # X0 = value
        self.asm.emit(encode_stp_sp_pre(0, 31))   # push the value
        self._emit_expr(obj)                      # X0 = the address
        self.asm.emit(encode_mov_zr_xn(9, 0))     # X9 = addr, out of the way
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 0))   # X5 = the value
        if width == 1:
            self.asm.emit(encode_strb_wd_wn(5, 9, 0))
        elif width == 2:
            self.asm.emit(encode_strh_wt_wn_imm(5, 9, 0))
        elif width == 4:
            self.asm.emit(encode_str_wt_wn_imm(5, 9, 0))
        else:
            self.asm.emit(encode_str_xt_xn_imm(5, 9, 0))
        self.asm.emit(encode_ldp_sp_post(0, 31))  # pop the value back into X0

    def _try_member_frame_aug(self, stmt) -> bool:
        """`p.value().b <op>= v` — a member of a frame a POINTER names.

        The plain store `p.value().b = v` already resolves the frame
        (`model.pointer_frame_expression`, the same decision the read arm
        makes), so the augmented form DESUGARS onto the two arms that exist —
        `p.value().b = p.value().b <op> v` — rather than growing a second
        read-modify-write that would have to restate every operator's lowering
        a third time. That is the same desugaring the named-holder arm already
        does for the operators it delegates to `_emit_binop`.

        It is offered only when the dereference's receiver is a NAME, because
        the desugaring emits the base once for the read and once for the store,
        and a receiver that is a CALL would run twice. A name is a register
        read, so both emissions are the same load.

        Returns True when the statement was emitted; False when the base is not
        this shape, so the caller keeps its own refusal instead.
        """
        base = M.member_base_node(stmt.target)
        if not (isinstance(base, F.CallExpr)
                and isinstance(base.func, F.MemberExpr)
                and isinstance(base.func.obj, F.IdentExpr)):
            return False
        st, _why = M.pointer_frame_expression(
            self._cur_fn, base, self._structs, self._structs)
        if st is None:
            return False
        op = stmt.op[:-1] if stmt.op.endswith('=') and stmt.op != '==' \
            else stmt.op
        self._emit_stmt(F.AssignStmt(
            target=stmt.target,
            value=F.BinaryOp(op=op, left=stmt.target, right=stmt.value)))
        return True

    # A STORE into a frame a POINTER names — `p.value().field = v`, the store
    # half of the member-read arm's `p.value().field`.  It exists because the
    # read being answerable makes the store's refusal FALSE: that refusal says
    # "this path has no way to say what 'p.value(...)' holds", and after the
    # read arm it plainly can.  A diagnostic that is false about the program is
    # worse than a missing one.
    #
    # The register discipline is `_emit_pointer_store`'s above, for its reason:
    # the address is computed out of X0..X4 and X9, so the VALUE has to be
    # across the stack before the base is computed or the address is what gets
    # stored (measured on the subscript path: `xs[2] = 9` left a frame pointer
    # at element 2).  A whole slot, always — a frame slot is 8 bytes whatever
    # its field's declared width, and `_emit_frame_store` is the same store.
    def _emit_frame_store_through(self, value, base, slot: int) -> None:
        self._emit_expr(value)                    # X0 = value
        self.asm.emit(encode_stp_sp_pre(0, 31))   # push the value
        self._emit_expr(base)                     # X0 = the frame's address
        self.asm.emit(encode_mov_zr_xn(9, 0))     # X9 = addr, out of the way
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 0))   # X5 = the value
        self.asm.emit(encode_str_xt_xn_imm(5, 9, 8 * slot))
        self.asm.emit(encode_ldp_sp_post(0, 31))  # pop the value back into X0

    # ── methods on a string ───────────────────────────────────────────────
    #
    # All of these are pointer-bounded: their answer is a function of the bytes
    # from the receiver to its NUL, and libSystem already implements each one.
    # The instructions below are therefore selection, not algorithm — a
    # hand-written scan would be a second implementation of `strstr` that could
    # be subtly wrong, where a call cannot. `model.POINTER_BOUNDED_METHODS` is
    # the list, and the reason each method is on it and not on the other table
    # is written there.
    #
    # The one thing every one of these needs and does not assume is that the
    # receiver IS a char *: `value_method_refusal` has already established
    # that, and it is the check that stops `mlir_value.value()` (359 of the
    # method calls in the stdlib) from being read as a string operation.

    def _method_recv_kind(self, e: F.CallExpr):
        """What the receiver of a method call holds, for the model's guard.

        Literally the question `_expr_str_kind` already answers, under the same
        precedence: the flow-sensitive `_string_vars` map is strictly better
        informed than the whole-function `ValueKinds`, and it covers the case
        that matters most here — a name bound to a string literal in an earlier
        statement of this very function."""
        obj = e.func.obj if isinstance(e.func, F.MemberExpr) else None
        return None if obj is None else self._expr_str_kind(obj)

    def _emit_b_cond_to(self, cond: str, label: str) -> None:
        """A conditional branch to a forward label (relocation-based)."""
        self.asm.emit(encode_b_cond(cond, 0))
        self.asm.emit_label_rel(label, here_offset=-4)

    def _emit_str_lstrip(self, e: F.CallExpr, *, accept=None) -> None:
        """`s.lstrip()` / `s.lstrip(chars)` — an INTERIOR pointer to the answer.

        `strspn(s, ACCEPT)` IS the left-strip: it returns the length of the
        initial segment of `s` made only of those characters, so `s + that` is
        the answer. Nothing is written and nothing is copied — the bytes from
        there to the receiver's existing NUL are already the result, which is
        what makes this pointer-bounded and `strip` not (see
        model.LENGTH_DEPENDENT_METHODS["strip"], where the measured `maxprot`
        and the wrong answer a pointer-only version gives are both recorded).

        **THE ACCEPT SET IS THE ARGUMENT, and that is the whole of the
        `chars` parameter.** `model.string_method_lstrip_accept_set` decides
        which set it is and refuses the call when the two would disagree, so
        `accept is None` here means exactly one thing: the source wrote no
        `chars`, and the set is the whitespace one. It is `STRIP_CHARS` for
        that case and nothing else — the version before this took no argument
        at all and passed `STRIP_CHARS` UNCONDITIONALLY, so `"xxaxx".lstrip("x")`
        built, ran and answered `"xxaxx"` where CPython answers `"axx"`: a
        parameter accepted, never type-checked, and never read. A method whose
        argument is accepted and ignored is worse than one that refuses it,
        because the program's own test suite says the argument was passed.

        The character set is `model.STRIP_CHARS`, ONE definition for both
        backends. An earlier version hand-wrote the scan loop per architecture
        and each copy had its own bug."""
        chars = (F.StringLiteral(accept) if accept is not None
                 else F.StringLiteral(M.STRIP_CHARS))
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))          # [sp+0] = s
        self._emit_expr(chars)
        self.asm.emit(encode_mov_zr_xn(1, 0))                  # X1 = the set
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))          # X0 = s
        self._emit_extern_call("strspn")
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 0))
        self.asm.emit(encode_add_xd_xn_xm(0, 0, 1))           # s + strspn(s)
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_str_affix(self, e: F.CallExpr, *, at_end: bool) -> None:
        """`s.startswith(p)` / `s.endswith(p)` — a bounded compare, 0 or 1.

        Both are `strncmp(...) == 0`, and `strncmp` stops at the first
        difference or at a NUL in either operand, so neither can read past the
        end of a NUL-terminated buffer. An empty affix is a zero-length
        compare, which compares equal, which is the "yes" Python gives.

        `endswith` compares from `s + len(s) - len(p)`, so the lengths are
        needed first AND the suffix has to be shown not to be longer than the
        receiver: without that test the subtraction underflows and `strncmp`
        reads before the start of the buffer. The test is unsigned, matching
        the signedness `strlen` actually returns."""
        args = list(e.args)
        # The arity and the argument's kind were BOTH decided by
        # `model.string_method_call_plan` in the method dispatch above, which
        # is also where a tuple affix is folded and where a number where an
        # affix belongs is refused. This check remains as the emitter's own
        # statement of the shape it can emit, and it is a `raise` rather than
        # an `assert` because a backend that reached it with two arguments
        # would read `args[1]` — the plan is what makes that unreachable, not
        # this line.
        if len(args) != 1:
            raise CodegenError(
                f"str.{'endswith' if at_end else 'startswith'}() reached its "
                f"lowering with {len(args)} arguments; "
                f"`model.string_method_call_plan` decides the arity and should "
                f"have refused this call first")
        if not at_end:
            # [sp+0] the receiver, [sp+8] the affix.
            _emit_sub_imm(self.asm, 31, 31, 32)
            self._emit_expr(e.func.obj)
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))
            self._emit_expr(args[0])
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))
            self._emit_extern_call("strlen")
            self.asm.emit(encode_mov_zr_xn(2, 0))            # X2 = len(p)
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))     # X0 = s
            self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))     # X1 = p
            self._emit_extern_call("strncmp", 3)
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self.asm.emit(encode_cset_xd_cond(0, "eq"))
            _emit_add_imm(self.asm, 31, 31, 32)
            return
        # [sp+0] s, [sp+8] p, [sp+16] len(s), [sp+24] len(p)
        self._while_counter += 1
        no_label = f"{self.func_name}_endswith{self._while_counter}_no"
        done_label = f"{self.func_name}_endswith{self._while_counter}_done"
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))
        self._emit_expr(args[0])
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 24))        # len(p)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))        # len(s)
        self.asm.emit(encode_ldr_xt_xn_imm(2, 31, 16))        # X2 = len(s)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 24))        # X1 = len(p)
        self.asm.emit(encode_cmp_xn_xm(2, 1))
        self._emit_b_cond_to("lo", no_label)                  # len(s) < len(p)
        # X0 = s + len(s) - len(p)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 16))
        self.asm.emit(encode_add_xd_xn_xm(0, 0, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 24))
        self.asm.emit(encode_sub_xd_xn_xm(0, 0, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))         # X1 = p
        self.asm.emit(encode_ldr_xt_xn_imm(2, 31, 24))        # X2 = len(p)
        self._emit_extern_call("strncmp", 3)
        self.asm.emit(encode_cmp_xn_imm(0, 0))
        self.asm.emit(encode_cset_xd_cond(0, "eq"))
        self._emit_b_to(done_label)
        self.asm.label(no_label)
        self.asm.emit(encode_movz_wd_imm(0, 0))
        self.asm.label(done_label)
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_str_find(self, e: F.CallExpr) -> None:
        """`s.find(p)` — the index of the first occurrence, or -1.

        `strstr` walks both operands to their NULs, so the answer is exactly
        the difference of two pointers, and the one case that has to be handled
        is "not found", which is a NULL rather than a position: -1 is what
        Python returns, and returning the NULL's own low bits would be a
        plausible-looking address. An empty needle makes `strstr` return the
        receiver itself, i.e. 0, which is also what Python returns.

        The argument order is `strstr(HAYSTACK, NEEDLE)` and it is the whole
        method: `strstr("bc", "abcabcabc")` is a well-defined NULL, so getting
        it backwards does not crash and does not look wrong in the image — it
        returns -1 for every haystack that contains its needle, which is every
        real use of `find`. `strncmp` is symmetric and does not care; `strstr`
        is not, and this one was backwards in a first version of this code.

        THE OFFSET IS A BYTE OFFSET, which is the same question `len` has and
        is asked by `model.string_position_verdict` rather than here.  Measured
        on this backend and on x86-64, `"héllo".find("llo")` answered 3 where
        CPython says 2: `strstr` found the needle three bytes in, and the two
        extra bytes are the `é`.  A byte offset presented as a character offset
        is a wrong index rather than a wrong display, so a program that slices
        or subscripts with it reads from the wrong place — and for a needle that
        lands after a multi-byte character, past the end.  Where both operands
        are literals the answer is Python's and is folded here instead, which
        is why the two literals never reach `strstr` at all."""
        args = list(e.args)
        # `model.string_method_call_plan` owns the arity and the needle's kind;
        # see `_emit_str_affix` for why this line remains.
        if len(args) != 1:
            raise CodegenError(
                f"str.find() reached its lowering with {len(args)} arguments; "
                f"`model.string_method_call_plan` decides the arity and should "
                f"have refused this call first")
        verdict, folded = M.string_position_verdict(
            f"{M.spelled(e.func.obj)}.find({M.spelled(args[0])})",
            e.func.obj, args[0])
        if verdict is None:
            raise CodegenError(folded)
        if verdict == M.STRING_POSITION_FOLD:
            self._emit_mov_imm("X0", int(folded))
            return
        self._while_counter += 1
        no_label = f"{self.func_name}_find{self._while_counter}_no"
        done_label = f"{self.func_name}_find{self._while_counter}_done"
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))          # [sp+0] = s
        self._emit_expr(args[0])
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))          # [sp+8] = p
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))          # X0 = s
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))          # X1 = p
        self._emit_extern_call("strstr")
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(no_label, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 0))
        self.asm.emit(encode_sub_xd_xn_xm(0, 0, 1))
        self._emit_b_to(done_label)
        self.asm.label(no_label)
        self._emit_mov_imm("X0", -1)
        self.asm.label(done_label)
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_str_count(self, e: F.CallExpr) -> None:
        """`s.count(p)` — how many NON-OVERLAPPING occurrences.

        Non-overlapping is Python's rule and it is the whole of the loop: each
        match advances the cursor by the needle's length, so "aaa".count("aa")
        is 1 and not 2. Overlapping it would be a one-instruction difference
        and a silently wrong count.

        The empty needle is the case with no loop at all — it matches at every
        one of the L+1 positions in a string of length L, so the count is
        `strlen(s) + 1` — and it is also the case that would otherwise spin
        forever, since `strstr` returns the cursor unchanged for it."""
        args = list(e.args)
        # `model.string_method_call_plan` owns the arity and the needle's kind;
        # see `_emit_str_affix` for why this line remains.
        if len(args) != 1:
            raise CodegenError(
                f"str.count() reached its lowering with {len(args)} arguments; "
                f"`model.string_method_call_plan` decides the arity and should "
                f"have refused this call first")
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_count{n}_loop"
        done = f"{fn}_count{n}_done"
        empty = f"{fn}_count{n}_empty"
        _emit_sub_imm(self.asm, 31, 31, 48)
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))          # [sp+0] s
        self._emit_expr(args[0])
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))          # [sp+8] p
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))         # [sp+16] len(p)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 16))
        # NOTE the argument order: encode_cbz_xn takes (offset, register), so
        # the register goes SECOND. Written the other way round this is
        # `cbz x0` with a one-word offset — it tests the strlen result, which
        # is not zero, so the empty-needle case is never taken and count("")
        # walks off into the loop instead. Every other call in this file has
        # the register second; this one had it first.
        self.asm.emit(encode_cbz_xn(0, 1))
        self.asm.emit_label_rel(empty, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(3, 31, 0))
        self.asm.emit(encode_str_xt_xn_imm(3, 31, 24))         # cursor = s
        self.asm.emit(encode_movz_wd_imm(3, 0))
        self.asm.emit(encode_str_xt_xn_imm(3, 31, 32))         # count = 0
        self.asm.label(loop)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 24))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self._emit_extern_call("strstr")
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(3, 31, 32))
        self.asm.emit(encode_add_xd_xn_imm(3, 3, 1))
        self.asm.emit(encode_str_xt_xn_imm(3, 31, 32))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 16))
        self.asm.emit(encode_add_xd_xn_xm(0, 0, 1))            # hit + len(p)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 24))
        self._emit_b_to(loop)
        self.asm.label(empty)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self._emit_extern_call("strlen")
        # An empty needle matches BETWEEN every pair of adjacent characters as
        # well as at each end, so a string of length L has L+1 positions and
        # the answer is L+1 — not L. `"".count("")` is 1 and `"ab".count("")`
        # is 3, which is the only place the off-by-one is visible.
        self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))
        # Store into the SAME slot the loop accumulates into, because `done`
        # reads the answer from there and not from X0. Branching to `done` with
        # the answer only in X0 looks right and is not: the reload at `done`
        # overwrites it with the loop's counter, which is 0 on this path, so
        # every count("") returned 0. Both paths now leave the answer in one
        # place.
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 32))
        self._emit_b_to(done)
        self.asm.label(done)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 32))
        _emit_add_imm(self.asm, 31, 31, 48)

    def _emit_str_case(self, e: F.CallExpr, libc_fn: str) -> None:
        """`s.upper()` / `s.lower()` via strdup + toupper/tolower."""
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_case{n}_loop"
        done = f"{fn}_case{n}_done"
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)
        self._emit_extern_call("strdup")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self.asm.label(loop)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self.asm.emit(encode_ldrb_wd_wn(0, 1, 0))
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)
        self._emit_extern_call(libc_fn)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self.asm.emit(encode_strb_wd_wn(0, 1, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 31, 8))
        self._emit_b_to(loop)
        self.asm.label(done)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_str_trim(self, e: F.CallExpr, *, leading: bool) -> None:
        """`s.strip()` / `s.rstrip()` via strdup + trim on the copy."""
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_trim{n}_loop"
        done = f"{fn}_trim{n}_done"
        set_lit = F.StringLiteral(M.STRIP_CHARS)
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)
        if leading:
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))  # save recv
            self._emit_expr(set_lit)
            self.asm.emit(encode_mov_zr_xn(1, 0))  # X1 = set
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 16))  # X0 = recv
            self._emit_extern_call("strspn")
            self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 16))
            self.asm.emit(encode_add_xd_xn_xm(0, 1, 0))
        else:
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))  # save recv if needed
        self._emit_extern_call("strdup")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))  # [sp+0] = p
        self.asm.emit(encode_mov_zr_xn(0, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))  # [sp+8] = n
        self.asm.label(loop)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self.asm.emit(encode_sub_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_add_xd_xn_xm(1, 0, 1))  # p + n - 1
        self.asm.emit(encode_ldrb_wd_wn(1, 1, 0))  # W1 = the byte (zero-extended)
        # Parked in the FRAME, not left in a scratch register: building the set
        # literal below is free to use any caller-saved register, and a byte
        # held in X9 across it was trimmed against whatever that left behind.
        self.asm.emit(encode_str_xt_xn_imm(1, 31, 24))
        self._emit_expr(set_lit)  # X0 = set
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 24))  # X1 = byte
        self._emit_extern_call("strchr")
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)  # if not found
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_sub_xd_xn_imm(0, 0, 1))
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self._emit_b_to(loop)
        self.asm.label(done)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))
        self.asm.emit(encode_add_xd_xn_xm(1, 0, 1))
        # A real ZERO. `encode_mov_zr_xn(2, 0)` is `mov x2, x0` (the second
        # argument is a REGISTER NUMBER, not the zero register), so this used to
        # terminate the string with the low byte of its own address: `pad0 `,
        # `padP`, `pad\``, `padp`, a different byte per run.
        self.asm.emit(encode_movz_wd_imm(2, 0))
        self.asm.emit(encode_strb_wd_wn(2, 1, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_list_clear(self, e: F.CallExpr) -> None:
        """`xs.clear()` — one store of zero at offset 0 of the blob.

        The blob is `[count:i64][elem0]…`, so its COUNT is offset 0 and
        emptying it is exactly that one store; the elements past the count are
        already unreachable and nothing walks them. It is `List.clear` in
        `std/collections/binary_heap.mojo` and nothing else, and it is here
        rather than as a rewrite because the store is the whole method — there
        is no loop and no capacity to compute.

        **No capacity check, and that is the difference from `append`.** An
        append needs room the compile-time scan cannot find for a blob it did
        not see built, which is why `_emit_list_append` refuses rather than
        growing one; a clear needs no room at all, so the receiver may be any
        word this image has established to be a list — which is what
        `model.BUILTIN_VALUE_METHOD_LIST_KINDS` gates, and the guard is a KIND
        precisely because a zero written at offset 0 of an arbitrary word is a
        store into whatever address that word holds.

        The receiver is emitted first and the base recomputed into X9, the
        register discipline `_emit_list_append` and `_emit_block_store` both
        use: evaluating a receiver can be anything, and both clobber X9.

        Returns 0, for `non_container_element_refusal`'s reason and
        `_emit_list_append`'s: `list.clear` returns None, and nothing in the
        language can tell that from a zero."""
        if e.args or e.kwargs:
            raise CodegenError(
                f"list.clear() takes no arguments on this path "
                f"(got {len(e.args or []) + len(e.kwargs or [])})")
        self._emit_expr(e.func.obj)                     # X0 = the blob base
        self.asm.emit(encode_mov_zr_xn(9, 0))
        self.asm.emit(encode_movz_wd_imm(0, 0))         # count = 0
        self.asm.emit(encode_str_xt_xn_imm(0, 9, 0))

    def _emit_list_append(self, e: F.CallExpr, *, distinct: bool = False) -> None:
        """`xs.append(v)` — store v at the blob's count and bump the count.

        `distinct=True` is `set.add(v)`: the same store and the same capacity
        guard, preceded by the word scan (`_emit_set_contains`) and skipped
        when the word is already there. The scan comes BEFORE the guard, so
        adding a member to a full set is the no-op CPython makes of it.

        The blob is `[count:i64][elem0]…` in the frame, so there is no room to
        grow one: the capacity is a compile-time number (`_scan_list_caps`)
        and the store is checked against it, refusing to write past the blob.
        Appending more times than the scan found — inside a loop — therefore
        stops the program instead of quietly corrupting the frame, the same
        bargain `xs[i]` out of range makes.

        The stop is LOUD. It used to be a bare `exit(1)` with nothing on either
        stream, which is the worst of the three answers this backend can give:
        not a wrong number a reader can compare, not a named refusal they can
        act on, but silence. `model.list_append_overflow_message` (shared with
        x86-64, so the two machines cannot name this limit differently) is
        written to fd 2 first, through `write(2)`, and then the program stops.

        Returns 0, which is this model's `None`: `list.append` returns None,
        and nothing in the language can observe the difference between that and
        a zero that a program then printed as a number, but returning the new
        count would be a value Python does not have."""
        args = list(e.args)
        if len(args) != 1:
            raise CodegenError(
                f"list.append() takes exactly one argument on this path "
                f"(got {len(args)})")
        recv = e.func.obj
        name = recv.name if isinstance(recv, F.IdentExpr) else None
        room = self._list_caps_by_name.get(name)
        if room is None:
            raise CodegenError(
                f"list.append() is not lowered on the formal arm64 path: a "
                f"list blob lives in the frame, so the room an append needs "
                f"has to be known when the list is built. This one is not "
                f"(the receiver is not a list literal this function appends "
                f"to, or it is also bound to something that is not a list)")
        base, count = room
        cap = base + count
        self._emit_expr(recv)
        # [sp+0] = the blob base, [sp+8] = the value. The push stores the base
        # and a junk word; the value goes in the second slot.
        self.asm.emit(encode_stp_sp_pre(0, 2))
        self._emit_expr(args[0])
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_ldr_xt_xn_imm(4, 31, 0))       # X4 = base
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))       # X0 = value
        self.asm.emit(encode_ldr_xt_xn_imm(1, 4, 0))        # X1 = count
        self._while_counter += 1
        oob = f"{self.func_name}_appoob{self._while_counter}"
        ok = f"{self.func_name}_appok{self._while_counter}"
        dup = f"{self.func_name}_appdup{self._while_counter}"
        if distinct:
            self._require_set_word_element(args[0])
            self._emit_set_contains(4, 1, 0, 3)             # X3 = already there
            self.asm.emit(encode_cbnz_xn(0, 3))
            self.asm.emit_label_rel(dup, here_offset=-4)
        self._emit_mov_imm("X2", cap)
        self.asm.emit(encode_cmp_xn_xm(1, 2))
        self.asm.emit(encode_cset_xd_cond(3, "cs"))        # X3 = count >= cap
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(oob, here_offset=-4)
        # value slot = base + header + count * stride, at the RECEIVER's own
        # element stride, and the store is the width that stride implies: a byte
        # blob appends a BYTE, so the value is narrowed by the store itself —
        # the same pairing the subscript store makes, and the same reason a
        # `UInt8` pointee store truncates rather than widening into the next
        # element.
        stride = M.blob_elem_stride(self._expr_str_kind(recv))
        if stride == M.BYTE_ELEM_STRIDE:
            self.asm.emit(encode_add_xd_xn_xm(5, 4, 1))
        else:
            self.asm.emit(encode_add_xd_xn_xm_lsl3(5, 4, 1))
        self.asm.emit(encode_add_xd_xn_imm(5, 5, M.BLOB_HEADER_BYTES))
        if stride == M.BYTE_ELEM_STRIDE:
            self.asm.emit(encode_strb_wd_wn(0, 5, 0))
        else:
            self.asm.emit(encode_str_xt_xn_imm(0, 5, 0))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 4, 0))       # count = n + 1
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self._emit_b_to(ok)
        if distinct:
            self.asm.label(dup)
            self.asm.emit(encode_ldp_sp_post(0, 31))
            self._emit_b_to(ok)
        self.asm.label(oob)
        self._emit_stop_diagnostic(
            M.list_append_overflow_message(
                recv.name if isinstance(recv, F.IdentExpr) else "<expr>", cap))
        self._emit_exit(1)
        self.asm.label(ok)
        self.asm.emit(encode_movz_wd_imm(0, 0))     # None

    def _emit_list_clear(self, e: F.CallExpr) -> None:
        """`xs.clear()` — store 0 at the blob's count, which empties it.

        ONE store, and that is the whole difference from `append`: there is no
        capacity to know (an append has to know there is room, an empty needs
        none), no element type to agree on, and no traversal. The blob is
        `[count:i64][elem0]…` and a list value IS its address, so this is the
        word `len` of the same receiver reads — which is why the guard is a KIND and not
        a capacity lookup, and why it is POSITIVE evidence (`is_list_kind`)
        rather than the absence of a refusal: a name in `BUILTIN_VALUE_METHODS`
        with no kind guard would zero the first eight bytes of ANY word.  **The
        guard is not asked here.** `model.BUILTIN_VALUE_METHOD_LIST_KINDS`
        makes `_shape_guarded_refusal` ask it, and `_emit_value_method` asks
        that with `self._method_recv_kind(e)` — the reader this file's own copy
        used — before it dispatches here, so a second `is_list_kind` in the
        emitter would be a second reader of a fact settled with the same
        arguments one frame up.

        Returns 0, this model's `None`, for the reason `_emit_list_append` gives:
        `list.clear` returns None and nothing in the language can tell that from
        a zero.
        """
        if list(e.args) or e.kwargs:
            raise CodegenError(
                f"list.clear() takes no arguments on this path "
                f"(got {len(e.args) + len(e.kwargs)})")
        recv = e.func.obj
        self._emit_expr(recv)                      # X0 = the blob base
        self.asm.emit(encode_mov_zr_xn(1, 0))      # X1 = base
        self.asm.emit(encode_movz_wd_imm(2, 0))    # X2 = 0
        self.asm.emit(encode_str_xt_xn_imm(2, 1, 0))   # [X1+0] = X2
        self.asm.emit(encode_movz_wd_imm(0, 0))    # None

    def _emit_stop_diagnostic(self, text: str) -> None:
        """`write(2, text, len)` — say WHAT was hit before stopping.

        Named for what it is rather than for its first caller: it was
        `_emit_overflow_diagnostic` while only the integer-overflow trap used
        it, and by then six other bounded stops used it too — a dict with no
        room for its key, a blob past its frame reservation, an int parse, a
        division by zero — none of which is an overflow.  A name that
        describes one of seven call sites is how the eighth gets its own copy,
        and this one is the mechanism ALL of them share.

        The shared half of every bounded stop on this path, and it is a RAW
        SYSCALL rather than a call into the C library's `write`, which is the
        one thing about it that is a decision rather than an accident:

        a `BL` here is an *unfollowable call* as far as
        `arm64_proof_gen.py::_unfollowable_calls` is concerned, and the
        universal theorem HALTS at the first one on the entry's range. A trap
        block that reached libc — once for `write`, once for the `fflush` inside
        `_emit_exit` — would put a call at an address BELOW the program's own
        calls, so the theorem's halt address would be a stop on a guarded path
        rather than the program's call. For the guarded traps that is a
        refusal (`_reached_without_a_condition`: the stop is behind a source
        condition); for a stop the run takes unconditionally it would be a
        theorem about the trap and not about the program. Measured when the
        count-based refusal still existed: with a libc `write`,
        `def main(n): return n + 1` refused with "universal theorem: 2 calls
        this walk cannot follow (…), and ONE halt address cannot discharge
        them"; the count refusal is gone, the halt-at-the-wrong-address
        argument is not. A trap is never the program's answer, so it must not
        be the theorem's halt: zero calls is the right number.

        Darwin's `write` is `x16 = 4` (SYS_write) with `x0`/`x1`/`x2` the fd,
        the buffer and the length — the same register the C library call would
        have taken, because `_emit_exit` above already sets `x16` for
        `SYS_exit` and so fixes the convention. Zero calls, no PLT, and the
        message cannot be reordered by a buffer.

        Two registers the message needs and three the syscall takes, so the
        buffer goes in through `adrp`/`add` on x1 and the two immediates follow;
        nothing is live across this (every caller is on a path that stops), and
        SP needs no adjustment because there is no call any more — which also
        removes the alignment note this method used to carry.

        **The length is `M.diagnostic_length(text)` and not `len(text)`, and
        that is the whole of a defect this used to have.** A `write` length is a
        BYTE count and a message is a Python `str`, so `len` counts characters
        and every non-ASCII one is a byte the program never wrote: measured on
        both architectures, the list-append overflow wrote 774 bytes of a
        778-byte message and stopped mid-word, losing the sentence that names
        what does NOT help. The reader is the shared one so this emitter and
        x86-64's cannot answer it differently, and `test_formal_run.py`'s
        `STDERR_EXACT_CASES` compares each stop's stderr against the message
        byte for byte so the class is a red row rather than a shorter sentence.
        """
        label = self._intern_string(text)
        # X2 is the interned blob's BYTE length, not `len(text)`; the text is
        # UTF-8 and several of the stop messages are not ASCII, which is the
        # truncation `model.diagnostic_length` documents.
        self.asm.emit_adrp_add(1, label)                   # X1 = text
        self.asm.emit(encode_movz_xd_imm(0, 2))            # X0 = fd = stderr
        self.asm.emit(encode_movz_xd_imm(2, M.diagnostic_length(text)))
        self.asm.emit(encode_movz_xd_imm(16, DARWIN_SYS_WRITE))
        self.asm.emit(encode_svc(0x80))

    def _emit_blob_growth_guard(self, what: str, total_reg: int,
                                capacity: int, tag: str) -> None:
        """Stop the program LOUDLY when a blob-producing site's run-time element
        total is past the reservation it made — the ONE guard for `a + b`,
        `xs * n` and `a | b`, and the arm64 twin of
        `formal/x86_64_codegen.py::_emit_blob_growth_guard`.

        Emitted HERE, in front of the copy loops rather than as a branch to a
        block at the end of the site, and that placement is a decision rather
        than a convenience: the check has to be the last thing before anything
        is written into the destination, and a forward branch to a trailing
        block gets that wrong in the only way that matters — the label has to be
        resolved before the loops are emitted, which means the loops sit INSIDE
        the guarded region and the branch skips them instead of the store. This
        form is a forward conditional branch OVER the diagnostic-and-exit, so
        the not-taken path is the code that follows and the taken path never
        returns. It is the shape `_emit_list_append` uses for the same bound on
        the same backend, and the x86-64 twin is the same shape again.

        **These three sites had no guard at all, and that is a silent frame
        overrun rather than a wrong number.** Each one reserves a static
        estimate (`_blob_site_growth`, clamped to the frame's remaining blob
        area) and then copies a run-time element count into it — and the count
        comes from the operands' own `[count]` header words, which no pass over
        the source can read. So when the estimate is low the copy writes past
        the reservation into whatever the frame placed next. Measured on this
        backend before the change, the `for i in range(16000): s = s + [1]`
        program: it built, ran, and printed `len=16001`, i.e. it wrote 16001
        elements into a 65-element region and nothing said so. x86-64's `+` had
        a guard and stopped with a silent `exit(1)`; `*` and `|` had none on
        EITHER backend.

        The stop is loud for the reason `list_append_overflow_message` gives: a
        program whose only symptom is that it stopped, with nothing on either
        stream, is the worst of the three answers this backend can give.
        `model.blob_growth_overflow_message` is shared with x86-64 so the two
        machines cannot name this limit differently — and it is a SIBLING of
        the append message rather than that message, because the two bounds are
        different facts (an append's capacity is the number of append SITES;
        this one's is a static estimate of the element total).

        Unsigned, which is right: both sides are element COUNTS read from count
        words, so a negative one is not a case. The reservation is materialised
        into X16 and the result lands in X17 rather than being a `cmp` immediate,
        because the reservation can be any size the frame allows and `cmp`'s
        immediate forms stop at 12 bits (shifted) — which would make the guard
        silent for every reservation over 4095, i.e. exactly the programs whose
        estimate is most likely to be low. `_emit_mov_imm` is the one
        materialiser of a wide constant here. X16 and X17 are this backend's
        spill scratch (see `_load_var`/`_store_var`) and neither is live across
        a blob-producing site.

        **The condition is `ls`, and the `cbnz` skips on it — so the
        fall-through is the overflow.** Both halves of that are load-bearing and
        both were wrong in the first version, in ways that build and run:

        * `cset … hi` (the "exceeded" case) branched OVER the diagnostic, which
          inverts the guard: every program whose estimate was ADEQUATE printed
          "the run-time element total is larger", and every program that really
          did overrun ran the copy loop into the frame. Measured on
          `for i in range(3): s = s + [1]` — a reservation of 65 against a
          run-time total of 2 — the inverted spelling stopped the program with a
          sentence that is false about it, and nothing else in the suite
          noticed because the program was never run.
        * `encode_cbnz_xn(offset, xn)` branches on XN, and the register tested
          has to be the one the `cset` wrote. Passing `0` — which is what the
          copy loops in this file do, because THEIR cset target is X0 — reads
          whatever the last `_emit_expr` left in X0, which is the RESULT
          register of every one of these emitters. The guard was emitted with a
          reservation of 65 for a program whose run-time total was 5001 and the
          program printed `len=5001` having written 5001 elements into 65 words
          of frame: the exact failure the guard exists to prevent, restored by
          the guard being on the wrong register.

        `test_formal_run.py`'s `check_blob_growth_guards` counts the
        instructions each site contributes, which is what makes a stubbed-out
        guard body fail rather than pass.

        `total_reg` holds the element total the caller computed — `nL + nR` for
        a concatenation and a union, `nL * count` for a repetition — and the
        caller computes it into the register named rather than into X0, because
        X0 is the RESULT register of all three of these emitters.

        `tag` is per-SITE (`cat`/`rep`/`uni`) rather than a bare counter so a
        program with two concatenations gets two distinct labels and a reader
        disassembling it can tell which site a diagnostic came from.
        """
        self._emit_mov_imm("X16", capacity)
        self.asm.emit(encode_cmp_xn_xm(total_reg, 16))
        self.asm.emit(encode_cset_xd_cond(17, "ls"))       # total <= capacity
        self._while_counter += 1
        ok = f"{self.func_name}_{tag}ok{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 17))
        self.asm.emit_label_rel(ok, here_offset=-4)        # fits → skip the block
        self._emit_stop_diagnostic(
            M.blob_growth_overflow_message(what, capacity))
        self._emit_exit(1)
        self.asm.label(ok)

    def _conversion_operand_is_text(self, operand) -> object:
        """True / False / None: does this conversion's operand hold text.

        The three-way answer `model.int_parse_lowering` and
        `model.printf_text_conversion_refusal` are both written against, asked
        here through `model.string_operand_is_string` so that the string reader
        is `_expr_str_kind`'s — the flow-sensitive one that tracks what THIS
        function's emission has bound, a parameter's annotation and a
        `comptime` binding included.

        `False` is positive evidence and comes from the type as well as the
        binding: an operand whose declared type is an integer one is not text
        whatever else this build does or does not know about it. `None` is the
        permissive direction and is the whole reason `int(n)` keeps working —
        an unannotated parameter is a word this build cannot classify.
        """
        if M.string_operand_is_string(self._expr_str_kind(operand)):
            return True
        if M.string_operand_is_string(getattr(
                self._expr_str_kind(operand), "kind", None)):
            return False
        return None

    def _emit_int_parse(self, text_expr, base: int) -> None:
        """`int(s, base)` — `strtoll(s, &end, base)`, and the `end` is checked.

        Three values have to survive the `strtoll` call and there is no
        callee-saved register free, so they go in a 32-byte window:
        `[sp+0]` the string, `[sp+8]` the `endptr` `strtoll` writes, `[sp+16]`
        the value it returns and `[sp+24]` that end pointer parked across the
        `strspn` below. 32 rather than 24 so SP is still 16-byte aligned at the
        call, which is what AAPCS and the C library both assume — the same
        bargain `f.write(s)` makes two hundred lines up.

        **The `endptr` check is the half that must not be skipped.** `strtoll`
        returns 0 for a string with no digits in it and returns the digits it
        managed for one with trailing rubbish, where CPython raises
        `ValueError`; this path has no exception, so the two are refused at run
        time rather than answered. `0` is not available as the answer either —
        `int("0")` is 0, and `formal/hostmods/argparse.mojo`'s own `is_decimal`
        says so — so nothing but the `endptr` distinguishes "parsed zero" from
        "parsed nothing". The stop writes `model.int_parse_trap_message` to fd 2
        first, because a silent exit is the worst of the three answers this
        backend can give (`_emit_list_append`'s own docstring is the argument).

        `base` is a compile-time constant (`model.int_parse_lowering` refuses
        anything else), which is why it is a `movz` immediate and not a
        register: a base read at run time would need a slot of its own to
        survive the call, and it is a different question from a stated one.

        `model.int_parse_overflow_refusal` is asked before anything is emitted,
        and it is the THIRD thing this parse gets wrong that `strtoll` cannot
        report: a string whose value does not fit comes back CLAMPED to
        `LLONG_MAX` with `errno = ERANGE`, and the endptr is at the end of the
        string, so both of the checks below pass and the clamped word is the
        answer. Measured: `int("9223372036854775808")` printed `-1`, exit 0,
        nothing on stderr. Detecting it at run time means reading `errno`,
        which is another C library call (`__error`) and therefore another
        unfollowable call in a block the proof framework has to cross — so the
        foldable case is refused here, precisely, and the rest is
        the known limit that integer overflow at run time is still untrapped (deleted FORMAL doc).
        """
        reason = M.int_parse_overflow_refusal(
            M.fold_literal_expr(text_expr), base)
        if reason:
            raise CodegenError(reason)
        self._while_counter += 1
        trap = f"{self.func_name}_ip{self._while_counter}_trap"
        end = f"{self.func_name}_ip{self._while_counter}_end"
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(text_expr)                        # X0 = s
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))     # [sp+0] = s
        _emit_add_imm(self.asm, 1, 31, 8)                 # X1 = &end
        self.asm.emit(encode_movz_wd_imm(2, base))         # X2 = base
        self._emit_extern_call("strtoll", 3)               # X0 = value
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))    # [sp+16] = value
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))     # X1 = end
        # TWO questions about `end`, and `strtoll`'s answers to them are what
        # CPython's two rules are:
        #
        #   * `end == s` means NO DIGIT was consumed. `*end` is then the NUL of
        #     an empty or all-whitespace string, so the trailing test below would
        #     pass and the parse would answer 0 for `int("")` — which CPython
        #     raises on. The difference is the whole of `strspn`'s `s` versus
        #     CPython's "at least one digit".
        #   * `*end` is a NUL only when the rest of the string is empty. It is
        #     the first TRAILING whitespace when the string was padded, and
        #     CPython accepts that (`int("  41  ")` is 41), so the rest of the
        #     remainder is measured with `strspn` over C's own six whitespace
        #     characters and the test is on what is past THAT. Without it every
        #     padded read stops, which is a false refusal of a program CPython
        #     runs — the one shape `int(user_input)` has.
        #
        # `end` is PARKED at [sp+24] rather than kept in X1 across the call,
        # because `strspn`'s set is the second argument and lands in X1: leaving
        # `end` there made the addition below add the run to the WHITESPACE SET's
        # address, and every parse stopped. The window is 32 bytes for exactly
        # this reason — [sp+24] is the one slot nothing else wanted.
        self.asm.emit(encode_str_xt_xn_imm(1, 31, 24))    # [sp+24] = end
        self.asm.emit(encode_ldr_xt_xn_imm(3, 31, 0))     # X3 = s
        self.asm.emit(encode_sub_xd_xn_xm(4, 1, 3))       # X4 = end - s
        self.asm.emit(encode_cbz_xn(0, 4))                # no digits -> stop
        self.asm.emit_label_rel(trap, here_offset=-4)
        self.asm.emit(encode_mov_zr_xn(0, 1))            # X0 = end
        self.asm.emit_adrp_add(1, self._intern_string(M.C_WHITESPACE))
        self._emit_extern_call("strspn", 2)               # X0 = trailing run
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 24))    # X1 = end
        self.asm.emit(encode_add_xd_xn_xm(1, 1, 0))      # X1 = past the run
        # ONE BYTE, not eight: `*past` is a NUL when the string was consumed,
        # and an 8-byte load at that address has the NUL in its low byte and
        # whatever follows the string in the other seven, so the word is
        # non-zero and every parse of a valid string stops. LDRB zero-extends,
        # so X2 is zero exactly when the byte is the NUL.
        self.asm.emit(encode_ldrb_wd_wn(2, 1, 0))        # W2 = *past
        self.asm.emit(encode_cbnz_xn(0, 2))              # not NUL -> stop
        self.asm.emit_label_rel(trap, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 16))    # X0 = the value
        _emit_add_imm(self.asm, 31, 31, 32)
        self._emit_b_to(end)
        self.asm.label(trap)
        self._emit_stop_diagnostic(M.int_parse_trap_message(base))
        self._emit_exit(M.SHIFT_TRAP_STATUS)
        self.asm.label(end)

    def _emit_file_write(self, e: F.CallExpr) -> None:
        """`f.write(s)` — `write(fd, s, strlen(s))` through the C library.

        `open(...)` on this path is already the C library's `open` (left to the
        extern path, which is right for it: libSystem defines it), so the
        receiver of a file method IS a descriptor and there is no file object
        to take apart. The length has to be computed, because a `char *` here
        has no header — the same reason `len()` of a string is refused."""
        args = list(e.args)
        if len(args) != 1:
            raise CodegenError(
                f"file.write() takes exactly one argument on this path "
                f"(got {len(args)})")
        # Three values have to survive the strlen call and there is no callee-
        # saved register free, so they go in a 32-byte window: [sp+0] the
        # descriptor, [sp+8] the string, [sp+16] the length strlen returns.
        # 32 rather than 24 so SP is still 16-byte aligned at the call, which
        # is what the C library assumes.
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(e.func.obj)               # X0 = fd
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))
        self._emit_expr(args[0])
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 16))     # [sp+16] = length
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))      # X1 = string
        self.asm.emit(encode_ldr_xt_xn_imm(2, 31, 16))     # X2 = length
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))      # X0 = fd
        self._emit_extern_call("write")
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_file_close(self, e: F.CallExpr) -> None:
        """`f.close()` — the C library's `close` on the descriptor."""
        if e.args:
            raise CodegenError(
                f"file.close() takes no arguments on this path "
                f"(got {len(e.args)})")
        self._emit_expr(e.func.obj)
        self._emit_extern_call("close")

    def _emit_open(self, e: F.CallExpr) -> None:
        """`open(path, mode)` — the C library's `open(2)`.

        The mode is a Python spelling (`"w"`) and the C function wants a flag
        word, so the translation happens here rather than at the call: passing
        the mode STRING as the flags word is not a wrong answer, it is a wrong
        SYSTEM CALL — the low bits of a pointer are O_RDONLY and a garbage
        permission word, which is how `open(p, "w")` produced a file nobody
        could read.

        A descriptor is returned whatever happens, and a failure is NOT turned
        into an exit: the language raises for it, and this model has no way to
        raise from inside a call. A program that checks the descriptor sees -1,
        exactly as the C library reports it."""
        args = list(e.args)
        if len(args) not in (1, 2) or e.kwargs:
            raise CodegenError(
                f"open() takes a path and an optional mode on this path "
                f"(got {len(args) + len(e.kwargs)})")
        mode = "r"
        if len(args) == 2:
            mode_arg = args[1]
            if not isinstance(mode_arg, F.StringLiteral):
                raise CodegenError(
                    f"open()'s mode must be a string literal on the formal "
                    f"arm64 path (got {type(mode_arg).__name__}): a string is "
                    f"a bare char * and the flags word is built before the "
                    f"call is emitted")
            mode = mode_arg.value
        flags = M.OPEN_FLAGS.get(mode)
        if flags is None and mode.endswith("+"):
            base = M.OPEN_FLAGS.get(mode[:-1])
            flags = None if base is None else base | M.OPEN_READ_WRITE
        if flags is None:
            raise CodegenError(
                f"open(): mode {mode!r} is not lowered on the formal arm64 "
                f"path (supports {', '.join(sorted(set(M.OPEN_FLAGS)))}, each "
                f"with an optional trailing '+')")
        # [sp+0] = the path, [sp+8] = the flag word. The permission word goes in
        # X2 AND through the variadic tail, because Apple's open(2) reads it
        # from the area (see model.VARIADIC_LIBC); X2 is set as well so the
        # register convention is not violated for anything that does read it
        # there. The result has to be put back in the push slot BEFORE the pop,
        # because the pop loads [sp+0] into X0 and would otherwise hand the
        # caller the path back instead of the descriptor.
        self._emit_expr(args[0])                   # X0 = path
        self.asm.emit(encode_stp_sp_pre(0, 2))
        self._emit_mov_imm("X0", flags)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))      # X0 = path
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))      # X1 = flags
        self._emit_mov_imm("X2", M.OPEN_CRE_MODE)          # X2 = mode
        self._emit_extern_call("open", 3)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))      # keep the result
        self.asm.emit(encode_ldp_sp_post(0, 31))

    def _emit_extern_call(self, symbol: str, total: int = 0) -> None:
        """Call a C library function by name (AAPCS: X0..X7, result in X0).

        Goes through the same variadic convention as the generic extern path
        (`_emit_call`), because the file builtins below are called by name
        rather than through a CallExpr. `total` is how many arguments are in the
        registers right now, which is what decides whether a variadic tail has
        to be laid out; a name that is not variadic ignores it."""
        area = self._emit_variadic_area(symbol, total)
        self.asm.emit_extern_bl(self._dylib_syms.get(symbol, symbol))
        if area:
            self.asm.emit(encode_add_xd_xn_imm(31, 31, area))

    def _emit_variadic_area(self, symbol: str, total: int) -> int:
        """Build a variadic call's unnamed-argument area. Returns bytes to pop.

        Apple arm64 does not pass a variadic function's `...` arguments in
        registers: the caller reserves an area and the i-th unnamed argument
        goes at offset 8*(i-1) from SP as it stands at the call, ascending. The
        values are already in X1..X7 (the ordinary argument shuffle put them
        there), so this copies them down and gives the space back afterwards.

        Returns 0 for a non-variadic callee, and for a variadic one with no
        unnamed arguments — so a call like `printf("hello")` emits exactly what
        it always did."""
        named = M.variadic_named_args(symbol)
        if named is None or total <= named:
            return 0
        unnamed = total - named
        if unnamed > M.VARIADIC_SLOTS:
            raise CodegenError(
                f"call {symbol.lstrip('_')}(): {unnamed} variadic arguments "
                f"exceeds the {M.VARIADIC_SLOTS} the Apple arm64 variadic area "
                f"holds")
        size = 8 * M.VARIADIC_SLOTS
        self.asm.emit(encode_sub_xd_xn_imm(31, 31, size))
        for i in range(unnamed):
            self.asm.emit(encode_str_xt_xn_imm(named + i, 31, 8 * i))
        return size

    def _emit_list_base(self, offset: int) -> None:
        """X9 = address of the list blob at frame_bottom + offset.

        Frame geometry after the prologue (SP grows down):
          [X29+8]  saved LR
          [X29]    saved FP          <- X29
          [X29-16] saved X19,X20
          ...
          [X29-16*npairs-SCRATCH, X29-16*npairs)  scratch:
            high end = spill slots (8*nspill, if any); low end = list/dict
            blobs (grows up from frame bottom, capped at _blob_cap)
        The body only pushes BELOW SP (stp_sp_pre), so this region stays
        free for list blobs. Addressing is X29-relative because SP moves
        during expression evaluation. Exits with base in X9."""
        # One SUB from the frame pointer, not mov-then-three-subs. The total
        # is a compile-time constant, and with the shifted-immediate form it
        # almost always fits in a single instruction; expressing it as
        # separate steps also made the codegen fragile, since the saved-pair
        # and blob offsets are only meaningful relative to the scratch base
        # this line is computing.
        total = _SCRATCH + 16 * self._npairs - offset
        _emit_sub_imm(self.asm, 9, 29, total)

    def _emit_empty_blob(self, count: int = 0, stride: int = M.ELEM_STRIDE,
                         what: str = "empty containers", extra_slots: int = 0,
                         node=None) -> None:
        """A blob of `count` zeroed elements, base in X0.

        `List()`, `List[Int]()`, `bytearray(3)` and the rest of
        `model.EMPTY_BLOB_CTORS`, and it is `_emit_list` with its elements
        deleted — the same layout and the same reservation arithmetic, because
        a container built by a CONSTRUCTOR has exactly the shape a literal with
        `count` zeros has.

        Its own method rather than a call into `_emit_list` with a synthesised
        `ListExpr`, and the reason is that the two are NOT the same code with
        a different argument: `_emit_list` also handles a star-unpack, reserves
        CAPACITY slots when the function appends to the literal, and says
        "list literals exceed the formal frame" when the reservation does not
        fit. None of those applies here — there is nothing to unpack, and
        appending to an empty container built by a CONSTRUCTOR is a different
        question that `_scan_list_caps` does not answer — and a reader who had
        to work out which of `_emit_list`'s four behaviours a constructor
        inherits would be reasoning about the wrong thing. So the shared parts
        (`_emit_list_base`, `_emit_mov_imm`, the store) are the same calls in
        the same order `_emit_list` uses, so the two layouts cannot drift.

        **`count` and `stride` are what make a BYTE blob.** `bytearray(3)` is
        three bytes in CPython, so its blob is `[3][0][0][0]` — one header word
        and three one-byte elements — and `stride` is what makes the difference
        between that and `[3][w0][w1][w2]` visible in the address arithmetic.
        Both come from `model.blob_constructor_lowering` and
        `model.blob_ctor_elem_stride`, so the reservation here cannot disagree
        with the kind the value model gave the name; a blob reserved at the
        word stride whose kind says `byte` is the defect a byte blob exists to
        prevent — `len(b)` right, `b[i]` wrong. The elements are explicitly
        zeroed rather than assumed: the frame
        scratch is not zeroed on entry, and an unwritten byte would be whatever
        the previous blob left there — a right count over arbitrary bytes.
        """
        # `extra_slots` is the APPEND capacity the scan found for this node
        # (`_scan_list_caps`), and it is why a constructor-built blob can grow:
        # `var b = bytearray(); b.append(1)` is the same shape as `xs = [];
        # xs.append(1)`, and the reservation has to cover the appends whichever
        # spelling built the blob. It is asked for by NODE ID, the same key
        # `_emit_list` uses for a literal, so the two paths cannot reserve
        # different numbers for one blob.
        if node is not None:
            extra_slots = max(extra_slots,
                              self._list_caps.get(id(node), 0))
        size = M.BLOB_HEADER_BYTES + (count + extra_slots) * stride
        if self._list_cursor + size > self._blob_cap:
            raise CodegenError(M.frame_blob_refusal(
                what, self._list_cursor + size, self._blob_cap))
        offset = self._list_cursor
        self._list_cursor += size
        if node is not None:
            self._materialised[id(node)] = (offset, size)
        self._emit_list_base(offset)
        self._emit_mov_imm("X10", count)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
        for i in range(count):
            self._emit_list_base(offset)
            if stride == 1:
                self.asm.emit(encode_movz_wd_imm(10, 0))
                self.asm.emit(encode_strb_wd_wn(10, 9, M.BLOB_HEADER_BYTES + i))
            else:
                self._emit_mov_imm("X10", 0)
                self.asm.emit(encode_str_xt_xn_imm(
                    10, 9, M.BLOB_HEADER_BYTES + stride * i))
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    # ── Reading and writing one element of a blob, at any distance ──
    #
    # A blob element `i` is at byte `8*(i+1)` from the blob's base, and the
    # immediate-offset LDR/STR reach 12 bits SCALED by the access size: 4095
    # words, 32760 bytes. Element 4095 is the first one past it. A list literal
    # or a `range()` literal that long used to die inside
    # `encode_str_xt_xn_imm`'s own `assert 0 <= imm12 < 0x1000`, three frames
    # below anything that could name the limit — a bare AssertionError out of
    # the encoder, on a program whose only problem is that it is large.
    #
    # So the offset goes in a REGISTER past the immediate's reach and the
    # register-offset form is used, and the limit that remains is the frame's,
    # which `_reserve_blob`-style checks already state. The immediate form is
    # still used below the threshold because it is one instruction instead of
    # three, and every list anyone writes is below it.
    #
    # X15 is the offset register: locals live in X19..X28 and the temps this
    # emitter uses are X0..X14 and X16..X18, so X15 is dead here. It is written
    # AFTER the value is in place and read by the very next instruction, so it
    # does not have to survive the element's own emission either.
    _BLOB_IMM_MAX = 0x1000 * 8 - 8      # last byte the scaled imm12 names
    _BLOB_OFFSET_REG = 15

    def _emit_blob_store(self, base: int, byte_off: int, val: int) -> None:
        """STR X{val}, [X{base}, #byte_off] — or the register-offset form.

        `base` is the blob's base register (X9, the convention every blob site
        in this file uses) and `byte_off` is a compile-time byte offset into it.
        See `_BLOB_IMM_MAX` for why the second form exists."""
        if byte_off <= self._BLOB_IMM_MAX:
            self.asm.emit(encode_str_xt_xn_imm(val, base, byte_off))
            return
        self._emit_mov_imm(f"X{self._BLOB_OFFSET_REG}", byte_off)
        self.asm.emit(encode_str_xt_xn_xm(
            val, base, self._BLOB_OFFSET_REG))

    def _emit_blob_load(self, base: int, byte_off: int, val: int = 0) -> None:
        """LDR X{val}, [X{base}, #byte_off] — or the register-offset form.

        The load-side twin of `_emit_blob_store`, and for the same reason: the
        tuple-unpack sites index a blob with the same `8*(i+1)` shape and would
        otherwise keep the assert alive one path over from the fix.
        """
        if byte_off <= self._BLOB_IMM_MAX:
            self.asm.emit(encode_ldr_xt_xn_imm(val, base, byte_off))
            return
        self._emit_mov_imm(f"X{self._BLOB_OFFSET_REG}", byte_off)
        self.asm.emit(encode_ldr_xt_xn_xm(
            val, base, self._BLOB_OFFSET_REG))

    def _emit_tstring(self, expr) -> None:
        """A t-string literal → a real Template, built by the runtime.

        The arm this replaces interned a synthetic plain literal
        (`n=` + `{k}` re-spelled) and handed back a `char *`, so
        `t = t"n={k}"` built, ran and held the placeholder text where
        CPython's value is a Template. This one evaluates each field and
        calls the constructors the runtime already ships
        (`mojo_interpolation_new` per field, then `mojo_template_new`
        over the two arrays — both linked into formal images), so the
        word in X0 is a `MojoTStrTemplate *` whose parts are the
        program's, field values included. The x86-64 twin emits the
        same calls over the same parts (`model.tstring_template_parts`
        normalises them once, so neither backend can build a Template
        with a different split).

        The two pointer arrays live in the frame's blob area, reserved
        BEFORE any field is evaluated (the `_emit_list` discipline): a
        field's own emission may call out, and the extern calls below
        certainly do, but neither writes into this function's blob
        region, so an array filled now is still the array the
        constructor reads. The strings' TEXTS are interned `__TEXT`
        bytes, which the constructor `strdup`s; the array of their
        addresses is frame storage the constructor copies out of before
        returning, so nothing here needs to outlive the call.

        `M.tstring_build_refusal` is asked first, and it is the same
        refusal the pipeline asks (`refuse_interpolated_literals`), so a
        caller that reaches an emitter without the pipeline — a
        synthetic node, a unit test — is refused in the same words
        rather than building the nested-spec Template it would
        misdescribe.
        """
        refusal = M.tstring_build_refusal(expr)
        if refusal is not None:
            raise CodegenError(refusal)
        strings, interpolations = M.tstring_template_parts(expr)
        count = len(interpolations)
        strs_off = self._reserve_blob(8 * (len(strings) + count),
                                      "the arrays of a t-string literal")
        interps_off = strs_off + 8 * len(strings)
        # The strings array: interned addresses, no calls between the
        # fills, so the order here cannot be observed.
        for i, text in enumerate(strings):
            self.asm.emit_adrp_add(10, self._intern_string(text))
            self._emit_list_base(strs_off)
            self.asm.emit(encode_str_xt_xn_imm(10, 9, 8 * i))
        # One Interpolation per field: evaluate the field into X0 (the
        # constructor's first argument, the value word), then its text,
        # conversion byte and spec into X1/X2/X3, and store the returned
        # pointer where `mojo_template_new` will read it. The base is
        # recomputed after the call, because the call clobbers X9.
        for i, (expr_text, spec, conv) in enumerate(interpolations):
            self._emit_expr(M.tstring_expr_node(expr_text, expr))
            self.asm.emit_adrp_add(1, self._intern_string(expr_text))
            self._emit_mov_imm("X2", ord(conv) if conv else 0)
            self.asm.emit_adrp_add(3, self._intern_string(spec))
            self._emit_extern_call("mojo_interpolation_new")
            self._emit_list_base(interps_off)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * i))
        self._emit_list_base(strs_off)
        self.asm.emit(encode_mov_zr_xn(0, 9))
        self._emit_list_base(interps_off)
        self.asm.emit(encode_mov_zr_xn(1, 9))
        self._emit_mov_imm("X2", count)
        self._emit_extern_call("mojo_template_new")

    # The `MojoTStrTemplate` and `MojoTStrInterpolation` word offsets, as
    # `runtime/fire_runtime.h` declares them: the Template's `strings` pointer
    # at 0, `interpolations` at 8, `count` at 16; an interpolation's `value` at
    # 0, `expression` at 8, `conversion` (one char byte) at 16 and `format_spec`
    # at 24. `lib/Extern.lean` states the same layout (`TemplateAt`,
    # `InterpolationAt`), and the two are the same numbers. `_TSTR_ICONV`
    # is named for the layout and read by NOBODY here: a word load at 16
    # would take the byte plus seven padding bytes, and the `char *` the
    # read answers is the runtime helper's spelling of that byte (see
    # `_emit_template_field`).
    _TSTR_STRINGS = 0
    _TSTR_INTERPOLATIONS = 8
    _TSTR_COUNT = 16
    _TSTR_IVALUE = 0
    _TSTR_IEXPR = 8
    _TSTR_ICONV = 16
    _TSTR_ISPEC = 24

    def _template_field_parts(self, expr):
        """`(field, member_node, index, member)` for a read of a Template's array fields.

        `field` is `"strings"` or `"interpolations"`, the Template member the
        subscript reads; `member_node` is that `<T>.<field>` node (its `.obj` is
        the Template), `index` is the subscript's index node, and `member` is
        the `.value`/`.expression`/`.conversion`/`.format_spec` read off an
        interpolation, or None when the subscript is the whole read. Returns
        None for anything else, so the caller falls through to the ordinary
        paths.

        Two spellings reach this: `<T>.strings[i]` and
        `<T>.interpolations[i].<member>`. Both are asked of the KIND of the
        Template-valued base (a bound name or a literal), so a name bound to
        some other value with a `.strings` field of its own is not taken."""
        if isinstance(expr, F.SubscriptExpr) \
                and isinstance(expr.obj, F.MemberExpr) \
                and expr.obj.member in ("strings", "interpolations") \
                and self._is_template_base(expr.obj.obj):
            return (expr.obj.member, expr.obj, expr.index, None)
        if isinstance(expr, F.MemberExpr) \
                and isinstance(expr.obj, F.SubscriptExpr) \
                and isinstance(expr.obj.obj, F.MemberExpr) \
                and expr.obj.obj.member == "interpolations" \
                and self._is_template_base(expr.obj.obj.obj):
            return ("interpolations", expr.obj.obj, expr.obj.index,
                    expr.member)
        return None

    def _is_template_base(self, expr) -> bool:
        """True when `expr` is a Template VALUE: a t-string literal, or a name the
        kind map says holds one. The literal is asked by node because
        `_expr_str_kind` does not classify a `TstringLiteral` (the emitter
        builds it, and nothing else on this path needs its kind)."""
        if isinstance(expr, F.TstringLiteral):
            return True
        if self._expr_str_kind(expr) == M.TEMPLATE_KIND:
            return True
        return self._template_base_by_construction(expr)

    def _template_base_by_construction(self, expr) -> bool:
        """Construction-evidence Template bases the kind map cannot see.

        Two shapes, both answered ONLY from construction/store-site
        evidence (the model helpers say so in their docstrings; an
        annotation alone classifies nothing here either):

          * a bare name rewritten from a one-field holder's field
            (`s.t` reaches emission as `s`): exactly one binding, by
            a construction whose stored expression is Template-kind
            (`one_word_local_template_base`);
          * a frame-slot field off a receiver/holder whose EVERY
            construction in the image stores a Template-kind value
            (`template_field_base_established` — the image-wide form
            of `_constructed_field_kind`'s unanimity, for bases whose
            construction sites live in other functions, notably a
            method's `self`).

        x86-64's twin carries the same two arms under the same model
        helpers, so the backends cannot disagree about a base.
        """
        try:
            cur = self._cur_fn

            def _kind_of(fn_, node):
                return self._vkinds_for(fn_.name, fn_, frozenset()).kind_of(node)

            if isinstance(expr, F.IdentExpr):
                if M.one_word_local_template_base(
                        cur, expr.name, self._structs, _kind_of):
                    return True
                owner = M.method_owner_struct(
                    self._structs, getattr(cur, "name", None))
                if owner is not None \
                        and expr.name in M.struct_receivers(owner):
                    sole = M.struct_sole_field_name(owner)
                    if sole:
                        return M.template_field_base_established(
                            self._structs,
                            list((self._functions or {}).values()),
                            owner.name, sole, _kind_of)
                return False
            if isinstance(expr, F.MemberExpr) \
                    and isinstance(expr.obj, F.IdentExpr):
                if self._template_store_established(expr, _kind_of):
                    return True
                owner = M.method_owner_struct(
                    self._structs, getattr(cur, "name", None))
                if owner is not None \
                        and expr.obj.name in M.struct_receivers(owner):
                    cands = [owner]
                else:
                    cands = self._frame_candidates.get(expr.obj.name) or ()
                for st in cands:
                    if M.template_field_base_established(
                            self._structs,
                            list((self._functions or {}).values()),
                            st.name, expr.member, _kind_of):
                        return True
        except Exception:
            pass
        return False

    def _template_store_established(self, expr, kind_of) -> bool:
        """Store-site evidence for a `<root>.<field>` Template base: the
        nearest PRECEDING store to that field in the current function
        stores a Template-kind value (encounter order over the body,
        the order emission visits them).  An augmented store, or a
        nearest store of any other kind, answers False — the slot
        word at this read is then not established by a store this
        function performed.  x86-64's twin is identical in substance.
        """
        cur = self._cur_fn
        if cur is None or not isinstance(expr.obj, F.IdentExpr):
            return False
        root, field = expr.obj.name, expr.member
        nodes = []

        def _walk(node_):
            if node_ is None or isinstance(node_, (str, int, float, bool)):
                return
            if isinstance(node_, (list, tuple)):
                for _x in node_:
                    _walk(_x)
                return
            if isinstance(node_, dict):
                for _x in node_.values():
                    _walk(_x)
                return
            nodes.append(node_)
            for _f in getattr(node_, "__dataclass_fields__", {}):
                _walk(getattr(node_, _f))

        _walk(getattr(cur, "body", None) or [])
        read_idx = next((i for i, n in enumerate(nodes) if n is expr), None)
        if read_idx is None:
            return False
        last_kind = None
        for node in nodes[:read_idx]:
            tgt = getattr(node, "target", None)
            if isinstance(node, F.AugAssignStmt) \
                    and isinstance(tgt, F.MemberExpr) \
                    and isinstance(tgt.obj, F.IdentExpr) \
                    and tgt.obj.name == root and tgt.member == field:
                return False
            if isinstance(node, F.AssignStmt) \
                    and isinstance(tgt, F.MemberExpr) \
                    and isinstance(tgt.obj, F.IdentExpr) \
                    and tgt.obj.name == root and tgt.member == field:
                try:
                    last_kind = kind_of(cur, node.value)
                except Exception:
                    return False
        return last_kind == M.TEMPLATE_KIND

    def _template_field_kind(self, expr):
        """The kind a Template field read answers, or None when it is not one.

        `<T>.strings[i]`, `<T>.interpolations[i].expression`,
        `<T>.interpolations[i].format_spec` and `.conversion` are `char *`
        words, so they are `str`, which is what `printf("%s")` and the
        string-comparison arms ask — `.conversion` is its helper-spelled
        text (`None` or the one character), which renders and compares
        exactly as CPython renders that value, and the None-sensitive
        questions are refused for it by `_is_template_conversion_value`'s
        readers rather than by the kind. `.value` is the boxed word and has no kind
        of its own here (the value's type is the interpolated expression's,
        which the Template does not carry), so it is answered as None and the
        ordinary integer read decides, as it does for any other word."""
        parts = self._template_field_parts(expr)
        if parts is None:
            return None
        field, _member_node, _index, member = parts
        if field == "strings" and member is None:
            return M.STR_KIND
        if field == "interpolations" and member in ("expression",
                                                     "format_spec",
                                                     "conversion"):
            return M.STR_KIND
        return None

    def _is_template_conversion_read(self, expr) -> bool:
        """True when `expr` IS a `.conversion` read, directly spelled.

        Structural only (the `_template_field_parts` shape with the
        `conversion` member): asked by `_note_binding`, where the
        question is what a name was just bound FROM, and by
        `_is_template_conversion_value` for the direct spelling."""
        parts = self._template_field_parts(expr)
        return parts is not None and parts[3] == "conversion"

    def _is_template_conversion_value(self, expr) -> bool:
        """True when `expr`'s word is a `.conversion` TEXT value.

        The direct read, or a name `_note_binding` marked when bound
        from one (aliases keep the mark). This is the test the
        None-sensitive questions ask — truthiness, a comparison against
        `None` or the string `"None"`, `len()`, a non-`%s` printf
        conversion — because those questions answered from the text
        (`"None"` is truthy, length 4, never identical to `None`) are
        wrong for the no-conversion case, while rendering and string
        comparison are exactly right. A conversion value that flows
        through a call, a list or a frame field loses the mark with its
        provenance, the same boundary `_fd_vars` states for descriptors;
        that remainder is the bug doc's, not this predicate's to guess at.
        """
        if self._is_template_conversion_read(expr):
            return True
        if isinstance(expr, F.WalrusExpr):
            # `(c := t.interpolations[0].conversion)` binds AND reads in
            # one spelling: the walrus's value is the read, whatever it
            # was bound to moments earlier.
            return self._is_template_conversion_value(expr.value)
        return isinstance(expr, F.IdentExpr) \
            and expr.name in self._conversion_vars

    def _refuse_template_conversion_none_compare(self, op, left, right) -> None:
        """Refuse a `.conversion` compared with `None` (or with `"None"`).

        The word in hand is the conversion's TEXT, so `is None` would
        compare a pointer against the None word and answer False for the
        case CPython answers True, and `== "None"` would answer True for
        it by strcmp. `==`/`!=` against any other string, and against
        another conversion, are content comparisons the text answers
        correctly, so they pass. Asked in `_emit_binop` AND in
        `_emit_branch_unless`: a comparison in a condition never reaches
        `_emit_binop` on this backend (the branch shortcut decides it
        from CMP/strcmp flags), so asked only there the same comparison
        is a build error as a value and a wrong branch as a condition —
        measured: `1 if conv is None else 0` built on arm64 while the
        assignment spelling refused.
        """
        if op not in ("is", "is not", "==", "!="):
            return
        for _side, _other in ((left, right), (right, left)):
            if not self._is_template_conversion_value(_side):
                continue
            if M.is_none_expression(_other):
                raise CodegenError(M.template_conversion_refusal(
                    _side, f"compared with None (`{op} None`)"))
            if op in ("==", "!=") \
                    and isinstance(_other, F.StringLiteral) \
                    and F.decoded_literal(_other) == "None":
                raise CodegenError(M.template_conversion_refusal(
                    _side,
                    f"compared with the string `\"None\"` (`{op} \"None\"`)"))

    def _emit_template_field(self, expr) -> bool:
        """Lower `<T>.strings[i]`, `<T>.interpolations[i].value`, `.expression`,
        `.format_spec` and `.conversion`.

        Returns False when `expr` is not a Template array-field read at all.
        Every OTHER Template field read is refused by name here, with the
        shared `template_member_refusal` text, so a bare
        `.interpolations[i]` or a non-literal index is never read as a word
        of the struct. `.conversion` is the one member with no word behind
        it — one char byte at `_TSTR_ICONV` — so its load is the record
        pointer handed to `mojo_interpolation_conversion_str`
        (`M.TSTRING_CONVERSION_HELPER`), whose `char *` answer (the text
        `None`, or the one character) is the read's word: the same helper
        and the same typing the compiled lowering routes this member
        through. The None-sensitive questions are refused for that text
        by their own readers (`_is_template_conversion_value`), not here.

        The load: the Template pointer (the base, emitted into X0), then the
        array word at its offset, then the element at `8*i`, then the field.
        Each step is a load out of the struct the constructor wrote, so the
        offsets are the ones `_TSTR_*` names and nothing else is read.

        A literal base (`(t"...").strings[i]`) has its parts in the source, so
        an index past its count is refused at compile time
        (`template_index_refusal`). A base bound to a name does not: the name
        may be rebound on another branch, so the literal index is checked at
        RUN TIME against the struct's own count word, and an out-of-range read
        says what it hit and exits 1 (the shape every out-of-range subscript
        has here), rather than reading the next word of the array."""
        parts = self._template_field_parts(expr)
        if parts is None:
            return False
        field, member_node, index, member = parts
        if not isinstance(index, F.IntLiteral):
            raise CodegenError(M.template_member_refusal(member_node))
        if field == "interpolations":
            if member not in ("value", "expression", "format_spec",
                              "conversion"):
                raise CodegenError(M.template_member_refusal(expr))
            member_off = {"value": self._TSTR_IVALUE,
                          "expression": self._TSTR_IEXPR,
                          "format_spec": self._TSTR_ISPEC}.get(member)
        base = member_node.obj
        i = index.value
        if isinstance(base, F.TstringLiteral):
            strings, interps = M.tstring_template_parts(base)
            limit = len(strings) if field == "strings" else len(interps)
            if i >= limit:
                raise CodegenError(M.template_index_refusal(
                    expr, field, i, limit))
        self._emit_expr(base)                   # X0 = the Template pointer
        if not isinstance(base, F.TstringLiteral):
            # Run-time bound against the struct's `count` word. The strings
            # array holds count + 1 entries (index <= count) and the
            # interpolations array holds count (index < count).
            self._sub_counter += 1
            sid = self._sub_counter
            ok_label = f"{self.func_name}_tstr{sid}_ok"
            self._emit_blob_load(0, self._TSTR_COUNT, 1)   # X1 = count
            self._emit_mov_imm("X2", i)
            self.asm.emit(encode_cmp_xn_xm(1, 2))          # count - index
            self._emit_b_cond_to("hs" if field == "strings" else "hi",
                                 ok_label)
            self._emit_stop_diagnostic(M.subscript_out_of_range_message(
                M.spelled(expr), f"Template {field} array"))
            self._emit_exit(1)
            self.asm.label(ok_label)
        if field == "strings":
            self._emit_blob_load(0, self._TSTR_STRINGS, 0)   # X0 = strings
            self._emit_blob_load(0, 8 * i, 0)                # X0 = strings[i]
            return True
        self._emit_blob_load(0, self._TSTR_INTERPOLATIONS, 0)  # X0 = records
        self._emit_blob_load(0, 8 * i, 0)                      # X0 = record i
        if member == "conversion":
            # The record pointer is already X0, which is where the helper
            # takes its argument; its `char *` answer comes back in X0.
            # No word is loaded at `_TSTR_ICONV`: that byte plus its
            # padding is not a value anything may read as one.
            self._emit_extern_call(M.TSTRING_CONVERSION_HELPER)
            return True
        self._emit_blob_load(0, member_off, 0)                 # the field
        return True

    def _emit_list(self, expr: F.ListExpr) -> None:
        """Allocate a list blob: [count:i64][elem0]...[elemN-1].

        If `_in_heap_return` is true, allocate on heap and return pointer in X0.
        Otherwise stack-allocate in frame: [count:i64][elem0]...[elemN-1].

        X0 exits holding the blob address. Elements are int64s or string/inner-list
        pointers. Star-unpack elements have no compile-time length and raise.

        The blob is allocated with CAPACITY slots, not `n` of them, when the
        function appends to this literal (see `_scan_list_caps`): the count
        field still starts at `n`, so every reader of the blob is unchanged,
        and the slots past the count are the room `append` writes into."""
        has_star = any(isinstance(el, F.UnaryOp) and el.op == "*"
                       for el in expr.elements)
        if has_star:
            self._emit_list_star(expr)
            return
        n = len(expr.elements)
        cap = max(n, self._list_caps.get(id(expr), n))
        size = 8 * (1 + cap)
        
        if self._in_heap_return:
            # Allocate on heap
            self._emit_heap_list(expr, n, cap, size)
            return
        
        if self._compr_reloc:
            # The per-iteration base in place of a fixed blob. This literal is
            # the ELEMENT (or a container inside the element) of a
            # comprehension whose element `model.comprehension_element_is_
            # relocatable` accepts, so iteration i writes the container into
            # slot i of a `cap`-slot array: the base is the array plus the
            # result's count times the slot size, read at run time, and it is
            # recomputed after every element emission exactly the way the
            # fixed path recomputes after one.
            res_offset, slots = self._compr_reloc[-1]
            array_off = self._reserve_blob(slots * size,
                                           "comprehension element array")
            self._materialised[id(expr)] = (array_off, size)
            self._emit_relocated_list_base(res_offset, array_off, size)
            self._emit_mov_imm("X10", n)
            self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
            for i, el in enumerate(expr.elements):
                self._emit_expr(el)
                self._emit_relocated_list_base(res_offset, array_off, size)
                self._emit_blob_store(9, 8 * (i + 1), 0)
            if n == 0:
                self._emit_relocated_list_base(res_offset, array_off, size)
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return
        if self._list_cursor + size > self._blob_cap:
            raise CodegenError(M.frame_blob_refusal(
                "a list literal", self._list_cursor + size, self._blob_cap))
        offset = self._list_cursor
        self._list_cursor += size
        self._materialised[id(expr)] = (offset, size)

        self._emit_list_base(offset)
        self._emit_mov_imm("X10", n)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
        for i, el in enumerate(expr.elements):
            self._emit_expr(el)
            # Recompute base: element emission (calls, ADRP, …) clobbers X9.
            self._emit_list_base(offset)
            self._emit_blob_store(9, 8 * (i + 1), 0)
        if n == 0:
            self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_heap_list(self, expr: F.ListExpr, n: int, cap: int, size: int) -> None:
        """Allocate a list blob on heap and return pointer in X0."""
        # size = 8 * (1 + cap) = count(8) + elements(cap*8)
        # Call heap.list_alloc(cap) which returns pointer to [count][elements...]
        self._emit_call(F.CallExpr(
            func=F.IdentExpr(name="heap.list_alloc", line=0, col=0),
            args=[F.IntLiteral(value=cap, line=0, col=0)],
            line=0, col=0
        ))
        # X0 now holds the heap list pointer
        # Initialize count to 0
        self._emit_expr(F.CallExpr(
            func=F.IdentExpr(name="heap.list_count_set", line=0, col=0),
            args=[F.IdentExpr(name="x0", line=0, col=0), F.IntLiteral(value=0, line=0, col=0)],
            line=0, col=0
        ))
        # Get elements pointer (count_ptr + 1)
        # X0 has the list pointer, we need to get elements pointer = count_ptr + 1
        # We'll use a helper or inline the pointer arithmetic
        # For now, use a simple approach: store pointer in a temp register
        self.asm.emit(encode_mov_zr_xn(19, 0))  # X19 = list pointer
        
        # Initialize count to 0
        self._emit_call(F.CallExpr(
            func=F.IdentExpr(name="heap.list_count_set", line=0, col=0),
            args=[F.IdentExpr(name="x19", line=0, col=0), F.IntLiteral(value=0, line=0, col=0)],
            line=0, col=0
        ))
        
        # Get elements pointer = count_ptr + 1
        # X19 = list pointer, we need count_ptr = X19, elements = count_ptr + 1
        # elements = X19 + 8 (since count is first 8 bytes)
        # We'll compute this when storing elements
        
        # Emit elements
        for i, el in enumerate(expr.elements):
            self._emit_expr(el)
            # Store element at elements[i] = list_ptr + 8 + i*8
            # list_ptr is in X19, element offset = 8 + i*8
            self.asm.emit(encode_ldr_xt_xn_imm(16, 19, 8 + i * 8))  # X16 = &elements[i]
            self.asm.emit(encode_str_xt_xn_imm(0, 16, 0))  # *X16 = X0 (element value)
        
        # Set count to n
        self._emit_call(F.CallExpr(
            func=F.IdentExpr(name="heap.list_count_set", line=0, col=0),
            args=[F.IdentExpr(name="x19", line=0, col=0), F.IntLiteral(value=n, line=0, col=0)],
            line=0, col=0
        ))
        
        # Return list pointer in X0
        self.asm.emit(encode_mov_zr_xn(0, 19))

    def _emit_binop(self, e: F.BinaryOp) -> None:
        op = e.op
        # A Template `.conversion` compared with `None` (or with the string
        # `"None"`, its own no-conversion spelling) is refused here, ahead
        # of every compare arm — and in `_emit_branch_unless` too, where a
        # condition's comparison never reaches this method.
        self._refuse_template_conversion_none_compare(op, e.left, e.right)
        # `&`, `^` and `-` between two SETS are lowered here; everything else
        # with a blob operand goes to the shared gate below.
        if self._maybe_emit_set_binop(e.left, e.right, op):
            return
        # Any operator that reaches the integer ALU or the flag-setting compare
        # with a `char *` operand is refused, and this is the only place that
        # knows both operand kinds before that happens. Measured on the
        # pre-change tree, on BOTH backends: `print("ab" + "cd")` printed `[]`
        # on arm64 and segfaulted on x86-64 — one wrong answer and one crash
        # from one line of source — and `s ^ t` returned 4 on arm64 and 28 on
        # x86-64, which is the same defect with the crash replaced by two
        # architectures disagreeing about a number neither computed. See
        # `model.string_binary_refusal`, which is the one table both backends
        # ask and which holds the measurements.
        reason = M.string_binary_refusal(
            op, self._expr_str_kind(e.left), self._expr_str_kind(e.right),
            left=e.left, right=e.right, fn=self._cur_fn,
            untyped_callee=self._untyped_callee,
            left_is_set=self._expr_is_set_like(e.left),
            right_is_set=self._expr_is_set_like(e.right))
        if reason is not None:
            raise CodegenError(reason)
        # `|` on a container is a SET UNION only between two SETS, and it must
        # be asked HERE rather than at the concat branch below, because that
        # branch recognises a dict blob by `_is_container_expr`, which does not
        # list `F.DictExpr` — so `d | {"b": 2}` skipped it and reached the
        # integer ALU's `ORR` on two addresses. Measured on this tree: reported
        # 1 where CPython reports 2, and reported 0 for
        # `{"a": 1, "b": 2} | {"c": 3}` where CPython reports 3. `_expr_str_kind`
        # DOES classify both operands as blobs — a dict is a counted blob too —
        # so this is the site that knows. `+` is deliberately not gated: a
        # concatenation is exactly what CPython means by `+` on two lists and
        # two tuples, and it is lowered below.
        if op == "|" and (M.container_operand_is_blob(
                self._expr_str_kind(e.left))
                or M.container_operand_is_blob(self._expr_str_kind(e.right))):
            reason = M.container_union_refusal(
                M.spelled(e.left), M.spelled(e.right),
                self._expr_is_set_like(e.left), self._expr_is_set_like(e.right),
                left_is_dict=self._is_dict_subscript(e.left),
                right_is_dict=self._is_dict_subscript(e.right))
            if reason is not None:
                raise CodegenError(reason)
        # `&`, `-`, `^` between two BLOBS are SET ALGEBRA, and the shared gate
        # now DEFERS them (see `model.SET_ALGEBRA_OPS`), so this is the site
        # that decides.  Lowered here only for two SETS, which is what CPython
        # defines them for; anything else is refused by name rather than
        # reaching the integer ALU with two blob ADDRESSES, which is the
        # measured bug the gate was widened for (`s & {2}` answered 2 on arm64
        # and 163061056 on x86-64, `s - {2}` SIGSEGVed on both).  `-`, `&` and
        # `^` are also ordinary integer operators, and the blob test is what
        # keeps this off `a - b` for two words.
        if op in M.SET_ALGEBRA_OPS and (
                M.container_operand_is_blob(self._expr_str_kind(e.left))
                or M.container_operand_is_blob(self._expr_str_kind(e.right))):
            left_set = self._expr_is_set_like(e.left)
            right_set = self._expr_is_set_like(e.right)
            if left_set and right_set:
                self._emit_set_op(e.left, e.right, op)
                return
            raise CodegenError(M.set_algebra_refusal(
                op, M.spelled(e.left), M.spelled(e.right),
                left_set, right_set, backend_has_emitter=True))
        # Comparisons
        cmp_conds = {
            "<=": ("ls", "le"),
            ">": ("hi", "gt"),
            "==": ("eq", "eq"),
            ">=": ("cs", "ge"),
            "<": ("cc", "lt"),
            "!=": ("ne", "ne"),
            # Identity on the formal path is unboxed integer value equality
            # (no heap objects, no interning table).
            "is": ("eq", "eq"),
            "is not": ("ne", "ne"),
        }
        if op in cmp_conds:
            # A FRAME ADDRESS has no order, and the flag-setting compare below
            # would decide one by where the allocator put the two objects.
            self._refuse_frame_order_operand(op, e.left)
            self._refuse_frame_order_operand(op, e.right)
            if op in ("==", "!=") and self._emit_strcmp_flags(e.left, e.right):
                self.asm.emit(encode_cset_xd_cond(
                    0, "ne" if op == "!=" else "eq"))
                return
            left, right, u, s, reading = self._cmp_spec(op, e.left, e.right)
            self._emit_cmp(left, right, u, s, float_reading=reading)
            return

        # Short-circuit `and`/`or` produce a value in X0 (Python semantics:
        # return the deciding operand, not a bitwise mix). Conditions still
        # truthiness-test X0 with CBZ after the whole expression. Bitwise
        # ops stay in the ALU table below.
        if op in ("and", "or"):
            self._emit_and_or(e.left, e.right, is_or=(op == "or"))
            return

        # IEEE-754 binary64.  Asked HERE, after the comparisons and the
        # short-circuit operators and before the integer ALU, because the three
        # claims overlap and this is the one place that knows both operand kinds
        # before either lowering runs: `*` is a repetition for a blob and an
        # `FMUL` for a double, `+` is a concat for a blob and an `FADD`, and
        # `/` is a truncating integer divide for two words and an `FDIV` for
        # two doubles.  `model.float_binary_refusal` is the one decision both
        # backends ask, and it REFUSES the two shapes that would otherwise be
        # silently wrong: a mixed double/integer pair (there is no promotion
        # here, and picking a side loses either a fraction or a rounding) and
        # `//`/`%`/`**` on two doubles (the integer lowering of each is
        # reachable, and truncating `7.0 // 2` to `3` is not CPython's `3.0`).
        left_kind = self._expr_str_kind(e.left)
        right_kind = self._expr_str_kind(e.right)
        float_refusal = M.float_binary_refusal(
            op, left_kind, right_kind, M.spelled(e), left=e.left,
            right=e.right)
        if float_refusal is not None:
            raise CodegenError(float_refusal)
        if (op in M.FLOAT_BINARY_MNEMONICS
                and left_kind == M.FLOAT_KIND
                and right_kind == M.FLOAT_KIND):
            self._emit_float_binary(op, e.left, e.right)
            return

        # List/set concat under container context (for-iterable, membership
        # RHS) or when either side is a container literal / producer.
        if op in ("+", "|") and (
                self._container_ctx > 0
                or self._is_container_expr(e.left)
                or self._is_container_expr(e.right)):
            if op == "+":
                self._emit_list_concat(e.left, e.right)
            else:
                self._emit_set_union(e.left, e.right)
            return

        if op == "*" and (self._is_container_expr(e.left)
                          or self._is_container_expr(e.right)):
            left_is = self._is_container_expr(e.left)
            if left_is and self._is_container_expr(e.right):
                raise CodegenError(M.list_repeat_operands_refusal(
                    M.spelled(e.left), M.spelled(e.right)))
            blob, count_expr = ((e.left, e.right) if left_is
                                else (e.right, e.left))
            n = self._static_int(count_expr)
            if n is None:
                raise CodegenError(M.list_repeat_count_refusal(
                    M.spelled(e), M.spelled(count_expr)))
            self._emit_list_repeat(blob, n)
            return

        # Bitwise ALU — evaluate both sides.
        alu = {
            "+": encode_add_xd_xn_xm,
            "-": encode_sub_xd_xn_xm,
            "*": encode_mul_xd_xn_xm,
            "&": encode_and_xd_xn_xm,
            "|": encode_orr_xd_xn_xm,
            "^": encode_eor_xd_xn_xm,
        }
        if op in alu:
            self._emit_expr(e.left)
            self.asm.emit(encode_stp_sp_pre(0, 2))
            # `p + k` on a POINTER is element arithmetic, not address arithmetic:
            # Mojo's `Pointer[T].__add__` moves `k` ELEMENTS, so the offset has
            # to be scaled by the pointee's width or `p + 1` on a `Pointer[Int64]`
            # reads the second element. The scale is emitted and not assumed, and
            # `model.pointer_offset_scale` is the ONE predicate that says when —
            # the same call `_offset_scale` makes when the load asks whether the
            # address it is about to read through is already scaled, so the two
            # architectures and the two halves of a dereference cannot disagree.
            # A one-byte pointee is the identity scale and is not emitted at all,
            # so every `char *` program is byte-identical to what it was.
            scale = M.pointer_offset_scale(self._cur_fn, e) if op in ("+", "-") \
                else None
            self._emit_expr_to(e.right, "X1")
            if scale:
                self.asm.emit(encode_movz_wd_imm(2, scale))
                self.asm.emit(encode_mul_xd_xn_xm(1, 1, 2))
            self.asm.emit(encode_ldp_sp_post(0, 2))
            result_t = common_type(self._ttype(e.left), self._ttype(e.right))
            # `model.int_overflow_traps`'s two halves, asked in the order the
            # value exists: the build-time half — a `+`, `-` or `*` whose
            # operands the build can FOLD is decided here, and a refusal
            # carrying the exact CPython value is a better answer than a
            # wrapped number or a status code — and the run-time half, the
            # same predicate over a value the build CANNOT know, which a
            # plain `ADD`/`SUB`/`MUL` used to answer with the hardware's
            # modulo-2^64 wrap (exit 0, empty stderr, the deleted FORMAL
            # integer-overflow-untrapped doc's `VARIABLE_ROWS` table is the
            # measurement that pinned it). That
            # half is `_emit_int_alu_checked`: the flag-setting instruction
            # and the branch into the trap block, with the trap the one
            # answer this path has for a value the target cannot hold.
            #
            # The build-decidable case that FITS stays on the plain
            # instruction: `fold_overflow` has just said the run-time answer
            # is the exact one, so the checked sequence would be a branch
            # the run can never take, and an image whose every constant
            # `5 + 7` carries a trap block is a bigger proof for the same
            # theorem. "The build knows" is the SAME test `fold_overflow`
            # applies to its own tuple — both operands fold to a NON-BOOL
            # int — because a folded `True` is unknown to IT, and a
            # `True + n` that the build does not refuse must be the one the
            # run checks.
            if M.int_overflow_traps(op, result_t, pointer_arith=bool(scale)):
                reason = M.fold_overflow(op, e.left, e.right, result_t,
                                         pointer_arith=bool(scale))
                if reason:
                    raise CodegenError(reason)
                decided = all(isinstance(v, int) and not isinstance(v, bool)
                              for v in (M.fold_literal_expr(e.left),
                                        M.fold_literal_expr(e.right)))
                if not decided:
                    self._emit_int_alu_checked(op)
                else:
                    self.asm.emit(alu[op](0, 0, 1))
            else:
                self.asm.emit(alu[op](0, 0, 1))
            if op in ("+", "-", "*"):
                self._emit_trunc(result_t)
            return

        if op in ("in", "not in"):
            self._emit_membership(e.left, e.right, invert=(op == "not in"))
            return

        if op in ("/", "//", "%", "<<", ">>", "**"):
            self._emit_div_shift_pow(e, op)
            return

        raise CodegenError(
            f"unsupported binary operator {op!r} on the formal arm64 path")

    # ── integer overflow: the check, and the trap it branches to ──────────
    #
    # `model.int_overflow_traps` is the decision and everything below is its
    # instruction selection, for the reason `division_floors` gives: the test
    # IS the rule, and a rule written out in two backends is two rules that
    # agree only until one of them is edited. The x86-64 emitter is
    # `_emit_two_sided` plus its own `_emit_int_alu_checked`, and it asks the
    # same predicate about the same promotion.
    #
    # The measured defect this replaces is in `model.py`'s integer-overflow
    # section: `9223372036854775807 + 1` answered 0, `4000000000 * 4000000000`
    # answered 1983905792 and `0 - 9223372036854775807 - 2` answered -1, with
    # exit 0 and nothing on stderr, on BOTH architectures.

    def _emit_int_alu_checked(self, op: str) -> None:
        """`a OP b` for `+`/`-`/`*` with X0 = a and X1 = b, trapping on overflow.

        Three shapes, because the architecture gives three ways to ask and they
        are not the same cost:

        | op | sequence | why it is the right test |
        |---|---|---|
        | `+` | `ADDS X0, X0, X1` ; `B.vs` | A64 sets V on a signed overflow, and `ADDS` is the add that sets it |
        | `-` | `SUBS X0, X0, X1` ; `B.vs` | the same V, from the subtract |
        | `*` | `SMULH X2, X0, X1` ; `MUL X0, X0, X1` ; `EOR X2, X2, X0` ; `LSR X2, X2, #63` ; `CBNZ X2` | the product FITS iff the high half IS the sign extension of the low half, and no flag-setting multiply exists |

        The multiply is the one that is not a single instruction, and the
        reason is worth stating because "use the CPU's overflow flag" is the
        obvious move and does not exist here: `MUL` writes no flag at all, and
        `SMULH` is the only instruction on this target that computes the high
        half. So the check is the two halves, and `SMULH` runs BEFORE `MUL`
        because it reads the operands while `MUL` overwrites X0 with the low
        half.

        **`high == low` is NOT the test, and it is the mistake worth writing
        down**: for `6 * 7` the high half is 0 and the low half is 42, so the
        halves are unequal and `high == low` traps on the most ordinary
        multiplication there is (measured: `a = 6 * 7` exited 1 with the
        overflow message). The test is `high == sext(low)`, and that identity
        is exactly "`bit 63` of `high XOR low` is set" — the two agree iff they
        agree in sign, because `sext(low)` carries `low`'s sign and
        `low`'s magnitude.

        So the tail is an `EOR` and a read of bit 63, and the read is a
        `LSR #63` + `CBNZ` rather than a `TBNZ #63` because
        `encode_tbnz_xn_bit` refuses a bit above 31 — its own assertion says
        so and names this alternative. Four extra instructions on a multiply is
        the honest cost of an architecture with no overflow flag on `MUL`; the
        alternative is a wrong number.

        `X2` is the scratch: at this point in `_emit_binop` the only live values
        are the two operands (the stack was already popped), and X2 is not one
        of them.
        """
        if op == "+":
            self.asm.emit(encode_adds_xd_xn_xm(0, 0, 1))
            self._emit_int_overflow_trap(op, "vs")
            return
        if op == "-":
            self.asm.emit(encode_subs_xd_xn_xm(0, 0, 1))
            self._emit_int_overflow_trap(op, "vs")
            return
        if op == "*":
            # The product fits in 64 bits exactly when the HIGH word (smulh) is
            # the sign extension of the LOW word (mul), i.e. hi == lo asr 63 in
            # every bit. The earlier sequence tested only bit 63 of hi XOR lo
            # (`lsr #63`), which misses an overflow whose high word is nonzero
            # but whose low word's top bit equals it: `triple(2**63 - 1)` wrapped
            # to 9223372036854775805 and exited 0. The fix is the full test:
            # sign(lo) into a scratch, XOR into hi, a zero result means it fits.
            # x1 is the second operand, dead once `mul` has read it.
            self.asm.emit(encode_smulh_xd_xn_xm(2, 0, 1))
            self.asm.emit(encode_mul_xd_xn_xm(0, 0, 1))
            self.asm.emit(encode_asr_xd_xn_imm(1, 0, 63))
            self.asm.emit(encode_eor_xd_xn_xm(2, 2, 1))
            self._emit_int_overflow_trap(op, None, reg=2)
            return
        raise CodegenError(
            f"internal: no checked arm64 sequence for {op!r}")

    def _emit_int_overflow_trap(self, op: str, cond: str, reg=None) -> str:
        """The branch into an inline overflow trap, and the trap itself.

        Two entry shapes, because the architecture has two ways to say "this
        computation did not fit" and they are not the same instruction:

          * `cond` — a `B.cond` over the FLAGS. `+` and `-` set V through
            `ADDS`/`SUBS` and there is nothing else to ask.
          * `reg` — a `CBNZ` over a REGISTER. The multiply has no flags to read
            (`MUL` writes none and `SMULH` writes none), so its test is a
            value: the bit-63 test, already shifted down to bit 0.

        The shared half — the `B` over the block, the `write(2)`, the flush and
        the `SYS_exit` — is here and is one method rather than one per
        operator, because `model.int_overflow_trap_message` is one sentence per
        operator and the scaffolding is none of them. Two copies of the
        scaffolding is how the shift trap and the int-parse trap came to differ
        in whether they flushed.

        Nothing here preserves a register: the block ends in an exit, so the
        value the operation was computing is not live on the far side, and the
        `B` over the block is unconditional because the branch into it has
        already been spent.

        Returns the label control falls through to, which is where the caller
        continues.
        """
        self._if_counter += 1
        tid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_ovf{tid}_t"
        ok = f"{fn}_ovf{tid}_k"
        if reg is None:
            self.asm.emit(encode_b_cond(cond, 0))
        else:
            self.asm.emit(encode_cbnz_xn(0, reg))
        self.asm.emit_label_rel(trap, here_offset=-4)
        self._emit_b_to(ok)
        self._emit_int_overflow_trap_block(op, trap, ok)
        return ok

    def _emit_int_overflow_trap_block(self, op: str, trap: str, ok: str) -> None:
        """The overflow trap block every entry shape on this backend branches
        into: the label, the one-sentence diagnostic on fd 2, and the stop at
        `INT_OVERFLOW_TRAP_STATUS`.

        The shared half of `_emit_int_overflow_trap` (the flag/register branch
        after a `+`/`-`/`*`) and `_emit_div_overflow_precheck` (the sentinel
        before a `//`), which need the block without either of their branches.
        One emission of the scaffolding rather than one per caller, for the
        reason `_emit_int_overflow_trap` states: the diagnostic and the status
        are `model.py`'s and the two should not be able to drift."""
        self.asm.label(trap)
        self._emit_stop_diagnostic(M.int_overflow_trap_message(op))
        self._emit_exit(M.INT_OVERFLOW_TRAP_STATUS)
        self.asm.label(ok)

    def _emit_div_overflow_precheck(self, op: str) -> None:
        """The `//` overflow PRE-check: trap on `INT64_MIN // -1`, the one
        division whose answer does not fit.

        Measured on this machine before the shape was written: `SDIV` of the
        overflowing pair answers the dividend and leaves the flags `N = 1,
        Z = 0, C = 1, V = 0` — the SAME pattern `SDIV` of `INT64_MIN, 1`
        leaves, which is why no flag a POST-check could read names the case
        (the round had assumed the ARM set V; the CPU disagrees), and the
        x86-64 twin's `IDIV` raises `#DE` on the pair and dies on SIGFPE
        before any flag exists at all. So the check is a sentinel over the two
        operands — the one exact characterization — and it runs BEFORE the
        divide on BOTH backends. On this backend each constant goes into X2
        in MOVZ/MOVK instructions before a REGISTER compare, not into an
        immediate:
        the 12-bit immediate of the 64-bit data-processing compare is
        sign-extended into bits [63:12], so the smallest value it reaches is
        -4096 and -1 (0xffff_ffff_ffff_ffff) is not in the class — measured,
        `CMP X1, #0xfff` with X1 = -1 leaves BNE taken, and the x86 twin's
        sign-extended 8-bit immediate is the one form that does reach it:

            MOV X2, #0xffffffffffffffff   ; the overflow DIVISOR
            CMP X1, X2
            B.ne  ok
            MOV X2, #0x8000000000000000   ; INT64_MIN, the overflow DIVIDEND
            CMP X0, X2
            B.ne  ok
            <the trap block>
        ok:
            SDIV X2, X0, X1              ; the divide the check protects

        The caller is the division arm with X0 = dividend and X1 = divisor.
        X2 is the quotient destination the `SDIV` after `ok` writes, and each
        constant is MOVed before the CMP that reads it, so the reuse is safe,
        and the trap block ends in an exit, so nothing here preserves a
        register.

        The branches are not recorded as source conditions: no `if` the
        program wrote is behind them, the reading arm64's own guards apply
        (a recorded branch would claim a source-level conditional that is not
        there), and the walk follows them down both edges and closes the trap
        branch at its `BL` to the exit stub, which is the `+`/`-`/`*` trap's
        close.
        """
        self._if_counter += 1
        tid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_ovf{tid}_t"
        ok = f"{fn}_ovf{tid}_k"
        self._emit_mov_imm("X2", -1)
        self.asm.emit(encode_cmp_xn_xm(1, 2))
        self.asm.emit(encode_b_cond("ne", 0))
        self.asm.emit_label_rel(ok, here_offset=-4)
        self._emit_mov_imm("X2", M.INT64_MIN)
        self.asm.emit(encode_cmp_xn_xm(0, 2))
        self.asm.emit(encode_b_cond("ne", 0))
        self.asm.emit_label_rel(ok, here_offset=-4)
        self._emit_int_overflow_trap_block(op, trap, ok)

    def _emit_float_to_int_range_trap(self) -> None:
        """Trap if the double in V0 does not fit in an `Int64` after truncation.

        The run-time half of the double→int decision, the twin of the build's
        `float_to_int_refusal`: the same two constants
        (`model.FLOAT_TO_INT_HI` / `FLOAT_TO_INT_LO`), the same inequality, and
        the same status as the integer overflow trap, so a reader who has seen
        an overflow stop does not learn a second way a program with no answer
        leaves. The caller has already moved the word into V0 (the FCVTZS that
        follows does the same thing), so the test compares V0 to the constants
        in V1.

        X1 and V1 are scratch: at this point in the type-constructor path the
        only live value is the double being converted (X0, and now V0), the
        rest of the function's values are frame slots, and the block ends in
        an exit, so nothing is preserved — the convention the shared half of
        `_emit_int_overflow_trap` states for its own scratch.

        **A NaN is routed past the range checks before they run, and the route
        is the one flag no range condition reads.** The encoder's spec sheet
        (and `model.py`) print an UNORDERED FCMP as `NZCV = 0011`
        (`C = 1, V = 1, Z = 0`), on the footing of which `GE` and `LE` both
        read false for a NaN. Measured on this machine, an unordered compare
        leaves `NZCV = 0100` (`C = 1, V = 0, Z = 0`) — the same pattern as
        "greater" — so `B.ge` IS taken for a NaN, and the first measurement of
        this helper stopped `Int(nan)` with an OverflowError where CPython and
        the x86-64 half (`ucomisd` + `jae`, ordered-only) both give the
        saturation `model.float_int_conversion_note` records. The pre-check is
        `fcmp d0, d0`: a real value equals itself (`Z = 1`), a NaN is
        unordered with itself (`Z = 0`), and `Z` is the one flag the
        difference reads in — so `B.ne` carries a NaN straight to `ok`, past
        both checks, into the FCVTZS that gives it the saturation answer.
        After the pre-check every compare is ordered, where `GE` and `LE` are
        exactly the two inequalities CPython's OverflowError is. CPython does
        not answer a NaN either — it raises `ValueError` — but this block is
        the OverflowError trap, the one stop this path has for a conversion
        the target cannot signal, and spending it on a different error would
        attribute the stop to a range a NaN does not have. The saturation is
        the recorded divergence instead (`model.float_int_conversion_note`),
        and each machine's hardware gives it its own: `FCVTZS` answers 0,
        `CVTTSD2SI` answers `INT64_MIN`.
        """
        self._if_counter += 1
        tid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_dovf{tid}_t"
        ok = f"{fn}_dovf{tid}_k"
        # NaN pre-check, ordered (Z=1) for a real value and UNORDERED (Z=0)
        # for a NaN; B.ne routes the NaN to the saturation conversion.
        self.asm.emit(encode_fcmp_dn_dm(0, 0))
        self.asm.emit(encode_b_cond("ne", 0))
        self.asm.emit_label_rel(ok, here_offset=-4)
        # x >= 2^63: GE over `x ? 2^63`, which CPython's OverflowError is.
        # (Ordered-only: a NaN took the branch above, so GE cannot see the
        # unordered pattern this machine leaves behind.)
        self._emit_mov_imm("X1", M.float_literal_bits(M.FLOAT_TO_INT_HI))
        self.asm.emit(encode_fmov_gpr_to_v(1, 1))
        self.asm.emit(encode_fcmp_dn_dm(0, 1))
        self.asm.emit(encode_b_cond("ge", 0))
        self.asm.emit_label_rel(trap, here_offset=-4)
        # x <= -2^63 - 2048: LE over `x ? LO`, the same "truncation past
        # INT64_MIN" test the CPython side states.
        self._emit_mov_imm("X1", M.float_literal_bits(M.FLOAT_TO_INT_LO))
        self.asm.emit(encode_fmov_gpr_to_v(1, 1))
        self.asm.emit(encode_fcmp_dn_dm(0, 1))
        self.asm.emit(encode_b_cond("le", 0))
        self.asm.emit_label_rel(trap, here_offset=-4)
        # In range: skip the block. Without this branch an in-range value
        # falls into the trap, which is how the first measurement of this
        # helper answered `OverflowError` for 3.9.
        self._emit_b_to(ok)
        self.asm.label(trap)
        self._emit_stop_diagnostic(M.float_to_int_trap_message())
        self._emit_exit(M.INT_OVERFLOW_TRAP_STATUS)
        self.asm.label(ok)

    def _emit_strcmp_flags(self, l, r) -> bool:
        """`l == r` on two STRINGS as `strcmp(l, r) == 0`. True if it emitted.

        The flags are left EQ (or the caller's negation of it) with nothing
        after them, so the value path CSETs and the branch path B.conds — the
        same split `_emit_cmp` / `_emit_cmp_flags` already make for integers.

        WHY CONTENT, measured rather than assumed. `==` on two strings used to
        compare the two POINTERS. That is right for two interned literals —
        interning is by content, so equal literals are the same object — and
        wrong for every derived interior pointer, which is exactly what
        `lstrip` returns and what every sub-range method would return:

            m = "  abc".lstrip()
            if m == "abc": ...        # NOT taken, on both backends

        A correct program taking the wrong branch, which is worse than a wrong
        number: nothing downstream can tell. `is` / `is not` keep the pointer
        compare, which for them is the answer and not an approximation of it;
        `model.string_comparison_lowering` is what keeps the two pairs apart and
        is shared with the x86-64 backend so they cannot come apart there.

        The 32-byte scratch area and the load-back are the same shape
        `_emit_str_affix` uses for `strncmp`, for the reason its comment gives:
        an expression leaves its value in X0, and a nested call clobbers every
        caller-saved register, so both operands have to survive the call.
        """
        if M.string_comparison_lowering(
                "==", self._expr_str_kind(l), self._expr_str_kind(r),
                l, r) != M.STRING_COMPARE_CONTENT:
            return False
        # [sp+0] l, [sp+8] r, [sp+16] len(r). The same scratch area and the
        # same store-then-reload discipline `_emit_str_affix` uses for
        # `strncmp`, for the reason its comment gives: an expression leaves its
        # value in X0, and a call clobbers every caller-saved register, so
        # both operands and the length have to survive the two calls.
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(l)
        # X0 for BOTH stores, and that is the contract `_emit_expr` states: an
        # expression leaves its value in X0. Storing X1 instead is the kind of
        # slip that works until the register allocator moves something into X1.
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))
        self._emit_expr(r)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))        # X0 = r
        self._emit_extern_call("strlen")                    # X0 = len(r)
        self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))        # n = len(r) + 1
        self.asm.emit(encode_mov_zr_xn(2, 0))                # X2 = n
        # X1 is reloaded from the slot AFTER the strlen, not before it: a call
        # clobbers every caller-saved register, so a pointer parked in X1
        # before the call is garbage after it. Measured — with the reload
        # before the call, `"abc" == "abc"` was FALSE on arm64 and TRUE on
        # x86-64, which is the worst shape a two-backend lowering can have.
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))        # X1 = r
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))        # X0 = l
        self._emit_extern_call(M.STRING_COMPARE_SYMBOL, 3)  # X0 = 0 iff equal
        # The SP restore comes BEFORE the compare on purpose: ADD (immediate)
        # sets no flags on this architecture, but putting it first means the
        # CMP below is unconditionally the last flag-setter, which is a
        # property a reader can check rather than one they have to know.
        _emit_add_imm(self.asm, 31, 31, 32)
        self.asm.emit(encode_cmp_xn_imm(0, 0))              # EQ iff equal
        self._signed = False
        return True

    def _emit_cmp_operands(self, l, r) -> None:
        """`l` in X0 and `r` in X1, both surviving any CALL either one makes.

        Split out of both compares — the integer `CMP` and the floating `FCMP`
        — for the reason the integer one already did it inline: an expression
        leaves its value in X0, and evaluating the right operand can be a call
        that clobbers every caller-saved register.  The pair is therefore pushed
        through the stack BEFORE the right operand is evaluated and popped after,
        and the two compares share that so a `double` comparison cannot be the
        one that forgets it.
        """
        self._emit_expr(l)
        self.asm.emit(encode_stp_sp_pre(0, 2))
        self._emit_expr_to(r, "X1")
        self.asm.emit(encode_ldp_sp_post(0, 2))

    def _emit_fcmp_flags(self, l, r) -> None:
        """FCMP Dn, Dm on two doubles, flags only — no CSET.

        The two operands arrive in X0/X1 and leave in D0/D1, which is the whole
        window a double spends in the caller-saved V file: two moves to get
        there and one `FCMP` while it is there, with the result back in X0 for
        whoever asked.  AAPCS marks V0..V7 caller-saved, so a V register is not a
        place a value can live between statements — which is exactly why a
        `double` needs no change to this backend's frame layout, its spill code
        or its register allocator.

        ONE of those two moves is not a move.  `float_comparison` answers "is
        this pair a double comparison" for a MIXED pair too (`2.0 == 2`), and
        the integer operand's word is a value rather than a bit pattern, so it
        is CONVERTED (`SCVTF`) where a double's word is moved.  Moving an
        integer's word compares its bits against a double — `2.0 == 2` was
        FALSE on both backends — and `model.float_comparison_promotes` is the
        one reader of which side is which.  The conversion ROUNDS, which is the
        same limit `float_binary_refusal` states for arithmetic.
        """
        self._emit_cmp_operands(l, r)
        for vreg, gpr, operand in ((0, 0, l), (1, 1, r)):
            if M.float_comparison_promotes(self._expr_str_kind(operand)):
                self.asm.emit(encode_scvtf_dn_xn(vreg, gpr))
            else:
                self.asm.emit(encode_fmov_gpr_to_v(vreg, gpr))
        self.asm.emit(encode_fcmp_dn_dm(0, 1))
        # `_signed` selects between the two condition strings the CALLER passed,
        # and for a double the caller passes the same one in both slots (see
        # `_cmp_spec`), so which way this is set cannot change the answer.  It is
        # set rather than left alone because leaving a stale value would make
        # the value path pick the previous comparison's signedness.
        self._signed = False

    def _emit_float_binary(self, op: str, l, r) -> None:
        """`l op r` on two doubles, as one FADD/FSUB/FMUL/FDIV, X0 = result.

        The three instructions after the operand separation are the entire
        lowering, and each is load-bearing:

        * the two `FMOV`s put the operands in D0/D1, because the integer ALU
          would add the PATTERNS — `1.5 + 2.25` was `ADD` of 0x3FF8000000000000
          and 0x4002000000000000, which builds and answers a number CPython
          never wrote.
        * the FP operation is what ROUNDS.  A double's bit pattern is not a
          fixed-point number: `0.1 + 0.2` is not `0.3`'s pattern, and only the
          unit's rounding produces the one CPython prints.
        * the `FMOV` back to X0 is this backend's contract — an expression leaves
          its value in X0 — so without it every caller downstream reads whatever
          word the last integer operation left there.

        No truncation follows, and that is the difference from the integer ALU's
        tail: a `double` has no declared narrower width to be cut to, and
        `_emit_trunc`'s `common_type` over a `FloatLiteral` would have nothing
        honest to say.
        """
        # `FLOAT_BINARY_MNEMONICS` is `(arm64, x86_64)` and this backend reads
        # column 0; x86-64 reads column 1.  One table decides what each operator
        # MEANS and each backend owns how it spells it, which is why adding an
        # operator is one row and not two.
        self._emit_cmp_operands(l, r)
        self.asm.emit(encode_fmov_gpr_to_v(0, 0))
        self.asm.emit(encode_fmov_gpr_to_v(1, 1))
        self._emit_float_op_on_vregs(op)

    def _emit_float_op_on_vregs(self, op: str) -> None:
        """The FP operation of `op` on D0 and D1, leaving the result in X0.

        The shared tail of `_emit_float_binary` and the augmented subscript
        store: the caller has put the left operand in D0 and the right in D1
        (and so X1 still holds the right operand's bits, which is what the
        divide-by-zero guard reads). One place for the operator's meaning
        (`FLOAT_BINARY_MNEMONICS`) and its guard, so the two forms cannot
        answer differently about the same operator.
        """
        emit = {
            "fadd": encode_fadd_dd_dn_dm, "fsub": encode_fsub_dd_dn_dm,
            "fmul": encode_fmul_dd_dn_dm, "fdiv": encode_fdiv_dd_dn_dm,
        }[M.FLOAT_BINARY_MNEMONICS[op][0]]
        if op == "/" and M.raise_float_divides_by_zero_is_an_exception():
            self._emit_float_divide_by_zero_guard()
        self.asm.emit(emit(0, 0, 1))
        self.asm.emit(encode_fmov_v_to_gpr(0, 0))

    def _emit_float_divide_by_zero_guard(self) -> None:
        """Leave with status 1 when the DIVISOR in D1 is zero, around an FDIV.

        CPython raises `ZeroDivisionError` for `x / 0.0` on doubles, and IEEE-754
        does not: `FDIV` by a zero divisor answers `+inf` (or `-inf`, or NaN for
        `0.0/0.0`) and keeps going. So without this guard the backend computed a
        NUMBER for a program CPython refuses and then ran the lines after it —
        measured on both backends, `x = 1.0/0.0` printed `b` and exited 0 where
        CPython prints `a` and exits 1, which is the "wrong but exit 0" answer
        nothing in this compiler can detect on its own.

        **The test is on the BIT PATTERN, in the integer file, and it is the
        integer test shifted left by one.** A double is zero iff its pattern is
        `+0.0` (`0`) or `-0.0` (`1 << 63`), and `LSL #1` drops the sign bit and
        shifts the rest up, so `LSL X2, X1, #1` is zero for exactly those two
        patterns and non-zero for every other — including NaN, whose payload is
        non-zero, which is right: `1.0/nan` is `nan` in CPython and does not
        raise.

        Testing it this way rather than with `FCMP D1, D31` is deliberate and is
        about the proof layer, not the code: `FCMP` sets NZCV to `0011` for an
        unordered compare, so an `EQ` branch on it needs the model to reason
        about a case the integer rules already cover, whereas a `CBZ` on a
        shifted register is the exact shape `_emit_div_shift_pow`'s integer
        `div0` guard already emits, and the proof generators already treat a
        codegen-internal `CBZ` with no source condition by closing the taken arm
        as dead when the register holds a compile-time non-zero constant (which
        is what `1.0 / 2.5` gives it). One shape for both divides is one shape
        for the model to carry.

        Not `_record_cond_branch`: neither the integer guard nor this one has an
        AST condition behind it, and recording it would claim a source-level
        `if` the program never wrote.
        """
        self._if_counter += 1
        cid = self._if_counter
        fn = self.func_name
        div0_label = f"{fn}_fdv{cid}_z"
        ok_label = f"{fn}_fdv{cid}_ok"
        self.asm.emit(encode_lsl_xd_xn_imm(2, 1, 1))
        self.asm.emit(encode_cbz_xn(0, 2))
        self.asm.emit_label_rel(div0_label, here_offset=-4)
        self._emit_b_to(ok_label)
        self.asm.label(div0_label)
        # The same `_emit_exit(1)` an integer divide-by-zero and a failed
        # `assert` leave behind, so "the program stopped here" has one shape
        # and the status one value on this path.
        self._emit_exit(1)
        self.asm.label(ok_label)

    def _cmp_spec(self, op: str, l, r):
        """`(left, right, unsigned_cond, signed_cond, float_reading)` for a compare.

        One reader for BOTH compare paths — the value path through `_emit_cmp`
        and the branch path through `_emit_branch_unless_cmp` — for the reason
        `_cmp_conds` exists: they did once answer differently about what `<`
        means, and a comparison that evaluates one way and branches the other is
        a wrong branch with nothing to notice it.

        For a double the answer also carries the OPERAND ORDER, because that is
        the part of the decision with no local spelling: `a > b` is `FCMP b, a`
        followed by the condition `<` uses, and the swap is in `model.py` so
        that x86-64, whose compare has a different set of usable conditions, is
        answering the same question rather than the same instruction.  For an
        integer the order is untouched and the two conditions are the table's.
        """
        decided = M.float_comparison(op, self._expr_str_kind(l),
                                     self._expr_str_kind(r))
        if decided is not None:
            first_is_left, reading = decided
            cond = ARM64_FLOAT_READINGS[reading]
            return (l, r, cond, cond, reading) if first_is_left else (
                r, l, cond, cond, reading)
        u, s = self._cmp_conds()[op]
        return l, r, u, s, None

    def _emit_cmp_flags(self, l, r, unsigned_cond: str, signed_cond: str,
                        float_reading=None) -> None:
        """CMP (or FCMP) only — no CSET.

        Split out of _emit_cmp so a conditional can branch on the flags
        directly. With the CSET in the middle, `if a < b` cost cmp + cset +
        cbz: the boolean was materialised into a register only for the very
        next instruction to read it back. B.cond reads the flags the compare
        already set.

        `float_reading` is what `_cmp_spec` decided for this pair of operands;
        a non-None value makes the compare `FCMP` instead of `CMP`, and the two
        condition strings the caller passed are the FLOATING ones in that case
        (the same one in both slots), which is why the `signed` selector below
        cannot change the answer."""
        if float_reading is not None:
            self._emit_fcmp_flags(l, r)
            return
        self._emit_cmp_operands(l, r)
        self.asm.emit(encode_cmp_xn_xm(0, 1))
        self._signed = cmp_signed(common_type(self._ttype(l), self._ttype(r)))

    def _emit_truthy_word(self, expr, reg: str = "X0") -> None:
        """Evaluate `expr` into `reg` so that its ZERONESS is its truthiness.

        THE truthiness conversion, and every site that tests a condition for
        truth rather than for equality goes through it. What it produces is a
        WORD whose zero/nonzero is the answer — not a 0/1 — so a branch site
        can keep the `cmp #0` / `cbz` pair it already had and a value site
        (`s and k`) can use the word directly, which is what Python's `and`/
        `or` want anyway (they return an operand, not a bool).

        Three lowerings, chosen by `model.truthy_lowering` on the operand's
        kind, and the flag ZERONESS is the same for all of them:

          TRUTHY_NONZERO         the word itself. Right for an integer (the
                                only falsy integer is 0) and for a FRAME
                                ADDRESS, whose truthiness is pointer
                                truthiness — a frame is never mapped at 0.
          TRUTHY_FROM_STRLEN     `strlen(s)`. The empty string is a NON-NULL
                                pointer, so the row above would say it is
                                truthy; `strlen("") == 0` is the answer, and
                                it is the same computation `len(s)` makes
                                with a symbol this backend already calls.
          TRUTHY_FROM_BLOB_FIELD one load from offset 0. A list blob is
                                `[count:i64][elem…]`, so its truthiness IS
                                its count — and an empty list blob's count
                                is 0, so `if []:` was FALSE-for-the-right-
                                reason only by accident before this.

        The empty string is the case that separates a correct lowering from a
        null test, so it is the case to check any change here against.

        A SHORT-CIRCUIT CHAIN is handled here rather than in the three rows
        above, and it is the row that is easy to miss: `a and b` is a value
        whose truthiness is not the truthiness of the word it evaluates to.
        Python's `and`/`or` return an OPERAND, and the operand that survives
        can be an empty string or an empty list — so `if f and e:` with
        `e = []` selects `e`, and testing the selected word for zeroness says
        truthy because an empty list blob lives in a frame at a non-zero
        address. Measured on both backends, that printed `1` where Python
        prints `0`. The rule is the honest one and needs no kind at all:

            truthy(a and b)  =  truthy(a) and truthy(b)
            truthy(a or b)   =  truthy(a) or  truthy(b)

        — so this RECURSES into both operands and never materialises the chain
        as a value, which is what makes the answer independent of which operand
        the chain happens to return.
        """
        if isinstance(expr, F.BinaryOp) and expr.op in ("and", "or"):
            self._if_counter += 1
            tid = self._if_counter
            fn = self.func_name
            join = f"{fn}_trv{tid}_j"
            self._emit_truthy_word(expr.left)
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            # or: nonzero → the left's word is already the answer; and: zero →
            # the left's word is already the answer. Only the right operand is
            # ever evaluated, which is the whole of short-circuiting.
            self.asm.emit(encode_cbnz_xn(0, 0) if expr.op == "or"
                          else encode_cbz_xn(0, 0))
            self.asm.emit_label_rel(join, here_offset=-4)
            self._emit_truthy_word(expr.right)
            self.asm.label(join)
            return
        # A Template `.conversion`'s TEXT has no truthiness to test: the
        # no-conversion case is falsy in CPython (`None`) and its spelling
        # `"None"` is a four-character string, so the strlen lowering below
        # would call it truthy. Asked here, where every condition — `if`,
        # `while`, a ternary, `not`, an `and`/`or` operand — arrives, and
        # refused by name (`template_conversion_refusal`) rather than
        # answered from the spelling. The `and`/`or` recursion above asks
        # this per operand, so a chain holding a conversion refuses there.
        if self._is_template_conversion_value(expr):
            raise CodegenError(M.template_conversion_refusal(
                expr, "tested for truthiness"))
        # An `Optional` is the FOURTH lowering, and it is asked before the kind
        # table because the kind cannot carry it: an `Optional[Bool]` is
        # INT_KIND, and `TRUTHY_NONZERO` — "the word itself" — would say that
        # `Some(False)` (the word 0) is falsy and that a `None` for a payload
        # whose niche is not 0 is truthy. Both are wrong, and Mojo's own
        # `Optional.__bool__` says what the answer is: `not
        # self._value.isa[_NoneType]()`, i.e. "does this Optional HAVE a value"
        # and not "is the payload truthy" (`std/collections/optional.mojo:449`).
        # So the test is `word != niche`, which is a 0/1 and not a word — the
        # one row here that does not leave the payload in place, and it cannot.
        ann = self._optional_receiver_annotation(expr)
        payload = M.optional_payload_annotation(ann)
        if payload is not None:
            niche, why = M.optional_none_word(payload, self._structs)
            if niche is None:
                raise CodegenError(why)
            self._emit_expr(expr)
            self._emit_mov_imm("X2", niche)
            self.asm.emit(encode_cmp_xn_xm(0, 2))
            self.asm.emit(encode_cset_xd_cond(0, "ne"))
            if reg != "X0":
                self.asm.emit(encode_mov_zr_xn(_reg_num(reg), 0))
            return
        how = M.truthy_lowering(self._expr_str_kind(expr), expr)
        if how == M.TRUTHY_FLOAT:
            # `if x:` on a double is `x != +0.0`, and it is asked of the FP unit
            # rather than tested as a word because the two disagree on exactly
            # one input: `-0.0` has the bit pattern 0x8000000000000000, which a
            # `CMP #0` test calls non-zero, and CPython calls `-0.0` false.
            # Every other double — nonzero finite, both infinities, every NaN —
            # has nonzero bits AND is truthy, so a differential test over
            # ordinary values cannot see the difference; it takes a negation.
            # The `FCMP` reads X0 against a `+0.0` that `FMOV D1, XZR`
            # materialises, because the integer zero register IS the double
            # zero's pattern.
            self._emit_expr_to(expr, reg)
            self.asm.emit(encode_fmov_gpr_to_v(0, _reg_num(reg)))
            self.asm.emit(encode_fmov_gpr_to_v(1, 31))
            self.asm.emit(encode_fcmp_dn_dm(0, 1))
            self.asm.emit(encode_cset_xd_cond(
                _reg_num(reg), ARM64_FLOAT_READINGS[M.FLOAT_NE]))
            self._signed = False
            return
        self._emit_expr_to(expr, reg)
        if how == M.TRUTHY_FROM_STRLEN:
            if reg != "X0":
                self.asm.emit(encode_mov_zr_xn(0, _reg_num(reg)))
            self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        elif how == M.TRUTHY_FROM_BLOB_FIELD:
            self.asm.emit(encode_ldr_xt_xn_imm(
                _reg_num(reg), _reg_num(reg), 0))

    def _static_bit_mask(self, e):
        """The bit number `e` selects, or None when `e` is not a single bit.

        A mask is written two ways and both are ordinary: `x & 8` and
        `x & (1 << 3)` are the same question. `_static_int` answers only the
        first on purpose — its callers want a LITERAL (a `range` bound, a slice
        index), and folding arithmetic into it would change what they accept —
        so the shift is folded HERE, where the question is "is this a power of
        two" and a second reader is not a second implementation of the same one.

        None for zero, for a negative mask, and for anything that is not exactly
        one bit: `x & 255` asks about eight bits and `x & -1` is a Python
        identity this path does not need to recognise.
        """
        value = self._static_int(e)
        if value is None and isinstance(e, F.BinaryOp) and e.op == "<<":
            base = self._static_int(e.left)
            shift = self._static_int(e.right)
            if base is not None and shift is not None and 0 <= shift <= 63:
                value = base << shift
        if value is None or value <= 0 or (value & (value - 1)):
            return None
        return value.bit_length() - 1

    def _bit_test_mask(self, cond):
        """`(operand, bit, negated)` for a TEST OF ONE BIT, else None.

        `x & 8`, `x & (1 << 3)` and `8 & x` are the same question and the
        ARCHITECTURE has one instruction for it: TBZ/TBNZ reads a single bit of
        a register and branches, so the mask never has to be built, the `cmp`
        never runs, and the three instructions this used to spend become one.
        That is 49,645 TBNZ and 25,037 TBZ in the 200-binary instruction mix
        `tools/arm64_insn_audit.py` disassembles — the two largest genuinely
        uncovered entries, and they were unreached because the encoder had no
        caller. Between them they are 1.85% of every instruction a real
        compiler emits.

        `negated` is the `not` spelling, and it is a different INSTRUCTION and
        not a different way of spelling the same one: `if not (x & 8):` holds
        when the bit is CLEAR, so the branch that leaves it is taken when the bit
        is SET, which is TBNZ. Emitting TBZ there would be a program that builds,
        runs and answers the other way round.

        Three shapes, and refusing the fourth is the point:

          * the mask is a single bit, by either spelling above. `x & 0xff` is
            not a bit test — it asks whether any of eight bits is set — and
            answering it with a TBZ would be a wrong answer, so it falls through
            to the general path and stays right;
          * the mask may be written either way round, because `&` is commutative
            in Python and a reader writes both;
          * the base must be a LOAD this backend can put in a register on its
            own. Anything that needs a conversion, a call or a frame address is
            declined, because the bit test is only cheaper when the operand is
            already a word and a frame address has no bits to read.

        The bit is capped at 31 and the reason is in the ENCODER: the b40 form
        (bits 32-63) relocates imm14, and encoding that from memory of the spec
        is how you get a branch to the wrong address. `encode_tbz_xn_bit` raises
        rather than guess, and this declines before reaching it so a bit >= 32
        is a correct AND/CMP rather than an exception out of the middle of a
        branch.
        """
        negated = False
        if isinstance(cond, F.UnaryOp) and cond.op == "not":
            negated = True
            cond = cond.operand
        if not (isinstance(cond, F.BinaryOp) and cond.op == "&"):
            return None
        left, right = cond.left, cond.right
        for operand, mask in ((left, right), (right, left)):
            bit = self._static_bit_mask(mask)
            if bit is None:
                continue
            if bit > 31 or not self._is_pure_expr(operand):
                return None                 # see the docstring for both
            return operand, bit, negated
        return None

    def _emit_branch_unless_bit_test(self, cond, false_label: str) -> bool:
        """`if x & (1 << n):` as ONE instruction. True if it emitted.

        `_emit_branch_unless`'s first arm, and it comes before the comparison
        arm because a bit test is not a comparison: there are no flags to read
        and no boolean to round-trip through a register, which is the same
        argument the B.cond wiring makes and the same reason this one records a
        `cond_branch` — the proof generator filters `if` tests by the PC the
        codegen named, and a branch it was not told about would be attributed
        some other block's source condition.

        Which of the two, from the polarity rather than from the shape: this
        function branches on the FALSE case, so `if x & 8:` is TBZ (false is the
        bit clear) and `if not (x & 8):` is TBNZ. Both are recorded, and both
        are two-way with `pc + 4` on the fallthrough, which is why the proof
        generator's block scanner treats them as the `cbz` kind.
        """
        found = self._bit_test_mask(cond)
        if found is None:
            return False
        operand, bit, negated = found
        self._emit_expr(operand)            # X0 = the word
        self._record_cond_branch()
        self.asm.emit(encode_tbnz_xn_bit(bit, 0, 0) if negated
                      else encode_tbz_xn_bit(bit, 0, 0))
        self.asm.emit_label_rel(false_label, here_offset=-4)
        return True

    def _flag_test_pair(self, cond):
        """`(left, right, negated)` for a TEST OF TWO WORDS, else None.

        `x & y`, `y & x` and the `not` of either, with BOTH sides already a word
        this backend can put in a register. The single-bit case above keeps its
        own answer (TBZ/TBNZ), so this is the remainder: `x & 0xff` is not a bit
        test and an immediate mask is not here either — `_emit_binop` has a
        one-instruction AND-immediate for that, and putting the immediate in a
        register to spend it on a TST would be three instructions either way.

        `negated` flips the branch, and for the same reason the bit-test arm's
        does: this function branches on the FALSE case, and `not (x & y)` holds
        when the AND is zero, so the branch that leaves it is taken when the AND
        is NONZERO.
        """
        negated = False
        if isinstance(cond, F.UnaryOp) and cond.op == "not":
            negated = True
            cond = cond.operand
        if not (isinstance(cond, F.BinaryOp) and cond.op == "&"):
            return None
        left, right = cond.left, cond.right
        # A static mask on either side is the AND-immediate's shape and stays
        # with it; a call is a call; and a name this function holds as a FRAME is
        # an address, whose `&` is not a question about bits.
        for operand in (left, right):
            if self._static_int(operand) is not None:
                return None
            if not self._is_pure_expr(operand):
                return None
            if (isinstance(operand, F.IdentExpr)
                    and operand.name in self._frame_holders):
                return None
        return left, right, negated

    def _is_word_load(self, e) -> bool:
        """True when `e` is a bare name, so evaluating it writes ONE register.

        The gate `_emit_test_operands` needs, and it is narrow on purpose: X0 is
        this backend's universal intermediate, so an operand evaluated second is
        the one that survives and the first one has to be somewhere else already.
        A bare name's evaluation is `_load_var` — one move, one load, or an
        `ADRP`+`ADD`+load, all of which write their destination and at most the
        X17 scratch — and arithmetic over two names is not, because the ALU
        emitters use X1 for their own right operand.
        """
        return (isinstance(e, F.IdentExpr)
                and e.name not in self._frame_holders)

    def _emit_test_operands(self, l, r) -> None:
        """`l` in X0 and `r` in X1 for a two-register flag-setting TEST.

        `_emit_cmp_operands` without the stack round-trip when both sides are
        bare names, which is the whole saving: `TST`/`CMN` read two REGISTERS, so
        the pair has to be separated the way a compare separates it, and a
        compare pays a `STP`/`LDP` pair to do it.

        **The right operand goes first, and that is the whole of the subtlety.**
        The first version evaluated `l` and then `r`, on the reasoning that
        `_is_pure_expr` makes both harmless — and X0 is the universal
        intermediate, so `_emit_expr_to(r, "X1")` overwrote `l` with `r` and the
        test became `TST Xr, Xr`. It built, ran, and answered a question about
        one word: `if x & y:` was true exactly when `y` was non-zero. Three
        instructions were saved and the program was wrong, which is the shape of
        every optimising bug this file records. `_is_word_load` is what makes the
        order safe: a bare name's evaluation writes its destination and at most
        X17, so evaluating `l` after `r` cannot disturb X1.

        Anything else — a call, arithmetic, a subscript, a frame address — goes
        through `_emit_cmp_operands`, which is two instructions more and correct.
        """
        if self._is_word_load(l) and self._is_word_load(r):
            self._emit_expr_to(r, "X1")
            self._emit_expr_to(l, "X0")
            return
        self._emit_cmp_operands(l, r)

    def _emit_branch_unless_and_test(self, cond, false_label: str) -> bool:
        """`if x & y:` as `TST Xn, Xm` + B.cond. True if it emitted.

        `_emit_branch_unless`'s second arm, after the single-bit test and before
        the comparison arm, because it is the same argument that orders the bit
        test before the compare and it is the same two-instead-of-five: the
        words the general path spends are `and`, `cmp #0`, `cbz`, and the
        answer each of those three computes — "is `x & y` zero?" — is one
        instruction's Z flag. `TST` is `ANDS XZR, Xn, Xm` with the result
        discarded, so it IS the test rather than a cheaper way of computing
        something the branch re-reads.

        16,345 `TST` in the 200-binary instruction mix
        `tools/arm64_insn_audit.py` disassembles — the largest gap in that
        survey this target has a use for — and it was unreached because
        `encode_tst_xn_xm` had no caller: the encoder was byte-exact, the model
        arm (`lib/ProofLib.lean`'s `arm64_step` and `arm64_logic_flags`) and the
        proof tables (`_STEP_CONDS` 67, `work_step_tst`, `_regs_written`,
        `_step_rhs`) were all in place, and nothing emitted the word. All four
        things an instruction needs, and the lowering was the missing one.

        The fallthrough is `b.eq` and the negated form is `b.ne`, so
        `if not (x & y):` and `if x & y:` branch opposite ways out of ONE
        compare — the polarity argument `_emit_branch_unless_bit_test` makes,
        and a program that got it backwards would build and answer the other way
        round.
        """
        found = self._flag_test_pair(cond)
        if found is None:
            return False
        left, right, negated = found
        self._emit_test_operands(left, right)
        self._signed = cmp_signed(common_type(self._ttype(left),
                                              self._ttype(right)))
        self._record_cond_branch()
        self.asm.emit(encode_tst_xn_xm(0, 1))
        self.asm.emit(encode_b_cond("ne" if negated else "eq", 0))
        self.asm.emit_label_rel(false_label, here_offset=-4)
        return True

    def _sum_against_zero(self, cond):
        """`(left, right)` for `(x + y) == 0` / `!= 0`, else None.

        The `CMN` shape: `CMN Xn, Xm` is `ADDS XZR, Xn, Xm`, so the Z flag it
        leaves is the answer to "is the SUM zero?" and the general path's
        `add`, `mov #0`, `add`, `cmp`, `b.cond` computes the same thing in five
        instructions. `x - y == 0` is deliberately NOT here: it is `CMP Xn, Xm`,
        which is the comparison this path already emits, so there is nothing to
        save.

        **Only zero, and the reason is that only zero is a flag.** The flags of
        `a + b` answer "is the sum zero"; they do not carry the sum, so
        `a + b == 5` still has to compute the sum and compare it, and lowering
        that to a `CMN` and a condition would be a program that builds and
        answers something else.

        Declined, rather than guessed at, for a STRING or a container operand —
        `+` on those is concatenation, and the refusal that says so is raised
        where the value path raises it. A `double` never reaches here: the
        caller asks `_cmp_spec` first and only offers this when it answered with
        no floating reading, so a floating sum keeps its `FADD`/`FCMP`.
        """
        if not (isinstance(cond, F.BinaryOp) and cond.op in ("==", "!=")):
            return None
        for operand, other in ((cond.left, cond.right),
                               (cond.right, cond.left)):
            if not (isinstance(operand, F.BinaryOp) and operand.op == "+"):
                continue
            if self._static_int(other) != 0:
                continue
            for side in (operand.left, operand.right):
                if self._expr_str_kind(side) == "str" or self._is_container_expr(side):
                    return None
                if not self._is_pure_expr(side):
                    return None
                if (isinstance(side, F.IdentExpr)
                        and side.name in self._frame_holders):
                    return None
            return operand.left, operand.right
        return None

    def _emit_branch_unless_sum_zero(self, cond, unsigned_cond: str,
                                     signed_cond: str,
                                     false_label: str) -> bool:
        """`(x + y) == 0` as `CMN Xn, Xm` + B.cond. True if it emitted.

        `_emit_branch_unless`'s third arm, on the comparison side and after the
        refusal and `_cmp_spec` work the comparison needs, because this is a
        comparison whose flags come from an instruction that computes nothing.

        10,603 `CMN` in the same 200-binary mix, and the same state as `TST`
        above: encoder byte-exact, `arm64_adds_flags` and `work_step_cmn` and
        `_STEP_CONDS` 66 all in place, no caller. Both rows were described as
        "modelled, unwired", and the wiring is the whole of what was missing.

        The condition is the INVERTED one, because this branches on the false
        case and `invert_cond` is what `_emit_branch_unless_cmp` applies for the
        same reason: `(x + y) == 0` leaves through `b.ne`.
        """
        found = self._sum_against_zero(cond)
        if found is None:
            return False
        left, right = found
        self._emit_test_operands(left, right)
        self._signed = cmp_signed(common_type(self._ttype(left),
                                              self._ttype(right)))
        self._record_cond_branch()
        self.asm.emit(encode_cmn_xn_xm(0, 1))
        chosen = signed_cond if self._signed else unsigned_cond
        self.asm.emit(encode_b_cond(invert_cond(chosen), 0))
        self.asm.emit_label_rel(false_label, here_offset=-4)
        return True

    def _emit_branch_unless_and_cmp(self, cond, false_label: str) -> bool:
        """Lower `A and B` where A and B are integer comparisons to cmp + ccmp + b.cond.

        Shape: `A and B` with both operands BinaryOp in _cmp_conds() (no is/is not),
        both integer (no float reading, string_binary_refusal None, no frame-order
        refusal), and B's operands flag-neutral (load or literal 0..31). Or is
        declined. B's operand evaluation must not write flags between cmp A and
        ccmp. Uses encode_ccmp_xn_xm or encode_ccmp_xn_imm5.
        """
        if not CCMP_LOWERING:
            return False
        # Only handle `and`
        if not (isinstance(cond, F.BinaryOp) and cond.op == "and"):
            return False
        A = cond.left
        B = cond.right
        if not (isinstance(A, F.BinaryOp) and A.op in self._cmp_conds()):
            return False
        if not (isinstance(B, F.BinaryOp) and B.op in self._cmp_conds()):
            return False
        if A.op in ("is", "is not") or B.op in ("is", "is not"):
            return False
        # Check string/binary refusals for both
        for c in (A, B):
            reason = M.string_binary_refusal(
                c.op, self._expr_str_kind(c.left),
                self._expr_str_kind(c.right), left=c.left, right=c.right,
                fn=self._cur_fn, untyped_callee=self._untyped_callee)
            if reason is not None:
                raise CodegenError(reason)
            # The `.conversion`-against-`None` refusal, beside the string
            # one: this shortcut decides both comparisons from CMP flags
            # without ever reaching `_emit_binop` or `_emit_branch_unless`'s
            # own guard, so `conv == "None" and x < 3` in a condition must
            # be refused here or it branches on a word compare.
            self._refuse_template_conversion_none_compare(
                c.op, c.left, c.right)
            self._refuse_frame_order_operand(c.op, c.left)
            self._refuse_frame_order_operand(c.op, c.right)
        # Integer only - check cmp specs
        left_a, right_a, u_a, s_a, reading_a = self._cmp_spec(A.op, A.left, A.right)
        left_b, right_b, u_b, s_b, reading_b = self._cmp_spec(B.op, B.left, B.right)
        if reading_a is not None or reading_b is not None:
            return False
        # B operands must be flag-neutral loads or literals 0..31
        if not self._is_flag_preserving_load(B.left) or not self._is_flag_preserving_load(B.right):
            return False
        # Each comparison keeps its OWN signedness
        signed_a = cmp_signed(common_type(self._ttype(A.left), self._ttype(A.right)))
        signed_b = cmp_signed(common_type(self._ttype(B.left), self._ttype(B.right)))
        condA_chosen = s_a if signed_a else u_a
        condB_chosen = s_b if signed_b else u_b
        # Emit cmp for A using same operand loading as single-comparison path
        self._emit_cmp_operands(A.left, A.right)
        self.asm.emit(encode_cmp_xn_xm(0, 1))
        # Load B operands into X2, X3 (or use immediate)
        # Evaluate B.left into X2 (must be flag-neutral)
        self._emit_expr_to(B.left, "X2")
        # Check if B.right is a literal 0..31
        b_right_imm = self._static_int(B.right)
        from formal.arm64 import _ccmp_false_nzcv
        nzcv_false = _ccmp_false_nzcv(condB_chosen)
        if b_right_imm is not None and 0 <= b_right_imm <= 31:
            self.asm.emit(encode_ccmp_xn_imm5(2, b_right_imm, nzcv_false, condA_chosen))
        else:
            self._emit_expr_to(B.right, "X3")
            self.asm.emit(encode_ccmp_xn_xm(2, 3, nzcv_false, condA_chosen))
        self._record_cond_branch()
        self.asm.emit(encode_b_cond(invert_cond(condB_chosen), 0))
        self.asm.emit_label_rel(false_label, here_offset=-4)
        return True

    def _emit_branch_unless(self, cond, false_label: str) -> bool:
        """Branch to `false_label` unless `cond` holds. True if it emitted.

        A comparison becomes CMP + B.cond: one branch, and no boolean round
        trip through a register. Anything else — a call, a truthiness test, a
        short-circuit chain — is left to the caller, because those genuinely do
        need a value.

        Branching on the FALSE case keeps the shape of the old lowering: one
        conditional branch to the same target, recorded the same way, so the
        block structure the rest of the backend (and the proof generator's
        `_cond_branches` filter) already expects is unchanged.
        """
        if self._emit_branch_unless_bit_test(cond, false_label):
            return True
        if self._emit_branch_unless_and_test(cond, false_label):
            return True
        if self._emit_branch_unless_and_cmp(cond, false_label):
            return True
        if not (isinstance(cond, F.BinaryOp) and cond.op in self._cmp_conds()):
            return False
        # A comparison in a CONDITION does not go through `_emit_binop` — the
        # whole point of this function is to branch on the flags instead of
        # materialising a boolean — so the refusal has to be asked here too,
        # or `if s < t:` reaches the flag-setting compare while `r = s < t`
        # is refused. That is the worst version of the defect: the SAME
        # comparison is a diagnostic in one context and a branch decided by
        # the interning order of two literals in the other. Measured on the
        # pre-change tree: `s < t` was TRUE and `s > t` FALSE on both backends
        # for `s = "abc"`, `t = "bc"`, with no property of the program
        # deciding either.
        reason = M.string_binary_refusal(
            cond.op, self._expr_str_kind(cond.left),
            self._expr_str_kind(cond.right), left=cond.left, right=cond.right,
            fn=self._cur_fn, untyped_callee=self._untyped_callee)
        if reason is not None:
            raise CodegenError(reason)
        # The `.conversion`-against-`None` refusal, asked here for the
        # same reason: a comparison in a condition never reaches
        # `_emit_binop`, so a check asked only there leaves
        # `if conv is None:` (and the ternary's branch form) deciding
        # from a pointer compare while `r = conv is None` refuses.
        # Ahead of the strcmp arm below, which is where `== "None"`
        # would otherwise be decided by content.
        self._refuse_template_conversion_none_compare(
            cond.op, cond.left, cond.right)
        # A string `==`/`!=` is a `strcmp`, and the strcmp form leaves the flags
        # set, so the branch is the same B.cond on a different compare. Handled
        # here rather than in `_emit_branch_unless_cmp` because that function is
        # reached from the for-range test too, which builds its own operands and
        # has no operator to decide with.
        # …and the FRAME ADDRESS row, asked here for the same reason: a
        # comparison in a condition never reaches `_emit_binop`, so a check
        # asked only there would leave `if x < y:` branching on two addresses
        # while `r = x < y` is a build error. Two spellings of one question
        # disagreeing is how a wrong BRANCH gets in.
        self._refuse_frame_order_operand(cond.op, cond.left)
        self._refuse_frame_order_operand(cond.op, cond.right)
        if cond.op in ("==", "!=") \
                and self._emit_strcmp_flags(cond.left, cond.right):
            self._record_cond_branch()
            self.asm.emit(encode_b_cond(
                invert_cond("ne" if cond.op == "!=" else "eq"), 0))
            self.asm.emit_label_rel(false_label, here_offset=-4)
            return True
        left, right, u, s, reading = self._cmp_spec(
            cond.op, cond.left, cond.right)
        # `reading is None` is the gate and it is `_cmp_spec`'s own answer: a
        # floating comparison has a reading, and a `double` sum's flags are not
        # `CMN`'s. Asked after the spec so the refusal above, the strcmp and the
        # frame-order rows are all exactly where they were for every comparison
        # this does not claim.
        if reading is None and self._emit_branch_unless_sum_zero(
                cond, u, s, false_label):
            return True
        self._emit_branch_unless_cmp(left, right, u, s, false_label,
                                     float_reading=reading)
        return True

    def _emit_branch_if_cmp(self, l, r, unsigned_cond: str,
                            signed_cond: str, label: str,
                            float_reading=None) -> None:
        """CMP (or FCMP) + B.cond to `label` when the comparison HOLDS, no CSET.

        The positive form, because a construct needs both polarities from one
        comparison and two independent copies of this is how they come to
        disagree: `_emit_loop`'s for-range test branches one way at the loop head
        and the other way at the bottom, and they must be the same comparison.

        A DOUBLE branches on the same flags its value path CSETs from, so the
        two paths cannot answer differently about a NaN: the branch path inverts
        the floating condition (`invert_cond("mi")` is `pl`) and the value path
        does not, and both of those are false for an unordered compare.
        """
        self._emit_cmp_flags(l, r, unsigned_cond, signed_cond,
                             float_reading=float_reading)
        chosen = signed_cond if self._signed else unsigned_cond
        self._record_cond_branch()
        self.asm.emit(encode_b_cond(chosen, 0))
        self.asm.emit_label_rel(label, here_offset=-4)
        return True

    def _emit_branch_unless_cmp(self, l, r, unsigned_cond: str,
                                signed_cond: str, false_label: str,
                                float_reading=None) -> None:
        """CMP + B.cond on two already-separated operands, no CSET.

        The operand-level half of `_emit_branch_unless`, for the callers that
        have a comparison's operands without the enclosing BinaryOp: the
        `for i in range(...)` test, which is built from the loop target and the
        range's end bound rather than parsed from source. `_emit_branch_if_cmp`
        with both condition codes inverted, so there is one comparison and one
        branch emission rather than two of each.
        """
        return self._emit_branch_if_cmp(l, r, invert_cond(unsigned_cond),
                                       invert_cond(signed_cond), false_label,
                                       float_reading=float_reading)

    def _cmp_conds(self) -> dict:
        """Operator -> (unsigned condition, signed condition).

        Hoisted out of _emit_binop so the branch path and the value path
        cannot disagree about what `<` means. They did once, which is how a
        comparison came to branch one way and evaluate the other."""
        return {
            "<=": ("ls", "le"), ">": ("hi", "gt"), "==": ("eq", "eq"),
            ">=": ("cs", "ge"), "<": ("cc", "lt"), "!=": ("ne", "ne"),
            "is": ("eq", "eq"), "is not": ("ne", "ne"),
        }

    def _record_cond_branch(self) -> None:
        """Note that the next emitted instruction is an `if`'s own CBZ.

        Call immediately before emitting that CBZ.  The assembler's cursor
        `_org + len(text)` is the address the next 4 bytes land at, which is
        the branch's own PC, and `_org` is the absolute load address, so the
        recorded value is directly comparable with the proof generator's
        `pc -> word` map.
        """
        self._cond_branch_pcs.append(
            self.asm._org + len(self.asm.sections["text"]))

    def _emit_and_or(self, left, right, is_or: bool) -> None:
        """Python short-circuit `and`/`or` as a value in X0.

        `or`: evaluate left; if nonzero keep it, else evaluate right.
        `and`: evaluate left; if zero keep it, else evaluate right.
        This is what `x or []` / `params or []` need — bitwise OR of a
        list pointer and an empty-list blob pointer is garbage."""
        # Gated on the left needing NO CONVERSION as well as on the operands
        # being pure. The two forms below are branchless precisely because the
        # left is a LOAD whose word is already the answer, and a `strlen` is a
        # CALL: it clobbers X0, it clobbers the flags the CSEL reads, and the
        # `mov X1, X0` hoist below exists only because a load cannot. A string
        # or a list left falls through to the branching form at the end, which
        # is not the slower answer — it is the only one of the two that can
        # compute a length.
        if (M.truthy_lowering(self._expr_str_kind(left), left)
                == M.TRUTHY_NONZERO
                and self._is_pure_expr(left) and self._is_pure_expr(right)):
            # Branchless, and it also removes the block the proof generator
            # used to mistake for an `if`'s entry condition: a short-circuit
            # CBZ ends a basic block exactly like a real one does, which is
            # why `_cond_branches` exists as a filter at all.
            self._emit_expr(left)
            if (self._is_flag_preserving_load(left)
                    and self._is_flag_preserving_load(right)):
                # The left operand has to be moved out of X0 BEFORE the right
                # one is evaluated into it, or the left is simply lost — the
                # same overwrite that inverted the ternary. MOV does not write
                # the flags, so hoisting it above the compare is free.
                self.asm.emit(encode_mov_zr_xn(1, 0))    # X1 = left
                self.asm.emit(encode_cmp_xn_imm(0, 0))
                self._emit_expr(right)                  # X0 = right; a load
                # X1 is the LEFT and X0 the RIGHT, and the two operators read
                # that pair in opposite directions: `or` takes the left when it
                # is truthy, `and` takes the right. Collapsing them into one
                # CSEL compiles and inverts `and`.
                if is_or:
                    self.asm.emit(encode_csel_xd_xm_cond(0, 1, 0, "ne"))
                else:
                    self.asm.emit(encode_csel_xd_xm_cond(0, 0, 1, "ne"))
                return
            self.asm.emit(encode_stp_sp_pre(0, 31))
            self._emit_expr(right)
            self.asm.emit(encode_mov_zr_xn(1, 0))       # X1 = right
            self.asm.emit(encode_ldp_sp_post(0, 31))   # X0 = left
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            # Same condition for both — "is the left truthy" — and only the
            # OPERANDS differ, because that is the whole difference between
            # them: `or` keeps the left when it is truthy, `and` keeps the
            # right. Swapping the condition instead of the operands compiles
            # and inverts the operator, which is exactly what it did first
            # time: `5 and 9` returned 5.
            if is_or:
                self.asm.emit(encode_csel_xd_xm_cond(0, 0, 1, "ne"))
            else:
                self.asm.emit(encode_csel_xd_xm_cond(0, 1, 0, "ne"))
            return
        self._if_counter += 1
        aid = self._if_counter
        fn = self.func_name
        end_label = f"{fn}_ao{aid}_end"
        skip_label = f"{fn}_ao{aid}_skip"
        self._emit_truthy_word(left)
        self.asm.emit(encode_cmp_xn_imm(0, 0))
        # or: nonzero → done (skip right); and: zero → done.
        branch = encode_cbnz_xn(0, 0) if is_or else encode_cbz_xn(0, 0)
        self.asm.emit(branch)
        self.asm.emit_label_rel(skip_label, here_offset=-4)
        self._emit_expr(right)
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(end_label, here_offset=-4)
        self.asm.label(skip_label)
        self.asm.label(end_label)

    def _emit_membership(self, left, right, invert: bool) -> None:
        """`needle in haystack` / `needle not in haystack`, list blob or string.

        Two haystacks, and which one this is has to be decided BEFORE anything
        is emitted, because the two share no code at all: a list haystack is a
        frame-allocated blob whose first 8 bytes are its count, and a string
        haystack is a `char *` into the image's read-only text. Reading a blob
        count out of a string is how `"ell" in s` used to die with SIGBUS — the
        first eight CHARACTERS were taken for a count and the scan walked off
        the end of the mapping — so the question is asked first and the string
        case is dispatched before the blob case is even considered.

        The decision itself is `model.string_membership_lowering`, shared with
        the x86-64 backend, so the two architectures cannot come apart on which
        of the two a given haystack is. Neither can they come apart on the
        RESULT: 0/1 in X0, `not in` inverted, and a bool is an int on this
        path because there is no BOOL kind distinct from INT (which is why
        `__mlir_bool__` is refused) — the same 0/1 the blob scan has always
        produced, so a caller cannot tell the two apart except by being right.

        List RHS must lower to a formal list blob `[count:i64][elem…]` —
        IdentExpr, CallExpr, ListExpr, TupleExpr, or MemberExpr (SRA field slot
        holding a blob pointer; same shapes `_emit_for_list` plus field loads).
        Linear scan of int64 elements; result 0/1 in X0. `not in` inverts.
        A dict RHS is a *pair* blob `[count][k0][v0]…`, so it is scanned over
        its KEYS at stride 16 — a stride-8 scan of a pair blob walks keys and
        values alternately and stops at the pair count, i.e. it can only ever
        see the first half of the dict. BinaryOp RHS (`or`/`and`/`+`/`|`) is
        allowed — evaluated under container ctx so `+`/`|` lower as list/set
        ops."""
        if (isinstance(right, F.StringLiteral)
                or M.string_membership_lowering(
                    self._expr_str_kind(left),
                    self._expr_str_kind(right)) is not None):
            self._emit_str_membership(left, right, invert=invert)
            return
        # A string haystack is answered above and a blob one is refused here.
        # A FRAME is neither, and the blob scan below would read its first
        # field as the count — see `model.frame_container_operand_refusal` for
        # the measurement, which is a wrong answer rather than a crash.
        self._refuse_frame_container_operand("a membership test", right)
        self._refuse_scalar_container_operand("a membership test", right)
        self._refuse_non_container_operand("a membership test", right)
        self._refuse_frame_slot_element("a membership test", right)
        # A container NEEDLE is the one shape this scan gets wrong, and both
        # architectures got it differently — `model.container_membership_
        # refusal` holds the three-row measurement.  Asked before the RHS
        # dispatch below because a string haystack is already answered above
        # and `"ab" in s` has a blob-shaped needle only if `ab` is a name, in
        # which case its kind is `str` and this does not fire.
        reason = M.container_membership_refusal(
            M.spelled(left), M.spelled(right), self._expr_str_kind(left))
        if reason is not None:
            raise CodegenError(reason)
        if type(right) not in (F.IdentExpr, F.CallExpr, F.ListExpr,
                               F.TupleExpr, F.MemberExpr, F.SubscriptExpr,
                               F.SliceExpr, F.Comprehension, F.SetExpr,
                               F.BinaryOp):
            raise CodegenError(
                "`in`/`not in` RHS must be a list/tuple name or literal on "
                f"the formal arm64 path (got {type(right).__name__})")

        is_dict = self._is_dict_subscript(right)
        key_pushed = self._static_key_needle(left) is None
        self._if_counter += 1
        mid = self._if_counter
        fn = self.func_name
        loop_label = f"{fn}_in{mid}_loop"
        notfound_label = f"{fn}_in{mid}_nf"
        found_label = f"{fn}_in{mid}_hit"
        end_label = f"{fn}_in{mid}_end"

        # needle (left) on the stack so element loads can clobber X0/X1.
        # Slot stays pushed for the whole scan; each exit pops it, then
        # overwrites X0 with the boolean result. A static container needle is
        # compared element-wise and never needs a slot, so nothing is pushed.
        if key_pushed:
            self._emit_expr(left)
            self.asm.emit(encode_stp_sp_pre(0, 2))
        # haystack blob → X9; count → X2; index → X3 (scratch, no calls).
        self._container_ctx += 1
        try:
            self._emit_expr_to(right, "X1")
        finally:
            self._container_ctx -= 1
        self.asm.emit(encode_mov_zr_xn(9, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(2, 9, 0))
        self.asm.emit(encode_movz_wd_imm(3, 0))

        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_xn_xm(3, 2))
        self.asm.emit(encode_cset_xd_cond(4, "ge"))  # 1 when i >= count
        self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(notfound_label, here_offset=-4)

        self.asm.emit(encode_add_xd_xn_imm(5, 9, M.BLOB_HEADER_BYTES))
        # A dict is a pair blob, so membership walks KEYS at the pair stride
        # (formal/model.walk_stride) — at the element stride it would
        # walk keys and values alternately and stop at the pair count.  A BYTE
        # blob walks at ITS stride, for the same reason the `for` walk above
        # does: `65 in b` asks whether a BYTE equals the needle, and reading a
        # word at a byte offset would compare seven bytes of the next element.
        stride = M.walk_stride(is_dict,
                               M.blob_elem_stride(self._expr_str_kind(right)))
        if stride == M.PAIR_STRIDE:
            self.asm.emit(encode_add_xd_xn_xm_lsl4(5, 5, 3))
        elif stride == M.ELEM_STRIDE:
            self.asm.emit(encode_add_xd_xn_xm_lsl3(5, 5, 3))
        else:
            self.asm.emit(encode_add_xd_xn_xm(5, 5, 3))
        if stride == M.BYTE_ELEM_STRIDE:
            self.asm.emit(encode_ldrb_wd_wn(5, 5, 0))   # the byte
        else:
            self.asm.emit(encode_ldr_xt_xn_imm(5, 5, 0))  # elem / key
        if key_pushed:
            self.asm.emit(encode_ldr_xt_xn_imm(6, 31, 0))  # needle from [SP]
            self.asm.emit(encode_cmp_xn_xm(5, 6))
            self.asm.emit(encode_cset_xd_cond(7, "eq"))
        else:
            self._emit_key_eq(left, 5, 7)
        self.asm.emit(encode_cbnz_xn(0, 7))
        self.asm.emit_label_rel(found_label, here_offset=-4)

        self.asm.emit(encode_add_xd_xn_imm(3, 3, 1))
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(loop_label, here_offset=-4)

        def _pop_needle():
            if key_pushed:
                self.asm.emit(encode_ldp_sp_post(0, 1))

        self.asm.label(notfound_label)
        _pop_needle()
        self.asm.emit(encode_movz_wd_imm(0, 1 if invert else 0))
        self._emit_b_to(end_label)

        self.asm.label(found_label)
        _pop_needle()
        self.asm.emit(encode_movz_wd_imm(0, 0 if invert else 1))

        self.asm.label(end_label)

    def _callee_decl(self, name: str):
        """The FunctionDef a callee `name` was declared by, or None.

        This module's own functions first — a local definition always wins —
        and then the linked libraries', read from their own source. None means
        the callee is not a function this image can see a declaration for, and
        the caller falls back to passing the arguments as written.

        The DECISION is `model.callee_declaration`, which the x86-64 backend
        reads too, so the two cannot disagree about which declaration a call is
        bound against. What is left here is the binding of this emitter's own
        state to it, and nothing else."""
        return M.callee_declaration(self._functions, self._dylib_by_name,
                                    self._dylib_by_module,
                                    self._dylib_forwarded,
                                    self._import_aliases, self._extern_decls,
                                    name)

    def _bind_call_args(self, name: str, e: F.CallExpr) -> tuple:
        """`(slots, dropped)` for `e`, for a known callee.

        `slots` is `e`'s arguments in positional form; `dropped` is the ones
        with no register home — a variadic callee's positional tail, and any
        keyword a `**kwargs` swallowed — which the caller MUST still evaluate
        for their side effects (`M.bind_call_arguments`'s own docstring states
        why).

        A THIN CALL into `M.bind_call_arguments`, which is the one
        implementation of the rule and the reason the two backends cannot
        disagree about it.  This function used to be a second copy of the rule
        with a hole: `if not e.kwargs: return list(e.args)` short-circuited
        before the arity check, so a call with no keywords was never examined
        at all — which is how `f(1, 2, r)` reached a `def f(x, *rest)` and
        bound all three as fixed parameters.

        `fdef` is the callee's declaration, and it is looked up in BOTH
        registries — this module's own functions first, then the declarations
        read from the source each linked library was compiled from
        (`self._extern_decls`, keyed by the export symbol the call binds).
        That second lookup is what makes a call into another image obey the
        SAME contract as a call inside one: its arguments are bound to the
        callee's real parameter list, so a defaulted parameter is materialized
        and an argument count below the arity with nothing to fill it is a
        refusal naming the callee. It used to pass `list(e.args)` and nothing
        more, which made an omitted register hold a stale value — measured,
        `need_two(1)` across a dylib returning 1867609072 where the callee's own
        default says 511, while the identical call in the same file returned
        511."""
        fdef = self._callee_decl(name)
        if fdef is None:
            if e.kwargs:
                names = [k for k, _v in e.kwargs]
                raise CodegenError(
                    f"keyword arguments are not supported ({names})")
            return list(e.args or []), []
        slots, dropped, err = M.bind_call_arguments(
            name, fdef, e.args, e.kwargs, self._spread_mappings)
        if err is not None:
            raise CodegenError(err)
        return slots, dropped

    def _emit_type_constructor(self, e: F.CallExpr, name: str,
                               tkind: tuple) -> None:
        """`Int(x)` / `String(s)` / `String()` — a conversion, not a call.

        On the formal paths a value is a 64-bit word and a string is already a
        `char *`, so an integer construction is a width/sign normalization of
        the operand and a string construction is the identity. Both take
        exactly one operand, as in the language; anything else is a shape error
        rather than a guess.

        The ONE exception is a zero-operand STRING, and it is an exception
        because a string's zero value is representable exactly where nothing
        else's is: string literals on this path are interned and
        NUL-terminated, so the address of `""` IS the empty string, and
        `String("")` already builds and already has `len` 0.  So `String()` is
        the same word by a different spelling, and refusing it refused a
        representable program for a reason that was about the WORD COUNT rather
        than about the value — `std/format/repr.mojo`'s `var string = String()`
        is the site, and it is a `String` return value being built empty.

        A zero-operand conversion of any OTHER type is refused, because 0 is
        not the empty `Pointer` and not the empty `Int` and not the empty
        `StringLiteral` in any sense this value model can state."""
        kind, info = tkind
        if kind == "unsupported":
            operands = list(e.args) + [v for _n, v in (e.kwargs or [])]
            if M.empty_blob_constructor(name):
                # The EMPTY container, which is a different question from the
                # one this arm was written for and the one `List[Int]()` was
                # refused for.  A container's value is a pointer to a blob laid
                # out `[count:i64][element 0]…`, so the empty one is eight
                # bytes with a zero count in them — the same eight bytes and the
                # same layout `_emit_list` builds for `[]`, and the same one
                # `LEN_FROM_BLOB_FIELD` reads a length from.  So it is emitted
                # as the zero-element literal rather than refused: `len()` of it
                # is 0, which is what the source says.
                #
                # With ARGUMENTS it is a different question, and
                # `model.blob_constructor_lowering` is what decides it — one
                # predicate for both architectures and for the value model's
                # `ctor_establishes_slot`, so a kind can never be claimed for a
                # slot whose constructor store the emitter would refuse.  A blob
                # that has to HOLD n elements needs a frame reservation sized by
                # a value this compiler does not have, so it keeps its own
                # diagnostic; a `capacity=` operand is a reservation rather than
                # content and lowers as the empty container, with its limits in
                # that function's docstring; and a `bytearray(n)` over a
                # COMPILE-TIME `n` lowers as a sized blob, because a byte blob's
                # element is one byte and the count word is the `n` itself.
                lowering = M.blob_constructor_lowering(name, e.args, e.kwargs)
                if lowering is None:
                    raise CodegenError(
                        M.blob_constructor_with_operands_refusal(
                            name, len(operands)))
                self._emit_empty_blob(
                    count=lowering.elem_count,
                    stride=M.blob_ctor_elem_stride(name),
                    what=f"a {name} of {lowering.elem_count} element(s)",
                    node=e)
                return
            raise CodegenError(
                M.unrepresentable_type_ctor_refusal(name))
        # A keyword argument names the same single value a positional one
        # does, so it is accepted as the operand rather than rejected:
        # `String(unsafe_from_utf8_ptr=p.value())` is how std/os/env.mojo
        # builds a string from a raw pointer, and refusing every keyword form
        # blocked 78 stdlib files on a shape the language allows. What is
        # still refused is a genuine mismatch of ARITY — a conversion has one
        # operand, and two of them (positioned or named) is not a conversion.
        operands = list(e.args) + [v for _n, v in e.kwargs]
        # `int(s)` and `int(s, base)` are a PARSE, not a conversion, and the
        # decision is `model.int_parse_lowering`'s so that x86-64 cannot answer
        # this differently. It has to be asked here, before the zero-operand and
        # arity arms below, because those two are about a CONVERSION's arity and
        # a parse has a different one.
        if name in M.INT_TYPE_CTORS:
            verdict = M.int_parse_lowering(
                name, operands, self._conversion_operand_is_text)
            if verdict[0] == "parse":
                self._emit_int_parse(operands[0], verdict[1])
                return
            if verdict[0] == "refuse":
                raise CodegenError(verdict[1])
        # An integer/double conversion is decided by the OPERAND's kind rather
        # than by the callee's name, because the same name means both
        # directions: `Int(x)` truncates a double and widens an integer, and
        # `float(x)` is the identity over a double and a rounding over an
        # integer.  Asked here, before the arity arms below, so a refusal can
        # still name the operand.
        if operands and kind in (M.FLOAT_FROM_INT, M.FLOAT_TO_INT, "int"):
            direction, why = M.float_conversion_lowering(
                name, self._expr_str_kind(operands[0]),
                f"{name}({M.spelled(operands[0])})",
                value=M.float_literal_value(operands[0]))
            if why is not None:
                raise CodegenError(why)
            if direction is not None:
                kind, info = direction, None
        if not operands:
            if name in M.STRING_TYPE_CTORS:
                # `String()` is `String("")`, and the reason it can be is the
                # one property of this path's strings that no other type has:
                # a literal is NUL-terminated, so its own address is its
                # length.  `strlen` of it is 0 and `printf("%s")` of it prints
                # nothing, which is what an empty `String` must do.
                self._emit_expr(F.StringLiteral(value=""))
                return
            raise CodegenError(
                f"{name}() with no operand is refused on this path: a "
                f"conversion of a value takes the value to convert, and 0 is "
                f"not the empty {name} in any sense this one-word value model "
                f"can state — a zero pointer is a null dereference and a zero "
                f"integer is a value the source never wrote. "
                + (f"Pass the value to convert"
                   if name in M.IDENTITY_TYPE_CTORS else
                   f"Build the value first and pass it"))
        if len(operands) != 1:
            raise CodegenError(
                f"{name}(...) takes exactly one value to convert on this path "
                f"(got {len(operands)} argument(s))")
        self._emit_expr(operands[0])
        if kind == "identity":
            # …and a STRING type constructor is the identity only on an
            # operand that already IS text.  Asked through the same three-way
            # question `int`'s parse asks, and refused in both the negative
            # directions: `model.string_conversion_refusal` has the measurement
            # (`len(str(n))` with n = 10 was a SIGSEGV on both architectures,
            # `strlen` walking the bytes at address 10) and the reason an
            # identity asserts what the operand IS while `int`'s permissive
            # direction interprets it.  `Pointer(p)` is untouched: it is an
            # identity type constructor and NOT a string one, which is the
            # distinction `STRING_TYPE_CTORS` exists to keep.
            if name in M.STRING_TYPE_CTORS:
                refusal = M.string_conversion_refusal(
                    name, operands[0], self._expr_str_kind(operands[0]),
                    pointer_intent=M.string_conversion_pointer_intent(e.kwargs))
                if refusal:
                    raise CodegenError(refusal)
            return
        if kind == M.FLOAT_FROM_INT:
            # `float(x)` / `Float64(x)` over an integer: SCVTF, which ROUNDS
            # to the nearest representable double (ties to even).  A shift or a
            # multiply would not: `float(2**53 + 1)` is `9007199254740992.0` and
            # the integer below it is `9007199254740992.0` as well, so the
            # rounding is not something any integer arithmetic reproduces.
            self.asm.emit(encode_scvtf_dn_xn(0, 0))
            self.asm.emit(encode_fmov_v_to_gpr(0, 0))
            return
        if kind == M.FLOAT_TO_INT:
            # `Int(x)` over a double: FCVTZS, which truncates TOWARD ZERO, and
            # that is CPython's rule (`int(2.9)` is 2, `int(-2.9)` is -2).  A
            # plain `MOV` of the bits would be the exponent field as an
            # integer. The range the truncation must fit is checked BEFORE the
            # conversion — `_emit_float_to_int_range_trap` stops with
            # `INT_OVERFLOW_TRAP_STATUS` where CPython raises `OverflowError`,
            # and the build already refused the literals for the same reason;
            # `model.float_int_conversion_note` records the one input the
            # check cannot take (a NaN) and what happens to it.
            self.asm.emit(encode_fmov_gpr_to_v(0, 0))
            self._emit_float_to_int_range_trap()
            self.asm.emit(encode_fcvtzs_xn_dn(0, 0))
            info = M.INT_TYPE_CTORS[name]
        width, signed = info
        self._emit_extend(0, 0, IntType(width, signed))

    def _emit_struct_constructor(self, e: F.CallExpr, name: str,
                                 st: F.StructDef) -> None:
        """`S()`, `S(a, b)` or `S(x)` — a construction, not a call.

        Mojo has no user-defined constructor: `S()` brings every field up at
        its default and the fields are then assigned. On this path a value is
        one 64-bit word, so that is exactly what a struct of zero or one field
        IS — the word itself, zero for a fresh one. Both shapes therefore need
        no call at all, and emitting one was the bug: it produced a BL against
        a symbol named after the type, so the library built and then could not
        be loaded ("Symbol not found: _Counter").

        WIDER structs are represented BY REFERENCE, and their constructor is
        still not a call: the receiver word is the ADDRESS of a frame of
        8-byte slots that the prologue already reserved
        (`model.struct_constructor_sites`), every field is brought up at its
        own default, and the address is the result. A pointer is one word, so
        nothing that was one word before becomes two, and the call sites need
        no change at all — they pass the address they already had.

        A struct that fits NEITHER representation is refused by name and width.
        It used to reach the extern path and produce that same unloadable
        image, so the honest limit has to be stated where the decision is made
        rather than discovered by dyld.

        The width is the DERIVED one (formal.model.struct_field_count), not
        `len(st.fields)`. A class that assigns its fields in `__init__` declares
        none, so the declared count called it a zero-field marker, handed back
        a zero word, and left the receiver with no representation for the
        fields a method then went on read — while the sibling refusal in
        formal/build.py, which reads the derived count, called the same class
        wide. One struct, two widths, two backends: the count has to come from
        the shared model or the two answers can disagree."""
        if M.struct_is_framed(st):
            self._emit_frame_constructor(e, name, st)
            return
        if M.struct_field_count(st) > 1:
            raise CodegenError(
                f"constructing {name} needs {M.struct_field_summary(st)}, and a "
                f"formal value is one 64-bit word — a multi-field struct has "
                f"no representation on this path (previously this emitted a "
                f"call to a symbol named {name!r} that nothing defines, so the "
                f"image built and then failed to load). The by-reference "
                f"receiver that gives one is switched off "
                f"({M.WIDE_RECEIVER_ENV}=0)")
        # `S()`, `S(a, b)`, `S(x)` and a keyword form: ONE decision, asked for
        # EVERY shape. The gate this replaced (`if e.args or e.kwargs:`) meant a
        # zero-argument construction never asked, so a one-field struct whose
        # `__init__` takes no required parameter had its body dropped at the
        # site and `C()` was a fresh zero word — measured, both machines, wrong
        # answer, no refusal. See `model.one_word_construction`, which is where
        # the rule lives now.
        value, refusal = M.one_word_construction(
            st, e, self._structs, self._frame_candidates, self._return_types,
            self._spread_mappings)
        if refusal is not None:
            raise CodegenError(refusal)
        if value is None:
            self._emit_fresh_one_word(name, st, e)
            return
        self._emit_expr(value)

    def _emit_frame_constructor(self, e: F.CallExpr, name: str,
                                st: F.StructDef) -> None:
        """`S()`, `S(a, b, …)`, `S(a, b, c)` with an `__init__`, or `S(x)`.

        Four shapes, one decision (`model.struct_construction_plan`) and one
        exit convention: the ADDRESS of the fresh block is in X0.

        * `S()` — every field brought up at its own default in its own slot, and
          every placed nested frame brought up in the block above.  A default
          that cannot be materialized refuses the construction, naming the
          field: a fresh struct whose field reads 0 where the source says
          something else is the wrong answer this whole path exists to avoid,
          and it would be invisible — the program builds, runs, and returns a
          number nobody wrote.
        * `S(a, b, …)` — one store per argument, at `base + 8k` in DECLARATION
          ORDER, which is the whole of it.  The nested frames are still brought
          up first, because a positional argument may not land on a slot one
          of them occupies (`model.struct_construction_plan` refuses that) and
          so every placed nested frame is still the block's own.
        * `S(a, b, c)` on a struct that DECLARES `__init__` — the same block,
          brought up at the class-level defaults first and then given the
          constructor's own stores, in the constructor's own order, because the
          language default-initializes the object before the constructor runs
          and this path inlines the body rather than calling it.  So a field the
          constructor assigns wins and a field it does not keeps its default —
          which is the language's rule, arrived at by a different route.
        * `S(x)` — a COPY: no defaults at all, and an `n`-slot copy of the
          source's slots into the fresh block.  Shallow, and that is the
          language's semantics and not a shortcut: a slot holds one word, and
          a word that is a frame address or a blob address copies as the
          address it is, which is what a value-typed struct's field does in
          every language this path is standing in for.  What makes it SAFE is
          not the shallowness but the confinement — a block belongs to the
          function that built it and `_check_frame_escapes` refuses every way
          out of that activation — together with the fact that no slot can
          hold a blob from a function that has returned (`model.
          construction_dead_blob_refusal` refuses the one construction argument
          that could put one there, and premise (B1) refuses the method half).

        The frame was reserved in the prologue (see `_emit_function`), so this
        is a fixed X29-relative address and the result does not depend on how
        many times the constructor runs: a constructor inside a loop reuses
        its site's block, exactly as a C local is reused."""
        plan, refusal = M.struct_construction_plan(
            st, e, self._structs, self._frame_candidates, self._return_types,
            self._spread_mappings)
        if refusal is not None:
            raise CodegenError(refusal)
        shape = plan[0]
        site = self._frame_sites.get(id(e))
        if site is None:
            raise CodegenError(
                f"constructing {name} at a site this function did not reserve "
                f"a receiver frame for — the frame layout and the body "
                f"disagree, which is a compiler bug, not a program error")
        if shape == M.CONSTRUCTION_COPY:
            self._emit_frame_copy(e, name, st, site, plan[1])
            return
        if shape == M.CONSTRUCTION_POSITIONAL:
            self._emit_frame_positional(e, name, st, site, plan[1])
            return
        ok, bad = M.struct_frame_representable(st, self._structs)
        if not ok:
            raise CodegenError(
                f"constructing {name} cannot bring its field {bad!r} up at "
                f"its default on this path: the default is not a literal, and "
                f"this constructor has no scope to evaluate it in (assign the "
                f"field explicitly after `S()` instead, which is the same "
                f"program with a representation)")
        # A NESTED frame first, and first because the block is laid out with
        # the object's own slots at the bottom: bringing a nested frame up needs
        # its own base, and the outer base is recomputed per store anyway.
        # `site[2]` is the PLACEMENT (`model.struct_constructor_sites`), so a
        # declared type that was not placed cannot reach this loop.
        self._emit_frame_nested(site)
        for slot, (kind, payload) in enumerate(
                M.struct_frame_defaults(st, self._structs)):
            if kind == M.DEFAULT_STRING:
                value = F.StringLiteral(value=payload)
            else:
                value = int(payload or 0)
            self._emit_block_store(site[1], slot, value)
        # …and then the constructor's own stores, for the one shape that has
        # them.  Empty for `S()`, which is why this is the same code as the
        # default constructor's rather than a fourth copy of it.
        for _field, slot, value in (plan[1] if shape ==
                                    M.CONSTRUCTION_INIT else ()):
            self._emit_block_store(site[1], slot, value)
        self._emit_frame_nested_addresses(site)
        # …and once more at the end, because the address is the RESULT and
        # every store above left something else in X0. An address materialized
        # once and then overwritten is a null pointer, and the program
        # segfaults on the first field read rather than computing anything.
        self._emit_frame_base(site[1])
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_frame_nested(self, site) -> None:
        """Bring every PLACED nested frame of this site's struct up.

        Nested frames first, and first because the block is laid out with the
        object's own slots at the bottom: bringing a nested frame up needs its
        own base, and the outer base is recomputed per store anyway.  The site's
        OWN slots are not touched here — the constructor brings those up itself,
        and a nested frame's ADDRESS is stored into its slot after them.

        `site[0]` is the struct, and `model.struct_block_direct_children` is its
        OWN nested frames with their offsets — one level, not the flattened list,
        because the placement is a RECURSION and a recursive walk is what carries
        the parent's offset.  Reading the level from the model rather than from
        `site[2]` is what keeps a frame two levels down from being written at the
        top object's own offset.
        """
        for _fname, _slot, child, child_off in \
                M.struct_block_direct_children(site[0], self._structs,
                                               site[1]):
            self._emit_nested_frame_defaults(child, child_off)

    def _emit_frame_bringup(self, st, offset: int) -> None:
        """Bring ONE frame up: its slots at their class-level defaults, then its
        own constructor's stores.

        **Both halves are one method because a frame bring-up IS a construction,
        and before this was one method the second half did not happen.** Mojo
        `T(...)` calls `T.__init__`; the placement walk here wrote field DEFAULTS
        and stopped, so a struct whose sole field holds a frame whose own struct
        declares `__init__` came up at its class-level values. Measured, both
        architectures, `Box()` over `struct Box: var inner: Opt` printing
        `b=0` where CPython prints `b=41` — building, running, exiting 0, nothing
        on stderr. The order is the language's: default-initialize, then run
        `__init__`, and it is why the stores come after the loop rather than
        being merged into it.

        `nested_frame_constructor_stores` is `struct_construction_plan` asked
        with a synthesized zero-argument call, so "which fields does this
        `__init__` store" has ONE reader and this backend cannot answer it
        differently from x86-64's."""
        for slot, (kind, payload) in enumerate(
                M.struct_frame_defaults(st, self._structs)):
            if kind == M.DEFAULT_STRING:
                self._emit_expr(F.StringLiteral(value=payload))
            else:
                # `_emit_mov_imm`, not a hand-rolled movz: it is the one
                # materializer on this backend and it covers the whole 64-bit
                # word, which `encode_movz_wd_imm` does not -- a class-level
                # default past 0xffff (or below zero) emitted a truncated word.
                # (That encoder used to be called `encode_movz_xd_imm`, which
                # named the 64-bit form while encoding the 32-bit one; the two
                # MOVZ encoders are now named after the width each emits.)
                # Carried over from the `_emit_nested_frame_init` this replaced,
                # where it was the same store one level down.
                self._emit_mov_imm("X0", int(payload or 0))
            self._emit_frame_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * slot))
        self._emit_frame_constructor_stores(st, offset)

    def _emit_nested_frame_defaults(self, st, offset: int) -> None:
        """`st`'s nested subtree, defaults first, deepest first, then its stores.

        The same walk `model.struct_block_direct_children` describes, and it is
        the recursion that used to crash: it unpacked FOUR values out of
        `model.struct_nested_frame_fields`, which returns three, so it worked
        only while no nested frame had a nested frame of its OWN — the list was
        empty and the unpack never ran. Measured, both architectures: a struct
        whose nested struct has a nested struct of its own raised `ValueError:
        not enough values to unpack (expected 4, got 3)` from the CONSTRUCTOR,
        which is the class a sweep files as a compiler bug, and it happened before
        any read of the chain could be reached.

        `base=offset` is load-bearing and is the difference between the offsets
        being absolute and being relative to each level: a nested frame's own
        children sit at `offset + its own frame size`, and asking the model for
        this level's children with no base hands back offsets counted from
        `st`'s own block — which for the third level of `Outer/Inner/Inner2` put
        `Inner2`'s defaults at 16, on top of `Inner`'s own frame, and the read of
        `o.inner.inner2.x` then returned a DIFFERENT garbage number on each
        architecture.

        **The constructor's stores come after this level's defaults and before
        the level above's**, which is the language's order: default-initialize,
        then run `__init__`. Before this, the stores were never emitted at all
        for a frame brought up this way, so `Box()` whose `inner: Opt` has an
        `__init__` wrote 0 where CPython writes 41 — on both architectures, with
        nothing refused and nothing printed. The stores come from
        `model.nested_frame_constructor_stores`, which is `struct_construction_
        plan` asked with a synthesized zero-argument call, so "which fields does
        this `__init__` store" is the ONE reader's answer and not a second walk
        of the body here.
        """
        for _fname, _slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs, offset):
            self._emit_nested_frame_defaults(child, child_off)
        self._emit_frame_bringup(st, offset)

    def _emit_frame_constructor_stores(self, st, offset: int) -> None:
        """This frame's own constructor's stores, at `offset + 8·slot`.

        The register discipline is `_emit_frame_defaults`' and not
        `_emit_block_store`'s, and the difference is the base: a construction
        SITE's block is one fixed X29-relative address (`site[1]`) while a
        nested frame's is `offset`, a distance INTO that block, so the two
        cannot share a helper without the caller passing a site this walk does
        not have. The store itself is the same three instructions.
        """
        stores, refusal = M.nested_frame_constructor_stores(
            st, self._structs, self._frame_candidates, self._return_types)
        if refusal is not None:
            raise CodegenError(refusal)
        for _field, slot, value in stores:
            if isinstance(value, int):
                self._emit_mov_imm("X0", value)
            else:
                self._emit_expr(value)
            self._emit_frame_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * slot))

    def _emit_frame_nested_addresses(self, site) -> None:
        """Store the ADDRESS of each frame `_emit_frame_nested` just brought up.

        Which is the whole of "the slot holds a nested frame": one store per
        typed-nested field, in the same order as `_emit_frame_nested`, so the
        address stored and the frame initialized are the same one by
        construction rather than by two walks agreeing.

        RECURSIVE, and that is the depth-2 half of it: the address of a frame
        two levels down goes into the slot of the frame that HOLDS it, and only
        a walk carrying each level's own offset knows whose slot that is. This
        loop used to read the FLATTENED list, which has no parent left in it, so
        a grandchild's address would have been stored in the top object's frame
        at the grandchild's slot index — a silent wrong layout behind the crash
        above.
        """
        self._emit_nested_frame_addresses(site[0], site[1])

    def _emit_nested_frame_addresses(self, st, offset: int) -> None:
        """This frame's nested frames' addresses, then their own subtrees'.

        `base=offset` for the reason `_emit_nested_frame_defaults` gives: a
        level's rows are counted from ITS OWN block unless it is told where that
        block is, and an address stored at a relative offset writes into the
        wrong frame.
        """
        for _fname, slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs, offset):
            self._emit_nested_frame_addresses(child, child_off)
            self._emit_frame_base(child_off)
            self.asm.emit(encode_mov_zr_xn(0, 9))
            self._emit_frame_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * slot))

    def _emit_block_store(self, base: int, slot: int, value) -> None:
        """One store into a construction's fresh block: `value` to `base + 8·slot`.

        The register discipline every construction shape shares, and unchanged
        by any of them: the value is evaluated into X0 and the base is
        recomputed into X9 immediately before the store, because evaluating a
        value can be anything (a call, a string LEA) and both of those clobber
        X9.  So the base is recomputed per store rather than hoisted.

        `value` is either an AST node to evaluate or an `int` to materialize,
        which is what lets the class-level defaults and an inlined
        constructor's stores share one loop: a literal default has nothing to
        evaluate, and a literal inside a constructor body is the same node.

        **`base`, not a `site`, and the two backends' signatures now match.** A
        site is a tuple whose `[1]` is the offset, and only the site's OWN slots
        want it: a nested frame's stores land at the CHILD's offset, which is a
        number the placement walk carries and no site tuple holds.
        """
        if isinstance(value, int):
            self._emit_mov_imm("X0", value)
        else:
            self._emit_expr(value)
        self._emit_frame_base(base)
        self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * slot))

    def _emit_frame_positional(self, e: F.CallExpr, name: str, st, site,
                               fields) -> None:
        """`S(a, b, …)` — one store per argument, at `base + 8k` in declaration order.

        `_emit_frame_store` is the register discipline and `_emit_frame_nested`
        / `_emit_frame_nested_addresses` are the two placement loops, all three
        shared with the default and `__init__` shapes; what is specific here is
        only that a positional argument covers EVERY field, so no slot is
        brought up at its class-level default first — there would be nothing
        left of the default to keep.

        The nested frames are brought up first and their addresses stored
        afterwards, in the same order `model.struct_constructor_sites` laid them
        out.  A positional argument can never land on one of those slots — the
        plan refuses that by name — so the two halves cannot fight over a slot.
        """
        self._emit_frame_nested(site)
        for arg, (_field, slot) in zip(e.args, fields):
            self._emit_block_store(site[1], slot, arg)
        self._emit_frame_nested_addresses(site)
        # The address is the RESULT, and every store above left something else
        # in X0.  Same last line as the default constructor's, and for the same
        # reason: an address materialized once and then overwritten is a null
        # pointer and the program segfaults on the first field read.
        self._emit_frame_base(site[1])
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_frame_copy(self, e: F.CallExpr, name: str, st, site,
                         nslots: int) -> None:
        """`S(x)` — a fresh block and an `n`-slot copy of the source's slots.

        SHALLOW, and deliberately so.  A slot holds one word; a word that is a
        frame address or a blob address copies as the address it is, which is
        what a copy of a value-typed struct does in every language this path
        stands in for — `Repeat(a)` in the corpus shares `a`'s `node` exactly
        as Python does.  Deep-copying instead would be a DIFFERENT program, and
        a silently different one.

        The safety argument is not the shallowness, it is the confinement: a
        block belongs to the function that built it, `_check_frame_escapes`
        refuses every way out of that activation, and the source frame is
        reachable from a live local of this function — so the source's bytes are
        alive for every read the destination will ever get.  The one way a slot
        could hold an address of DEAD bytes is a blob built by a function that
        has returned, and the three doors into that are all closed elsewhere:
        premise (B1) refuses a method writing a container into a field,
        premise (B2) means `__init__` never runs, and
        `model.construction_dead_blob_refusal` refuses a construction argument
        that is a container returned by a callee.  A copy is the most likely
        place to reintroduce the hazard, which is why it is checked here rather
        than assumed covered.

        X10 holds the source base across the loop and X9 the destination, so
        neither is recomputed per slot: `LDR`/`STR` clobber no register here,
        and the two bases are the only live state the loop has.  X10 is a
        caller-saved temporary on AAPCS64 and is set after the source
        expression has been evaluated, so nothing the argument needed can be
        living in it.
        """
        self._emit_expr(e.args[0])
        self.asm.emit(encode_mov_zr_xn(10, 0))
        self._emit_frame_base(site[1])
        for slot in range(nslots):
            self.asm.emit(encode_ldr_xt_xn_imm(0, 10, 8 * slot))
            self.asm.emit(encode_str_xt_xn_imm(0, 9, 8 * slot))
        self._emit_frame_base(site[1])
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_returned_blob_copy(self, nbytes: int, offset: int) -> None:
        """X0 = the caller's own copy of the blob the call just returned.

        The SOURCE is X0 (the callee's blob base, the value the call produced) and
        the DESTINATION is the block this function reserved for that call site
        (`model.container_returned_blob_sites`' offset), and the call's value
        becomes the destination — so every later use of it, `len`, a subscript,
        a `printf`, is an ordinary blob access on this function's own storage.

        `LDR`/`STR` with an immediate offset and no register-offset form, for the
        reason the rest of this file's element accesses use that form only past
        `_BLOB_IMM_MAX`: a returned blob is bounded by this function's own frame
        (`model.frame_blob_refusal` above, and the callee's own reservation
        before that), so the largest copy is a few thousand bytes and the
        scaled 12-bit immediate reaches it.  The modelled `arm64_step` covers
        this form and the register-offset one differently, and a copy whose
        addressing the proof model does not decode would be an image the proof
        cannot talk about — so the form that needs no extra case is the one
        emitted.

        X16 is the word in flight and X9 the destination base.  Neither is an
        argument register (both are caller-saved temporaries under AAPCS64), the
        copy runs after the last argument was popped and after the outgoing area
        was released, and nothing transient is live across it.
        """
        self._emit_frame_base(offset)
        for byte in range(0, nbytes, 8):
            self.asm.emit(encode_ldr_xt_xn_imm(16, 0, byte))
            self.asm.emit(encode_str_xt_xn_imm(16, 9, byte))
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_frame_return(self, value) -> None:
        """`return <frame>` in a function the convention applies to.

        The whole of the callee's half, and it is three steps because the
        destination is a block the CALLER reserved and named:

          * the source address is whatever the expression yields in X0 — a
            bare holder name IS its block's address, and a call to another
            frame-returning function leaves the address of the block reserved
            for ITS result in this function. Both are the same word, which is
            why there is no separate path for the two;
          * the BLOCK is copied, not just the fields: the object's own slots
            and, for each placed nested frame, that frame's bytes — and then
            each nested slot is RE-POINTED at the copy. That last step is what
            makes the copy more than a memcpy: without it the destination slot
            would hold the address of a frame in the frame being reclaimed,
            and the caller would read a nested field out of dead memory. The
            re-point is the same loop the constructor runs to bring the nested
            frames up (`_emit_frame_constructor`), over the same shared layout;
          * the destination address is the RESULT, in X0 — the same word the
            caller passed in, so the call site's value is the block the caller
            reserved and every use of it downstream is an ordinary frame
            access.

        The copy is SHALLOW for every field that is not a placed nested frame,
        and that is the language's semantics rather than a shortcut: a slot
        holds one word.  What makes it safe is the confinement — every other
        channel out of a block is refused by `formal/build.py` — and premise
        (B1), that a frame slot never holds a container whose blob belongs to
        another activation.
        """
        self._emit_expr(value)
        self._load_var(_SRET_LOCAL, 17)
        nested, block = M.struct_frame_block_layout(self._returns_frame,
                                                    self._structs)
        # The source is X0 and the destination is X17 for the whole loop: a
        # store never writes its base register, so the source address survives
        # every iteration, and X16 is the only other register this needs.
        for off in range(0, block, 8):
            self.asm.emit(encode_ldr_xt_xn_imm(16, 0, off))
            self.asm.emit(encode_str_xt_xn_imm(16, 17, off))
        self._emit_nested_rebase(self._returns_frame, 17)
        self.asm.emit(encode_mov_zr_xn(0, 17))

    def _emit_nested_rebase(self, st, base_reg: int) -> None:
        """Re-point the COPY's nested slots at the copy, level by level.

        The FLATTENED placement has no parent left in it, so a level-2 frame's
        address would have been stored in the TOP object's slot
        at the grandchild's index and the copy would point at the block being
        reclaimed.  A recursive walk over `struct_block_direct_children` keeps
        each row's parent in hand, which is the same reason the placement loops
        are recursive.
        """
        for _fname, slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs):
            _emit_add_imm(self.asm, 16, base_reg, child_off)
            self.asm.emit(encode_str_xt_xn_imm(16, base_reg, 8 * slot))
            self._emit_nested_rebase(child, base_reg)

    def _emit_frame_base(self, offset: int) -> None:
        """X9 = the address of the receiver frame `offset` bytes into the area.

        Literally `_emit_list_base`: the frames are at the bottom of the same
        reserved scratch the blobs are, at the same `SP + offset` addresses, and
        the only difference is that the blob cursor is told to start above
        them. Sharing the one routine rather than writing a second one is what
        makes "a frame is a blob that the cursor skips" true by construction
        instead of by two address computations agreeing."""
        self._emit_list_base(offset)

    def _emit_ctor_receiver(self, node) -> None:
        """X0 = the block the inlined `__init__` is constructing, or its slot.

        The two nodes `model.init_receiver_rewrite` produces, and the arithmetic
        is the same two instructions in the same order the store loop above
        uses: `_emit_frame_base` puts the block's address in X9 and a field read
        is a load at `X9 + 8·slot`.  The address is X9-RELATIVE, so this is
        correct at any point in the body whatever SP is doing — which matters
        because the value is an ARGUMENT of a lifted method call and the
        arguments after it are evaluated (and spill) in between.

        X9 → X0 because a bare expression leaves its value in X0 and this is
        reached through `_emit_expr`, the same door every other value comes
        through.
        """
        site = self._frame_sites.get(id(node.call))
        if site is None:
            raise CodegenError(
                f"a read of the receiver of a constructor at a site this "
                f"function did not reserve a receiver frame for — the frame "
                f"layout and the body disagree, which is a compiler bug, not a "
                f"program error")
        self._emit_frame_base(site[1])
        if isinstance(node, M.CtorField):
            self.asm.emit(encode_ldr_xt_xn_imm(0, 9, 8 * node.slot))
            return
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_fresh_one_word(self, name: str, st, e=None) -> None:
        """`S()` for a struct of zero or one field — a value, not a call.

        The one word a fresh struct holds is its sole field brought up at that
        field's default (formal.model.struct_default_word), which is zero only
        when there is no default to honour. Emitting a hard 0 regardless was
        the same class of bug as emitting a call: a program that read the field
        without writing it first got a value the source never said, and it built
        and ran and was wrong.

        A default that is not a literal is refused, naming the field. Substituting
        0 for it is the bug; evaluating it at the call site would mean resolving
        names in a scope the constructor does not have, and guessing there is
        the same failure wearing a hat.

        **THE FRAME-VALUED SOLE FIELD IS THE THIRD CASE, and it is the one that
        was a null pointer.** When the sole field holds a nested FRAME, this word
        is an ADDRESS: a fresh word of zeros is a load from address 0 on the
        first field read, from a green build, with no diagnostic
        (fixed 2026-10-03 in 4af77b16, where a one-field struct whose
        sole field holds a frame brings that frame up instead of a null
        word). So the nested frame is brought up here, exactly as
        `_emit_frame_constructor` brings up a struct of two or more fields'
        nested frames — its defaults, then its own nested subtree, deepest
        first — and its ADDRESS is the value. `e` is the construction node, and
        it is what finds the site: the bytes were reserved in the prologue by
        `model.struct_constructor_sites`, so the frame exists before the body
        runs and this is only bringing it up, which is the whole difference
        between a layout change and a new lowering."""
        kind, payload = M.struct_default_word(st, self._structs)
        if kind == M.DEFAULT_OPAQUE:
            raise CodegenError(
                f"constructing {name} cannot bring its field {payload!r} up at "
                f"its default on this path: the default is not a literal, and "
                f"this constructor has no scope to evaluate it in (assign the "
                f"field explicitly after `S()` instead, which is the same "
                f"program with a representation)")
        if kind == M.DEFAULT_STRING:
            self._emit_expr(F.StringLiteral(value=payload))
            return
        if kind == M.DEFAULT_NESTED_FRAME:
            field_name, nested = payload
            site = self._frame_sites.get(id(e)) if e is not None else None
            if site is None:
                raise CodegenError(
                    f"constructing {name} needs the frame its field "
                    f"{field_name!r} holds, and no prologue reservation was "
                    f"made for one: the frame has to exist before the body runs, "
                    f"so it cannot be handed out by a bump pointer the way a "
                    f"list blob is. This is a disagreement between the "
                    f"construction's layout table and the body rather than a "
                    f"limit of the path — a compiler bug.")
            # The nested struct's own subtree first, then its own slots: the
            # same order `struct_block_direct_children` lays them out in, and
            # through `_emit_frame_nested` ITSELF rather than a second walk of
            # the same rows — that helper reads only the struct and the offset
            # out of the tuple it is handed, so passing the nested pair brings a
            # subtree up at the offset the layout chose.
            self._emit_frame_nested((nested, site[1], ()))
            self._emit_frame_bringup(nested, site[1])
            # …and the nested struct's OWN nested frames' ADDRESSES, which is
            # the third step and the one whose absence was a NULL SLOT. The
            # frame-valued sole field used to stop after the two above, on the
            # reasoning that its own address is the result — which is true and
            # says nothing about the frames INSIDE it. A `nested` whose own
            # typed-nested field holds a frame had that field's slot left at the
            # zero `_emit_frame_defaults` just wrote, so the first read through
            # it was a load at address 0: measured, both architectures,
            # `struct Deep: x, y` / `struct Inner: a, b, d: Deep` /
            # `struct Outer: n: Inner` with `o.n.d.x = 5` built, ran and died of
            # SIGSEGV (exit 139), while the depth-1 and depth-2 reads of the same
            # three structs answered correctly.
            # `bugs/FORMAL_a_one_field_struct_whose_only_field_is_a_nested_
            # frame.md` §2 has the disassembly.
            #
            # AFTER the defaults above, not before: the slot this stores into is
            # one of the slots they wrote, and the framed path orders it the
            # same way for the same reason (`_emit_frame_positional`).
            self._emit_frame_nested_addresses((nested, site[1], ()))
            # …and the ADDRESS last, because every store above left something
            # else in X0. An address materialized once and then overwritten is a
            # null pointer, which is the bug this case exists to close.
            self._emit_frame_base(site[1])
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return
        self._emit_mov_imm("X0", int(payload or 0))

    def _specialization_args(self, e: F.CallExpr, ct_params: list) -> list:
        """The argument expressions binding `ct_params` at this call site."""
        try:
            return comptime_eval.specialization_args(e, ct_params)
        except ValueError as exc:
            raise CodegenError(str(exc))

    def _receiver_argument(self, e, name):
        """Which of this call's arguments is a by-reference RECEIVER, or None.

        One reader for both halves of the question, because the two halves are
        what make it a trap: `self._recv_ref_sites` knows the calls this module
        compiled the callee for, and a cross-module call is not in it — its
        callee is a SYMBOL — so reading only the local table passes a VALUE to a
        callee that dereferences it. Measured before this existed: a cross-module
        `c.bump(5)` printed `c=10`, the callee's new value computed and dropped,
        because the per-module write-back table could not see the call.

        So the answer comes from the CALLEE'S OWN DECLARATION, which is the one
        source that covers all three ways a callee can be reached:
        `formal/build.py` marked the definitions this module compiled
        (`_recv_ref_receiver`), and `formal/imports.py`'s `external_declarations`
        read the imported module's own source for the rest — so a call across a
        dylib boundary obeys the same convention as a call inside one, which is
        the entire point of a boundary contract. Not 0 unconditionally: a
        generic method's comptime parameters are passed AHEAD of the runtime ones
        (`model.incoming_args`, and the argument loop above prepends
        `self._specialization_args`), so the receiver of `def pop[SomeT](mut
        self)` lands one or more slots in.

        `None` for a callee with no declaration at all — a C symbol from a
        library with no source, which is by definition not a Mojo mutator, so
        its receiver is an ordinary argument. A callee whose declaration is not
        a one-field mutator is likewise an ordinary argument.
        """
        recv = M.declared_receiver_writeback(self._callee_decl(name))
        if recv is None:
            return None
        decl = self._callee_decl(name)
        if id(e) not in self._statement_calls \
                and not M.declared_returns_a_value(decl):
            # The MEMBER name as the source spells it, from the build pass's own
            # entry where there is one — `Cell.bump`, not `Cell.Cell_bump`, and
            # not the receiver. Read off the declaration for a cross-module
            # callee, which is all the name that path has.
            entry = self._recv_ref_sites.get(id(e))
            if entry is not None:
                wb = entry[0]
                owner, member = wb.owner, wb.member
            else:
                owner = getattr(getattr(decl, "_owner_struct", None), "name",
                                name)
                member = decl.name
            raise CodegenError(M.mutating_receiver_value_refusal(
                owner, member, recv))
        fdef = self._functions.get(name)
        ct = len(_comptime_param_names(fdef)) if fdef is not None else 0
        return ct

    def _address_taken_for(self, f) -> tuple:
        """The locals of `f` this function must hand over by ADDRESS.

        `formal/build.py`'s `_plan_receiver_call_sites` publishes the answer for
        the calls whose callee THIS module compiles. The cross-module calls are
        added here, from the same `_callee_decl` reader `_receiver_argument`
        uses, because the build pass runs before the imports resolve and has no
        declarations to read — and a local that is spilled in one build and in a
        register in the other is two different ABIs for one program.

        PUBLISHED back onto `f._address_taken`, rather than kept beside the
        allocation, because `var_register_map` reads that attribute to give the
        proof generator the same per-block register facts the codegen allocated.
        Two answers to "which locals have registers" is the disagreement that
        makes a proof about the wrong code.
        """
        names = list(getattr(f, "_address_taken", ()) or ())
        seen = set(names)
        for node in M.iter_nodes(getattr(f, "body", None)):
            if not isinstance(node, F.CallExpr) or not node.args:
                continue
            name = _callee_symbol(node.func)
            if name is None:
                continue
            if self._receiver_argument(node, name) is None:
                continue
            recv = node.args[self._receiver_argument(node, name)]
            if isinstance(recv, F.IdentExpr) and recv.name not in seen:
                seen.add(recv.name)
                names.append(recv.name)
        f._address_taken = tuple(names)
        return f._address_taken

    def _emit_receiver_argument(self, recv, name) -> None:
        """X0 = the ADDRESS of the local `recv`, for a by-reference receiver.

        Off the frame pointer, which is what makes the local's home BE the
        storage the callee writes through: `formal/build.py` put the name past
        every register in `_allocation_order` for exactly this. A local with no
        spill slot has no address to hand over, and passing its VALUE would be
        the old defect with a new name — so it is refused rather than emitted.
        """
        if not isinstance(recv, F.IdentExpr) or recv.name not in self._var_spills:
            raise CodegenError(M.receiver_address_refusal(
                name, recv.name if isinstance(recv, F.IdentExpr)
                else type(recv).__name__))
        _emit_sub_imm(self.asm, 0, 29, self._spill_off(recv.name))

    def _emit_call(self, e: F.CallExpr) -> None:
        # `external_call["sym", RetType](args…)` — a direct call to the C symbol
        # the bracket names, with `RetType` marshalling the result.
        #
        # Intercepted at the TOP, before `_callee_symbol`, and that is the whole
        # point: `_callee_symbol` reads the bracket as a generic's comptime
        # specialization and answers `external_call`, so without this the call
        # became `BL external_call` — a symbol no library defines, on an image
        # that would have died in dyld.
        #
        # The `is_extern_call` flag is the other half, and it is what makes
        # `std/os/env.mojo` lowerable at all: the bracket names a C SYMBOL, and
        # that module defines Mojo functions called `getenv`, `setenv` and
        # `unsetenv` over the same three C symbols.  A name is looked up in
        # `self._functions` before the extern path is taken, so a bare name
        # would have branched to the module's OWN `getenv` — which takes an
        # `Int` and returns an `Int`, so the call "succeeded" and the program
        # then read an Int where it had asked for a `char *` and segfaulted
        # dereferencing it.  A C function and a Mojo function occupy different
        # namespaces in the language (the real compiler mangles the Mojo one to
        # `__mlir_fn.env.getenv`), so on this path the C symbol must go to the
        # extern machinery even when this image declares that name — and the
        # BUILTIN interception below must be skipped for the same reason, since
        # `external_call["printf", Int32](fmt, n)` is a call to `printf` with
        # the format the source wrote, not `print`.
        ext_return = None
        is_extern_call = M.is_external_call_template(e.func)
        # `debug_assert` — a builtin of the LANGUAGE, intercepted before
        # `_callee_symbol` for the same reason `external_call` is: it is not a
        # symbol on this link line, and left to the extern path it became a
        # `BL debug_assert` that nothing defines. BEFORE `_callee_symbol`
        # rather than beside the `print` arm because the BRACKETED spelling is
        # the one this backend's reader cannot flatten at all — x86-64's
        # `_callee_symbol` has no `SubscriptExpr` arm — so asking the shared
        # predicate on the CALL is what lets the two architectures answer the
        # same question about the same call. One predicate, two arms.
        if not is_extern_call and M.debug_assert_is_call(e):
            self._emit_debug_assert(e)
            return
        if is_extern_call:
            symbol, ext_return, why = M.external_call_spec(e.func)
            if why is not None:
                raise CodegenError(M.external_call_refusal(
                    M.external_call_spelling(e.func), why))
            name = symbol
        else:
            name = _callee_symbol(e.func)
        # Handle enum variant constructors: EnumType.VariantName
        # Check if the callee is a MemberExpr on an IdentExpr (type name)
        if isinstance(e.func, F.MemberExpr) and isinstance(e.func.obj, F.IdentExpr):
            enum_name = e.func.obj.name
            variant_name = e.func.member
            # Check if this is an enum type
            if M.struct_is_enum(self._structs, enum_name):
                # Get the variant's integer tag from the struct's class constants
                enum_struct = self._structs.get(enum_name)
                if enum_struct:
                    for const_name, const_default in M.struct_class_constants(enum_struct):
                        if const_name == variant_name:
                            # Emit the variant tag as an immediate integer
                            tag_value = M.class_constant_word(variant_name, const_default, ())[1]
                            if isinstance(tag_value, int):
                                self._emit_mov_imm("X0", tag_value)
                                return
        if name is None:
            if isinstance(e.func, F.DottedLiteral):
                raise CodegenError(
                    f"unsupported call target on the formal arm64 path: "
                    f"dot-relative enum variant '{e.func.path}' used as a "
                    f"constructor requires type context to resolve. Use the "
                    f"fully qualified name (e.g., EnumName.{e.func.path}) or "
                    f"a type annotation.")
            raise CodegenError(
                f"unsupported call target on the formal arm64 path "
                f"(got {type(e.func).__name__})")
        # A CALLEE THIS FUNCTION BINDS.  `func(i)` inside a function that took
        # `func` as a parameter is a call through a VALUE, and `name not in
        # self._functions` below cannot tell it from a call to a C symbol: both
        # are "a name this unit does not compile", and the extern path's job is
        # to emit a call to a symbol, so it emitted a call to a symbol spelled
        # `func`.  The image was then caught by the bind audit four stages
        # later, as a symbol nothing on the link line provides — a true
        # statement, and one that says nothing about the construct, so
        # `stdlib/std/algorithm/backend/cpu/map.mojo` (whose only statement is
        # `func(i)`) was classified `not-answerable/unresolved-extern` rather
        # than as the codegen gap it is.
        #
        # Asked HERE, at the one line that takes the extern path, and not in the
        # link audit: a name a function binds is a word in a register, a spill
        # slot, a receiver's frame or a `__DATA` cell, so there is no code
        # address in it for a call to land on.  The decision and the words are
        # `model.callee_is_a_bound_value` / `model.callee_value_refusal`, read
        # by x86-64 from the same two, so the architectures cannot disagree
        # about one call.
        #
        # IT LOWERS NOW, and what used to be a refusal is one branch through the
        # word.  `is_extern` is FALSE for it, which is the whole of the change
        # downstream: every arm guarded on `is_extern` below is about calling a
        # C symbol and none of them applies to a branch through a value, while
        # the argument loop, the ABI split and the call itself are the same code
        # either way.  A function value is a CODE ADDRESS on this path
        # (`_load_var`'s last home), so `BLR` is the instruction and
        # `model.value_call_bracket_reading` is what settles the one genuinely
        # ambiguous shape — a bracketed callee, which is a specialization or an
        # index and only the parameter's declared type can say.
        through_value = (not is_extern_call and name not in self._functions
                         and name not in self._import_aliases
                         and (M.callee_is_a_bound_value(self._cur_fn, name)
                              or M.callee_is_a_module_slot_function(
                                  name, self._functions)))
        # …and the name has to be a BARE one. `_callee_symbol` flattens a
        # subscript callee to its base, so `a.b[3](x)` arrives here as `a.b`
        # and `a[i](x)` as `a`; only the first of those is a name the function
        # binds as a callable. `comptime.specialization_name` is the one
        # recogniser of the bare spelling (`monomorph._callee_base` reaches the
        # same one), so the test is asked rather than spelled.
        through_value = through_value and (
            e.func.name == name if isinstance(e.func, F.IdentExpr)
            else comptime_eval.specialization_name(e.func) == name)
        if through_value:
            ann = M.param_annotation(self._cur_fn, name)
            # A keyword, or a bracket this build cannot read as a
            # specialization, is the construct's own refusal; a parameter whose
            # DECLARED type cannot hold a function is `callee_value_refusal`.
            # Both are asked here, at the one line that decided the call is
            # through a value, so the two architectures cannot refuse it
            # differently.
            if e.kwargs:
                raise CodegenError(M.value_call_keyword_refusal(
                    M.member_chain_text(e.func), "a keyword argument in"))
            if not M.value_callee_can_hold_a_function(ann):
                raise CodegenError(M.callee_value_refusal(
                    name, self._cur_fn, M.member_chain_text(e.func), ann))
            # The word is an integer / a container / a string, because this
            # function's own STATEMENTS say so — the other end of the same
            # analysis as `formal/build.py`'s pre-pass, and asked here because
            # `self._vkinds` is what decides it and this is where that table
            # lives. `value_callee_can_hold_a_function` above reads the
            # DECLARATION; this reads the FLOW, and neither can see the other:
            # a local bound to `17` has no annotation to refuse on, and
            # the deleted FORMAL doc on function-value calls not proved to be calls
            # is what covers what is left when neither has an answer.
            holds = M.callee_word_is_not_an_address(
                self._cur_fn, name, self._vkinds)
            if holds is not None:
                raise CodegenError(M.not_a_code_address_refusal(
                    M.receiver_shape_text(e.func), holds,
                    where=self._cur_fn.name))
            if isinstance(e.func, F.SubscriptExpr):
                # A bracketed callee through a value: a specialization, or an
                # index into a container. Only the parameter's declared type
                # can say, and it is `model.value_call_bracket_reading`'s
                # question for one reason —
                # `std/algorithm/backend/tile.mojo`'s
                # `workgroup_function: Some[Static1DTileUnitFunc]`, which
                # cannot be indexed at all, so its brackets can only be
                # comptime parameters.
                if M.value_call_bracket_reading(self._cur_fn, name, ann) \
                        != "specialization":
                    raise CodegenError(M.value_bracket_reading_refusal(
                        name, self._cur_fn, ann))
        # The three builtins this emitter intercepts by BARE NAME, read out of
        # `model.EMITTER_BUILTINS` rather than spelled here, for the reason that
        # table's comment gives: the set of names a backend compiles itself is a
        # fact three places have to agree on — this chain, the x86-64 one, and
        # `model.FRAME_VARIADIC_BUILTIN_CALLS` — and three hand-written copies of
        # it are three chances for a caller to be told a callee is compiled when
        # it is not, or the reverse. `_emit_range_list` takes the ARGS LIST and
        # the other two take the CallExpr; that asymmetry is the emitter's and is
        # why the table names the method rather than dispatching it.
        if not is_extern_call and name == "range":
            self._emit_range_list(list(e.args))
            return
        # `str(<integer literal>)` / `repr(<integer literal>)` folds in
        # `_emit_text_conversion_literal`; every other shape declines there
        # and is refused downstream for the run-time value it is.
        if not is_extern_call and name in ("str", "repr") \
                and self._emit_text_conversion_literal(e):
            return
        # A NAME THIS UNIT DEFINES WINS OVER THE BUILTIN TABLE — see x86_64's
        # twin of this guard for the corpus program (`formal/examples/sum.mojo`,
        # a `def sum` that recurses) and for why the pre-pass and the emitters
        # must subtract the same set.
        if (not is_extern_call and M.emitter_lowers(name)
                and not through_value
                and name not in self._functions):
            if name == "len":
                self._emit_len(e)
                return
            if name == "print":
                self._emit_print(e)
                return
            if name in ("ord", "chr", "hash"):
                self._emit_text_builtin(e, name)
                return
            if name == "sorted":
                # `sorted` requires a comparison call per element, which this path
                # cannot express (it would need to call through a value).
                raise CodegenError(M.builtin_binding_refusal(
                    "sorted", "a sort — a comparison call per element, and a call "
                    "through a value is not a thing this path can express. Write "
                    "the operation out in the source."))
            if name == "list":
                # `list(iterable)` converts an iterable to a list, which requires
                # a heap allocation for the result. This path has no heap and
                # represents lists as frame-allocated blobs that cannot be copied.
                # List literals like `[1, 2, 3]` work because they are constructed
                # directly in the frame. Write the operation out in the source.
                raise CodegenError(M.builtin_binding_refusal(
                    "list", "a list constructor — converting an iterable to a list "
                    "requires a heap allocation which this path does not have. "
                    "Use a list literal `[...]` or build the list element by element."))
            if name == "sum":
                # `sum(iterable)` folds over a sequence, which requires iterating
                # and accumulating. This path cannot express a loop with a call
                # through a value (the addition). Write the operation out in the source.
                raise CodegenError(M.builtin_binding_refusal(
                    "sum", "a fold over a sequence — requires iterating and "
                    "accumulating with a call through a value, which this path "
                    "cannot express. Write the loop out in the source."))
            if name == "enumerate":
                # `enumerate(iterable)` generates (index, value) pairs, which
                # requires a generator or iterator that this path cannot express.
                raise CodegenError(M.builtin_binding_refusal(
                    "enumerate", "an iterator of pairs — requires a generator "
                    "or iterator which this path cannot express. Write the loop "
                    "out in the source with an explicit index variable."))
        if not is_extern_call and M.builtin_function(name) == "file_open":
            self._emit_open(e)
            return
        # A BUILTIN WHOSE C NAMESAKE IS A DIFFERENT FUNCTION.  Asked here, at the
        # same chokepoint as the three intercepts above and for the same reason:
        # this is the last point where a bare name is still a NAME, and after it
        # the extern path would bind whatever the C library happens to export
        # under it.  `abs`, `pow` and `round` are all defined by libSystem, so
        # the bind audit's provider check finds one and the image links — into a
        # 32-bit `abs`, and two `double`-returning functions whose results this
        # path reads out of an integer register.  Measured on both
        # architectures: `pow(10, 2)` answered 0, `round(7)` answered 7 here and
        # 0 on x86-64, and `abs(2**40+5)` answered 5 on both, where CPython
        # answers 100, 7 and 1099511627781.  The refusal, the table and the
        # measurement are `model.builtin_binding_refusal`'s; the x86-64 chain
        # asks the same question at the same line for the same reason.
        refusal = (M.builtin_binding_refusal(name)
                   if (not is_extern_call and not through_value
                       and name not in self._functions) else None)
        if refusal:
            raise CodegenError(refusal)
        # A FORMAT STRING THIS CALL CANNOT USE — a `%s` conversion handed
        # something that is not text, or a conversion with no argument behind
        # it.  Asked here for the same reason `print` is intercepted two lines
        # above and not left to the extern path: the format string is the
        # SOURCE's, and this is the last place both the format and the varargs
        # are in hand together.  `print` builds its own format and so cannot get
        # it wrong; `printf` takes one unchecked all the way to C, where `%s`
        # walks bytes at the address it is handed looking for a NUL and every
        # conversion is a request for one more argument.  Measured with these
        # refusals lifted, on both architectures: `a = 5; printf("[%s]", a)`
        # builds, runs, prints nothing and dies of SIGSEGV, exit 139; and
        # `printf("50% done")` prints `50 0one` here and `50143074168one` on
        # x86-64, because `% d` is a conversion and the two machines disagree
        # only about what was left where it reads.  The decisions and the
        # messages are `model.printf_format_refusal`, shared with x86-64; it
        # gates on the resolved CALLEE rather than on `is_extern_call`, so
        # `external_call["printf", Int32](fmt, n)` — which reaches this same
        # line with `name == "printf"` — is asked the same question.
        # Try to fold width/precision on known non-ASCII text first.
        try:
            idx_f = M.printf_format_arg_index(name)
            if idx_f is not None and idx_f < len(e.args):
                fmt_node = e.args[idx_f]
                if isinstance(fmt_node, F.StringLiteral):
                    fmt_text_f = F.decoded_literal(fmt_node)
                    vargs = list(e.args[idx_f + 1:])
                    def _text_of_arg(a):
                        t = self._printf_arg_text(a)
                        if t is not None:
                            return t
                        try:
                            if isinstance(a, F.IdentExpr):
                                nm = a.name
                                if nm in self._text_vals():
                                    cv = self._text_vals()[nm]
                                    if isinstance(cv, str):
                                        return cv
                                    t2 = M.string_literal_text(cv)
                                    if t2 is not None:
                                        return t2
                                    t2 = self._printf_arg_text(cv)
                                    if t2 is not None:
                                        return t2
                        except Exception:
                            pass
                        return None
                    folded = M.printf_fold_text_widths(name, fmt_text_f, vargs, _text_of_arg)
                    if folded is None:
                        # Step 13d: text the build cannot see, in an image that holds non-ASCII
                        # text, becomes the star form with widths computed in characters.
                        folded = M.printf_runtime_rewrites(
                            name, fmt_text_f, vargs, _text_of_arg,
                            lambda a: self._is_string_subscript(a.obj))
                    if folded is not None:
                        new_fmt, new_vargs = folded
                        new_args = list(e.args)
                        new_args[idx_f] = F.StringLiteral(new_fmt)
                        new_args[idx_f + 1:idx_f + 1 + len(vargs)] = new_vargs
                        e = F.CallExpr(func=e.func, args=new_args, kwargs=getattr(e, "kwargs", None), line=getattr(e, "line", None), col=getattr(e, "col", None))
        except Exception:
            pass
        self._refuse_unusable_printf_format(name, e)
        # …and the same call's VARARGS, a value this build knows is `None`
        # among them.  Direction (b) makes a call to a function that always
        # answers `None` a value whose TEXT is decided at build time, so `%s`
        # gets the four characters (`printf_none_argument_rewrite`) rather than
        # the word the callee never wrote.  A NUMBER conversion of the same
        # operand is refused, because CPython raises TypeError for
        # `"%d" % None` and this path has no exception to raise.  The rewrite
        # is the model's, asked at the same line in both emitters, so the two
        # architectures cannot render one call differently.
        rewritten = M.printf_none_argument_rewrite(
            name, list(e.args or []), self._vkinds.is_none_value)
        if rewritten is not None:
            new_args, reason = rewritten
            if reason is not None:
                raise CodegenError(reason)
            e = F.CallExpr(func=e.func, args=new_args,
                           kwargs=getattr(e, "kwargs", None),
                           line=getattr(e, "line", None),
                           col=getattr(e, "col", None))
        # …and the same call's ARGUMENTS against the callee's own parameter
        # types. Beside the line above and for the same reason — this is the last
        # point where the resolved callee and its arguments are both in hand —
        # and it is a different rule: that one reads the FORMAT, this one reads
        # the DECLARATION. `g(3.9)` for `def g(x: Int)` printed 3.9's bit
        # pattern plus one on both architectures where the interpreter answers
        # 4.9; `model.call_argument_kind_refusal` says why in the words.
        self._refuse_word_position_kind_mismatch(name, e)
        # …and a KERNEL-BYTES argument reaching a parameter the callee measures
        # as TEXT. Beside the check above and for the same reason — this is the
        # last point where the resolved callee and its arguments are both in
        # hand — and a different rule: that one reads the DECLARATION, this one
        # reads the callee's own BODY, because a `String` annotation is the
        # honest type and the foreignness is a fact about the bytes.
        self._refuse_foreign_bytes_into_text_parameter(name, e)
        # A DEREFERENCE.  Intercepted HERE rather than left to the value-method
        # table below for two reasons, and both are about the RESULT rather than
        # about the receiver.  A dereference is an EXPRESSION: `return
        # pointer.unsafe_value()`, `s._ptr = p.value()`, `String(unsafe_from_
        # utf8_ptr=ptr.value())` — the corpus puts it in argument, store and
        # return positions, and `_emit_value_method` is a statement emitter with
        # no result register, so the only place its answer can land is X0.  And
        # the decision has to be `model.dereference_lowering` and not
        # `model.value_method_refusal`, because the refusal cannot see the
        # function and so cannot see a declared pointee — which is the whole of
        # the pointer value model.
        # The `Optional` exception, and it is asked BEFORE the dereference
        # intercept because `unsafe_value` is in BOTH tables: it reads the
        # receiver's word rather than an address, and the pointer table would
        # answer it with "this is not a pointer type on this path" — a refusal
        # about a construct that is now answerable, which is the exact failure
        # the two tables' note above warns of. The test is the receiver's
        # DECLARED type naming an `Optional`, and it is deliberately the narrow
        # spelling rather than "the niche exists": an `Optional` with no niche
        # (`Optional[Int]`) must fall THROUGH to `_emit_value_method` so that
        # the refusal the reader gets is the representation's, naming the
        # payload type, rather than the pointer model's.
        if isinstance(e.func, F.MemberExpr) \
                and e.func.member in M.DEREFERENCE_TRY_NAMES \
                and not M.is_non_pointer_string(
                    self._expr_str_kind(e.func.obj)) \
                and M.optional_payload_annotation(
                    self._optional_receiver_annotation(e.func.obj)) is None:
            self._emit_dereference(e, e.func.member)
            return
        # A method on a plain VALUE is not a call to a symbol spelled
        # `recv.method`. `_callee_symbol` flattens both spellings to a dotted
        # name, so the two are told apart by the receiver: a local is a value
        # and the method is one of model.BUILTIN_VALUE_METHODS, anything else
        # is a module path and the dotted name really is an extern. Before
        # this, `items.append(4)` became `BL _items.append` — an image that
        # built and then died in dyld.
        if isinstance(e.func, F.MemberExpr) and \
                self._is_value_receiver(e.func.obj):
            self._emit_value_method(e, e.func.member)
            return
        # …and a METHOD call on a MODULE GLOBAL is neither of those: the name is
        # not a local, so `_is_value_receiver` answers False, and nothing on the
        # link line provides `H.append`, so the extern path would emit a call
        # against a dotted symbol and the build would die four stages later with
        # the LINK AUDIT's sentence about a symbol. The construct has no
        # lowering; naming it here, from the model's shared reader, is the
        # refusal the doc asks for and keeps both backends' words the same.
        if isinstance(e.func, F.MemberExpr):
            reason = M.module_global_method_refusal(
                e.func.obj, e.func.member, self._fn_local_names,
                getattr(self._cur_fn, "name", None))
            if reason:
                raise CodegenError(reason)
        # `mod.S(...)` — a CONSTRUCTION of a struct the module publishes. The
        # decision and its reasons are `model.dotted_struct_construction`; what
        # it needs from this emitter is the receiver-shape answer above, which
        # is why it sits immediately after it rather than beside the extern
        # path: a `recv.m(...)` on a value is a method call, and only a base
        # that is a MODULE can be a construction.
        if not is_extern_call and M.dotted_struct_construction(
                e.func, self._structs, self._import_aliases):
            self._emit_struct_constructor(e, e.func.member,
                                          self._structs[e.func.member])
            return
        # A type constructor is a conversion, not a call. Intercepted before the
        # extern path, because the extern path would emit a BL against a
        # symbol named e.g. `Int` that nothing defines (the decision is
        # formal/model.type_constructor_kind; the width normalization below is
        # the arm64 half).
        #
        # ONE exception, and it is decided by ARITY rather than by a name: a
        # name in `UNREPRESENTABLE_TYPE_CTORS` that THIS MODULE also declares
        # as a struct, called with that struct's field count.  The hand-kept
        # list is a statement about types this path cannot represent
        # abstractly; a struct of one field is a plain word, which is the most
        # representable thing there is, and the file's own declaration is the
        # only thing in hand that says what the name means.  See
        # `model.type_constructor_prefers_local_struct` for why the identity
        # and integer tables are NOT overridden — `Pointer` is a struct some
        # files here declare and an identity conversion, and preferring the
        # declaration would change a program's MEANING rather than its
        # verdict.
        if M.call_is_string_frame_reading(e):
            self._emit_struct_constructor(e, name, self._structs[name])
            return
        if not is_extern_call and name not in self._functions:
            nargs = len(e.args) + len(e.kwargs or [])
            if not M.type_constructor_prefers_local_struct(
                    name, self._structs, nargs):
                tkind = M.type_constructor_kind(name)
                if tkind is not None:
                    self._emit_type_constructor(e, name, tkind)
                    return
        if not is_extern_call and name in self._structs:
            self._emit_struct_constructor(e, name, self._structs[name])
            return
        is_extern = is_extern_call or (name not in self._functions
                                       and not through_value)
        # The gimple backend's C runtime is not an external dependency of THIS
        # target but a library of a different one, and it is spelled in the
        # source as bare `mojo_*` names (`mojo_sqlite3_open`, `mojo_list_len`,
        # `mojo_print`). Everything a call to one of those could bind to has
        # been ruled out above: not a function of this module, not a struct, not
        # a type constructor, and a dylib the program linked would have
        # supplied its own spelling below.
        #
        # What is left is decided by the runtime's ABI rather than by the name
        # (`model.gimple_runtime_callable`): a call is answerable when every
        # type crossing the boundary is one 64-bit word — which is what a value
        # IS here — AND the symbol is on the link line, which `_dylib_syms` is
        # (and `_aliased_export` is for a name bound by `from m import f as g`).
        # Note the two are independent and both are needed. A `MojoList *`
        # argument is a box no link line can answer, so it is refused EVEN IF a
        # dylib provides the symbol; and `mojo_print`, whose every type is a
        # word, is refused only because nothing here provides it. Refusing by
        # prefix got the first case right by accident and could not tell the
        # second from it.
        if is_extern and not M.gimple_runtime_callable(
                name, name in self._dylib_syms
                or self._aliased_export(name) is not None):
            raise CodegenError(M.gimple_runtime_refusal(name))
        dropped: list = []
        if is_extern and self._callee_decl(name) is None:
            # Unknown signature: AAPCS has no place for Python kwargs on a
            # raw BL. Drop them (they are almost always literals like
            # flush=True) and pass positional args only — same ABI the
            # extern path already uses for zero-kwarg calls. The dropped
            # keyword VALUES are still evaluated for their side effects, the
            # same rule `bind_call_arguments` applies to a variadic tail.
            args = list(e.args)
            dropped = [v for _k, v in (e.kwargs or [])]
            # …and the count is checked against what the MANIFEST publishes,
            # because "no declaration to read" must not mean "no contract to
            # obey". `extern_call_count_refusal` is the shared rule and returns
            # "" for every case it cannot decide, which is most of them (the
            # runtime dylib publishes no contract at all). Before it, a call
            # whose library shipped without its sources dropped its extra
            # arguments and read its missing ones out of an uninitialized
            # register — measured, `two(1, 2, 3)` printing 12 and `two(1)`
            # printing 1798665114 where CPython refuses both.
            refusal = M.extern_call_count_refusal(
                name, len(args),
                M.dylib_callee_export(self._dylib_by_name,
                                      self._dylib_by_module,
                                      self._dylib_forwarded,
                                      self._import_aliases, name))
            if refusal:
                raise CodegenError(refusal)
        else:
            # An extern callee whose DECLARATION is known goes through the same
            # binder as a local one. That is the whole fix for a default
            # argument that arrives as a stack address: the callee is not in
            # `self._functions`, but it is in `self._extern_decls`, keyed by
            # the export symbol the call binds, and `bind_call_arguments` is
            # the one implementation of "which argument lands on which
            # parameter, and what fills the gap".
            # A callee reached through a word has NO declaration in this image,
            # so the binder has nothing to bind against and every argument is
            # passed exactly as the call site wrote it — in position, with the
            # specialization's brackets AHEAD of them. That is the same rule
            # the direct path applies to a generic's comptime parameters
            # (`comptime.param_names`: they are ordinary leading arguments),
            # read through the one bracket reader
            # `formal/monomorph.py::supplied_bracket_args`, so there is one
            # answer to "what does `f[a, b](x)` pass" rather than one per
            # backend and one per callee kind.
            if through_value:
                args = monomorph.supplied_bracket_args(e) + list(e.args)
            else:
                args, dropped = self._bind_call_args(name, e)
        # A comptime specialization `f[a, b](x)` binds the callee's comptime
        # parameters (which are leading arguments on this path), so the bracket
        # expressions are evaluated here, in the caller's scope, and passed
        # ahead of the call-time arguments. A bare `f(x)` to the same generic
        # binds each comptime parameter to 0: this path has no type inference
        # to deduce them from the arguments, and 0 is the same "unknown
        # compile-time value" every other unresolved compile-time name
        # already gets here — but the two spellings can never disagree about
        # the callee's arity, because both go through the same parameter list.
        if not is_extern:
            fdef = self._functions.get(name)
            ct_params = _comptime_param_names(fdef) if fdef is not None else []
            if ct_params:
                bound = self._specialization_args(e, ct_params)
                args = bound + list(args)
        elif not is_extern_call and isinstance(e.func, F.SubscriptExpr):
            # A BRACKETED callee this unit does not compile. The branch above
            # is the only place a specialization's brackets are turned into
            # arguments, so without this the brackets are silently DROPPED and
            # `plain[3](5)` is emitted as `plain(5)` — measured, an image that
            # built, ran and printed a number the source never wrote. The
            # shared text is `model.specialization_call_refusal`, which x86-64
            # asks too.
            #
            # `and not is_extern_call`, and that is load-bearing rather than
            # belt-and-braces: `is_extern` is `is_extern_call or name not in
            # self._functions`, so an `external_call["setenv", Int32](…)` is
            # `is_extern` TOO — and this arm, keyed on `is_extern` and the
            # bracket, then refused the whole `external_call` construct as a
            # specialization, naming the C symbol `setenv` as a generic. The
            # construct is not a specialization and it is lowered, ten lines
            # above, by the same `is_extern_call` flag every other arm in this
            # function is gated on. Measured: 9 of `test_formal_external_call.py`'s
            # 29 cases, on both architectures, before this guard.
            raise CodegenError(M.specialization_call_refusal(name))
        # Flatten `*star` / reject `**dst` before the arity check so a
        # single list literal expands to its elements (common: f(*[a,b])).
        flat: list = []
        side_effects: list = []
        for a in args:
            if isinstance(a, F.UnaryOp) and a.op == "*":
                op = a.operand
                if isinstance(op, (F.ListExpr, F.TupleExpr)):
                    flat.extend(op.elements)
                    continue
                # Dynamic *unpack: no static expansion under AAPCS — keep
                # the operand's side effects, contribute no positional.
                side_effects.append(op)
                continue
            if isinstance(a, F.UnaryOp) and a.op == "**":
                # **kwargs: evaluate mapping for effects; formal ABI has no
                # keyword slots (same drop as unknown-signature kwargs).
                side_effects.append(a.operand)
                continue
            flat.append(a)
        args = flat
        # Side-effect-only operands must still run, but AFTER real args are
        # evaluated would reorder observably — evaluate them first into a
        # pushed slot, then the real args on top, then pop in reverse.
        # Simpler and order-preserving enough for compile: run them first
        # (they don't produce call arguments).
        for se in side_effects:
            self._emit_expr(se)
        sret_site = self._ret_frame_sites.get(id(e))
        blob_site = self._ret_blob_sites.get(id(e))
        nargs = len(args) + (1 if sret_site is not None else 0)
        # AAPCS passes the first eight arguments in X0..X7. A ninth has no
        # register, and this path has no stack-argument convention to fall
        # back on, so the call is REFUSED here rather than truncated: the
        # alternative — evaluate the extra arguments for their side effects,
        # drop them, and branch — built an image that ran and read the ninth
        # parameter as ZERO, which is a perfectly good answer to a great many
        # questions (measured: `nine(1,...,9)` returned 1 where the source
        # says 90001). A wrong value is strictly worse than a refusal here,
        # because nothing downstream can tell a dropped argument from a
        # caller who passed zero. Same shape, same words, as the x86-64
        # check in `_emit_call` there — the two differ in their limit (8 vs
        # 6) because the ABIs do, not in what they do about it.
        #
        # `nargs` and not `len(args)`, because the returned-frame hidden word
        # below IS an argument — the callee reads it out of the register
        # after the last source one — so eight source arguments to a
        # frame-returning function is a NINE-argument call. The frame
        # overflow check that used to sit after the pushes is hoisted to
        # here, so ONE refusal covers both overflows and the
        # evaluate-then-drop it guarded against is gone with it: with the
        # drop removed, that later check had nothing left to catch, and
        # keeping it would be a second answer to a question asked once.
        # The frame case still gets the construct's OWN sentence, which
        # names the hidden word and the budget it ran into rather than
        # reporting a count the reader cannot account for.
        # AAPCS splits the arguments: the first eight in X0..X7 and the rest in
        # the caller's frame at ascending offsets from the SP the callee enters
        # with.  Both halves are implemented, so the refusal below is a FRAME
        # bound rather than the ABI's register count — it used to be
        # `nargs > _ABI_ARG_REGS`, which was true about X0..X7 and wrong about
        # the consequence: `pack(fmt, v0..v7)` is nine arguments and the
        # alternative it protected against (evaluate the extra arguments, drop
        # them, and branch) built an image that read the ninth parameter as
        # ZERO — measured, `nine(1,...,9)` returned 1 where the source says
        # 90001.  A wrong value is strictly worse than a refusal, but so is a
        # refusal to a program the ABI can express, and this one can.
        n_stack = max(0, nargs - _ABI_ARG_REGS)
        if nargs > _MAX_INCOMING_ARGS:
            raise CodegenError(
                f"call {name}(): {nargs} arguments exceeds the "
                f"{_MAX_INCOMING_ARGS} the formal arm64 ABI passes "
                f"({_ABI_ARG_REGS} in registers and "
                f"{_MAX_INCOMING_ARGS - _ABI_ARG_REGS} on the stack)")
        # The returned-frame hidden word IS an argument — the callee reads it
        # out of the register after the last source one — so eight source
        # arguments to a frame-returning function is a NINE-argument call. It
        # has to land in a REGISTER: the callee reads it at index
        # `len(incoming)` by `_load_home_from_reg` and has no stack convention
        # for it, so this is the one case the split above cannot absorb and it
        # keeps the construct's OWN sentence rather than a count the reader
        # cannot account for.
        if sret_site is not None and len(args) >= _ABI_ARG_REGS:
            raise CodegenError(
                M.returned_frame_convention_refusal(name, len(args))
                or f"calling {name}() needs one hidden word for the "
                   f"caller's block and there is no argument register "
                   f"left for it")
        # The outgoing-argument area, reserved FIRST and as a multiple of 16 so
        # SP is still aligned at the call (AAPCS requires it, and every other
        # SP movement in this backend is a multiple of 16 for the same reason).
        # Reserving before anything is evaluated is what makes the slots below
        # safe: an argument expression that itself CALLS pushes and pops
        # symmetrically, so it works strictly under the area this reserved and
        # cannot land in it.
        stack_bytes = 0
        if n_stack:
            stack_bytes = 16 * ((n_stack + 1) // 2)
            _emit_sub_imm(self.asm, 31, 31, stack_bytes)
        # The STACK arguments first, each stored into the slot the callee will
        # read it from.  FIRST is load-bearing and not a style preference: the
        # register arguments below are spilled with a `STP [SP, #-16]!` each,
        # so evaluating them first would move SP 128 bytes down and every
        # `[SP + 8k]` above would land in the register spill area instead of
        # the reserved outgoing slots.  Measured before this was reordered, with
        # the offsets correct for the SP at the time: `nine(1..9)` returned 37
        # where the source says 45, and `ten(1..10)` returned 0 where it says
        # 1000000010 — the ninth argument read as zero, which is the wrong value
        # the ORIGINAL refusal existed to prevent, arriving by a different road.
        #
        # Storing them before the register spills is also what makes a nested
        # call in a stack argument safe: with the area reserved and nothing else
        # pushed yet, that nested call pushes strictly below it.
        for k in range(n_stack):
            self._emit_expr(args[_ABI_ARG_REGS + k])
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 8 * k))
        # The register arguments. Evaluate left-to-right, spilling each result
        # so nested evaluations (which clobber X0/X1/X2) don't destroy earlier
        # arguments. Pop in reverse so arg0 lands in X0. Second slot of each
        # push/pop is XZR so loads never clobber a live arg.
        #
        # A BY-REFERENCE RECEIVER is the one argument that is not an ordinary
        # expression: the callee writes the receiver's new value back through
        # it, so it is the ADDRESS of the caller's own storage rather than the
        # value in it.
        recv_arg = self._receiver_argument(e, name)
        # A CALLEE REACHED THROUGH A WORD is evaluated and spilled FIRST, below
        # every argument, and popped back after them.  Both halves of that are
        # forced:
        #
        #   * first, because the source writes the callee before the arguments
        #     and an argument expression here can be an arbitrary call that
        #     clobbers every caller-saved register — so evaluating the callee
        #     after the arguments would read whatever the last one left;
        #   * lowest on the stack, because the pops below are a fixed count, so
        #     a slot pushed UNDER them is the one still there when the count is
        #     spent, and a slot pushed over them would be popped as argument 0.
        #
        # X16 is the destination and X17 the pair's second half: both are
        # temporaries under AAPCS and neither is an argument register, and at
        # this point nothing transient is live (the last argument was popped).
        if through_value:
            self._emit_expr(e.func.obj if isinstance(e.func, F.SubscriptExpr)
                            else e.func)
            self.asm.emit(encode_stp_sp_pre(0, 31))
        for i, arg in enumerate(args[:_ABI_ARG_REGS]):
            if i == recv_arg:
                self._emit_receiver_argument(arg, name)
            else:
                self._emit_expr(arg)
            self.asm.emit(encode_stp_sp_pre(0, 31))
        if sret_site is not None:
            # The block's own address, in the same scratch the constructor
            # frames use and at the offset the shared layout gave it.
            self._emit_frame_base(self._ret_frame_base + sret_site[1])
            self.asm.emit(encode_mov_zr_xn(0, 9))
            self.asm.emit(encode_stp_sp_pre(0, 31))
        # Arguments with NO register home — a variadic callee's positional tail
        # and any keyword a `**kwargs` swallowed — are evaluated HERE, after
        # every fixed argument and before the registers are loaded, because
        # CPython evaluates EVERY argument expression and their side effects are
        # observable even though the callee cannot read the values (a body that
        # reads the variadic parameter is refused earlier). Dropping them
        # silently built `def f(x, *rest): return x` called as `f(1, g())` into
        # an image that never ran `g`. Every fixed argument is already on the
        # stack here, so a dropped expression that itself calls cannot disturb
        # one. `*`/`**` markers are unwrapped exactly as `side_effects` above
        # does.
        for _d in dropped:
            if isinstance(_d, F.UnaryOp) and _d.op in ("*", "**"):
                self._emit_expr(_d.operand)
            else:
                self._emit_expr(_d)
        for i in range(min(nargs, _ABI_ARG_REGS) - 1, -1, -1):
            self.asm.emit(encode_ldp_sp_post(0, 31))
            if i != 0:
                self.asm.emit(encode_mov_zr_xn(i, 0))
        if through_value:
            # The callee's own slot, last off the stack and into X16 — one
            # `LDP` pair whose high half is the X17 the push left, so nothing
            # else has to move it.  It is popped HERE and not before the
            # arguments because the pop loop above is a fixed count and this
            # slot is underneath it.
            self.asm.emit(encode_ldp_sp_post(16, 17))
        if is_extern:
            # A linked library's export spelling wins over the bare name, so
            # the BL, the GOT slot and the bind stream all name the symbol the
            # library actually defines.
            symbol = self._extern_symbol(name)
            # A VARIADIC callee whose arguments overflow the registers is
            # refused rather than guessed at, and the gate is
            # `variadic_named_args` and NOT `is_extern`: an ordinary dylib
            # export — `struct.mojo`'s own `pack`, which is what this whole
            # change is for — has a normal C signature, and the stack slots
            # above are exactly where its ninth argument belongs. What is
            # refused is the one case where two conventions land on one SP:
            # `_emit_variadic_area` lays a variadic tail out at `[SP + 8i]` as
            # it stands at the call, which is where the outgoing stack
            # arguments now are, and nothing states an order between them.
            # Nothing in this corpus needs it — every `printf` in the tree is
            # under the register count — and emitting a layout that has not
            # been measured is what this backend's refusal discipline exists to
            # prevent. `M.VARIADIC_SLOTS` already bounds the `...` tail.
            if n_stack and M.variadic_named_args(symbol) is not None:
                raise CodegenError(
                    f"call {name}(): {nargs} arguments puts "
                    f"{n_stack} of them past the {_ABI_ARG_REGS} "
                    f"argument registers, and {name} is a VARIADIC C entry "
                    f"point, whose unnamed arguments this path lays out in a "
                    f"separate stack area — two conventions on one SP with no "
                    f"order stated between them. Pass fewer arguments, or wrap "
                    f"the call in a function of this module that takes the "
                    f"values as parameters")
            area = self._emit_variadic_area(symbol, len(args))
            self.asm.emit_extern_bl(symbol)
            if area:
                self.asm.emit(encode_add_xd_xn_imm(31, 31, area))
        elif through_value:
            # Check if the callee is a closure or a raw function pointer
            callee_kind = self._vkinds.kind_of(e.func)
            if M.is_closure_kind(callee_kind):
                # Closure call: closure struct is [code_ptr, env_ptr]
                # X16 holds the closure pointer (popped from stack)
                # Load env_ptr = [X16 + 8] FIRST (before overwriting X16)
                self.asm.emit(encode_ldr_xt_xn_imm(17, 16, 8))
                # Load code_ptr = [X16]
                self.asm.emit(encode_ldr_xt_xn_imm(16, 16, 0))
                # Check if env_ptr is 0 (non-capturing function reference)
                self.asm.emit(encode_cmp_xn_imm(17, 0))
                # If env_ptr != 0, we need to pass it as first argument (X0)
                # The lifted lambda expects (__env, arg1, arg2, ...) where __env
                # is the captured environment. The call site passes the closure
                # pointer in X0 and the actual arguments in X1, X2, ... We need
                # to replace X0 with env_ptr and keep X1-X7 as the actual args.
                # Use a label for the non-capturing case
                self._if_counter += 1
                non_capturing_label = f"non_capturing_{self._if_counter}"
                # CBZ X17, non_capturing_label - if env_ptr == 0, skip capturing code
                self.asm.emit(encode_cbz_xn(0, 17))
                self.asm.emit_label_rel(non_capturing_label, here_offset=-4)
                # Capturing closure: env_ptr in X17, code_ptr in X16
                # Replace X0 (closure pointer) with env_ptr; keep X1-X7 as-is
                self.asm.emit(encode_mov_zr_xn(0, 17))
                # Call the function
                self.asm.emit(encode_blr_xn(16))
                # Branch past the non-capturing case
                self._if_counter += 1
                after_capturing_label = f"after_capturing_{self._if_counter}"
                self.asm.emit(encode_b(0))
                self.asm.emit_label_rel(after_capturing_label, here_offset=-4)
                # Non-capturing label (reached by CBZ when env_ptr == 0)
                self.asm.label(non_capturing_label)
                # Non-capturing: just call code_ptr directly (args already in X0-X7)
                self.asm.emit(encode_blr_xn(16))
                self.asm.label(after_capturing_label)
            elif M.is_function_ptr_kind(callee_kind):
                # Raw function pointer: X16 already holds the code address
                # Just call it directly
                self.asm.emit(encode_blr_xn(16))
            else:
                # `BLR X16` — the branch-with-link through the word, and the one
                # instruction `encode_blr_xn` was defined for since before any
                # lowering called it.  Same frame discipline as the `BL` below it:
                # this backend puts nothing in X30 across a call (an argument
                # expression that itself calls runs BEFORE either of them), so the
                # link register needs no save for the indirect form either.
                self.asm.emit(encode_blr_xn(16))
        else:
            self.asm.emit(encode_bl(0))
            # The NAME a call reaches, not the label this image happens to keep
            # for it: `compile()` gives every definition its own entry label, and
            # `name` is the alias bound to the last of them after every body is
            # out. `resolve()` patches out of the alias, so a caller emitted
            # before the callee lands on the same address it always did.
            self.asm.emit_label_rel(self._entry_labels.get(name, name),
                                    here_offset=-4)
        if stack_bytes:
            _emit_add_imm(self.asm, 31, 31, stack_bytes)
        if blob_site is not None and not is_extern:
            # `and not is_extern` is the table's own scope stated as a guard: a
            # name in `_image_returns_container_bytes` is a function of THIS
            # image with a blob it reserved itself, and an `is_extern` call under
            # the same spelling branches into a LINKED LIBRARY, whose result
            # this table says nothing about. Copying from it would read whatever
            # the library returned as a frame address.
            # The callee handed back a blob in a block of ITS OWN scratch, and
            # that scratch died with it: the values read back after this
            # function's next call are whatever that call left there (measured,
            # both architectures, two different wrong answers — see
            # `model.returned_container_blob_bytes`).  So the block is copied into
            # THIS function's scratch HERE, immediately after the call and before
            # anything else runs, and the call's value becomes the copy's
            # address.  Immediately is the whole of the soundness argument: the
            # callee's frame is still intact at this point, so the bytes copied
            # are the callee's own.
            self._emit_returned_blob_copy(blob_site[0],
                                          self._ret_blob_base + blob_site[1])
        if ext_return is not None:
            self._emit_extern_return(ext_return)
        elif is_extern:
            # A BARE call to a C symbol: no `external_call` bracket means no
            # DECLARED return type, and a declared type is where
            # `external_call_return_kind` reads the ABI rule from. The rule does
            # not go away for want of a declaration — it is the C library's
            # prototype that says how wide the answer is, and
            # `model.BARE_C_RETURN_KINDS` is that prototype for every C symbol
            # this tree calls bare.
            #
            # **…and where there is NO prototype, that is a REFUSAL rather than
            # a pass-through.** `refuse_unprototyped_bare_c_call` is asked here,
            # over the SAME six arguments `bare_c_return_kind` is asked with, so
            # the export exception that keeps a call into another host module
            # out of this rule is the one resolution rather than two. It fires
            # only for a name the target's C library DEFINES: `strcasecmp` built,
            # ran and answered 4294967295 where C answers -1, and `a < 0`
            # answered `no`, on both architectures and byte-identical — a wrong
            # boolean out of a word the ABI leaves unspecified. `None` from
            # `bare_c_return_kind` below is then only reached for a callee this
            # tree owns (a linked library's export, or a name the C library does
            # not define, which the bind audit reports by its own name).
            refusal = M.refuse_unprototyped_bare_c_call(
                name, self._dylib_by_name, self._dylib_by_module,
                self._dylib_forwarded, self._import_aliases, self._dylib_syms)
            if refusal:
                raise CodegenError(refusal)
            self._emit_extern_return(M.bare_c_return_kind(
                name, self._dylib_by_name, self._dylib_by_module,
                self._dylib_forwarded, self._import_aliases, self._dylib_syms))

    def _emit_extern_return(self, kind) -> None:
        """Put the return register into the shape the DECLARED return type says.

        The ABI puts the low `bits` of a narrow integer return in X0 and leaves
        the rest unspecified, and a W-register write zero-extends on AArch64, so
        the value that actually arrives is zero-extended.  `Int32` and `c_int`
        are signed and the source means the sign-extended value:
        `zero_extend(0xFFFFFFFF)` is 4294967295, not -1.  So this is the
        conversion, not tidying, and `model.py`'s section on the construct is
        where the reasoning and the measurement live.

        A pointer (`getenv` declares `_CPointer[UInt8, …]`), a 64-bit integer
        and a string are already the whole register, so they need no
        instruction, and `NoneType` returns nothing at all.  The width
        normalization itself is `_emit_extend` — the same one an `Int32(x)`
        conversion uses, so there is one implementation of "make this word
        this width" per architecture rather than two.

        `None` is the fourth caller, and it means the same as `WORD`: the
        callee's return width is not established anywhere, so the register is
        handed on as it arrived.  `external_call_return_kind` cannot answer
        `None` (a declared type it does not know is refused, not passed
        through), so only the BARE-C-call path reaches this line with one."""
        if kind is None or kind == M.EXTERN_RETURN_VOID \
                or kind == M.EXTERN_RETURN_WORD:
            return
        width, signed = kind
        self._emit_extend(0, 0, IntType(width, signed))


    # ── Comprehension / slice / div-shift / compare-chain ──────────

    def _compr_cap(self, expr: F.Comprehension) -> int:
        """Upper bound on result element (or pair) count for frame reserve.

        Single-generator over a list/tuple literal uses its length; nested
        generators multiply. Unknown iterables fall back to a frame-safe
        default (runtime append still bounds-checks).

        **A LITERAL's length is `model.list_literal_reserved_slots`, not
        `len(elements)`, and the difference is a program that used to exit 1.**
        A generator's iterable is evaluated inside the comprehension's own
        reservation, so a `[*a]` literal builds its blob by APPENDING and
        contributes up to `dynamic_splat_capacity` elements — while
        `len([*a].elements)` is the one `*` written in it. `[v * 10 for v in
        [*a]]` therefore reserved a ONE-element result, `[*a]` appended three,
        and the second append hit the capacity guard: no output, exit 1, on
        every array size. The rule is the same one
        `list_literal_reserved_slots` states for the append path ("what it
        occupies is the cap it reserved, not the number of `*` operands
        written in it"), asked of the same shared function x86-64's `_compr_cap`
        reaches through `_blob_est`, so the two backends now size one
        comprehension's reservation identically.

        Nothing here is a WIDENING of a cap: the number is what the iterable
        can actually produce, stated in the units the reservation is in. The
        frame budget is one sequential ledger (`_list_cursor` against
        `_blob_cap`, every `_reserve_blob` a step along it), so the two
        reservations are added whether or not this function counts the second
        one — and a pair that does not fit is `_reserve_blob`'s refusal, not a
        write past the blob."""
        gens = expr.generators or []
        if not gens:
            return 0

        def _lit(v):
            if isinstance(v, F.IntLiteral):
                return v.value
            if isinstance(v, F.UnaryOp) and v.op == "-" \
                    and isinstance(v.operand, F.IntLiteral):
                return -v.operand.value
            return None

        n = 1
        for g in gens:
            it = g.iterable
            if isinstance(it, (F.ListExpr, F.TupleExpr, F.SetExpr)):
                m = M.list_literal_reserved_slots(it)
            elif isinstance(it, F.CallExpr) and isinstance(it.func, F.IdentExpr) \
                    and it.func.name == "range" and it.args:
                if len(it.args) == 1:
                    a0 = _lit(it.args[0])
                    m = max(0, a0) if a0 is not None else 64
                elif len(it.args) >= 2:
                    a0, a1 = _lit(it.args[0]), _lit(it.args[1])
                    if a0 is not None and a1 is not None:
                        m = max(0, a1 - a0)
                    else:
                        m = 64
                else:
                    m = 64
            else:
                m = 64
            n *= m
            if n > 256:
                return 256
        return max(1, n)

    def _reserve_blob(self, nbytes: int, what: str) -> int:
        if nbytes % 8:
            nbytes += 8 - (nbytes % 8)
        if self._list_cursor + nbytes > self._blob_cap:
            raise CodegenError(
                f"{what} exceeds the formal frame "
                f"({self._list_cursor + nbytes} > {self._blob_cap} bytes)")
        offset = self._list_cursor
        self._list_cursor += nbytes
        return offset

    def _refuse_an_element_blob(self, element, cap: int, bytes_: int) -> None:
        """Refuse a comprehension whose ELEMENT allocated a frame blob.

        Asked with the delta the caller measured across the element's own
        emission, and raised only when it is non-zero — so the question is
        "did this element allocate", which the ledger answers, rather than a
        predicate over node types that would be a second list of `_reserve_blob`'s
        callers to keep in step. The x86-64 backend asks the same question of its
        own ledger in its own leaf; the MESSAGE is `model`'s, so the two
        architectures cannot refuse this differently.
        """
        if not bytes_ or cap <= 1:
            return
        raise CodegenError(M.comprehension_element_blob_refusal(
            f"a comprehension in {self.func_name or '<module>'}", element,
            cap, bytes_))

    def _emit_relocated_list_base(self, res_offset: int, array_off: int,
                                  slot_size: int) -> None:
        """X9 = slot i of the element array, where i is the result's count.

        The relocation twin of `_emit_list_base` for a container literal the
        comprehension element position builds: the slot is
        `array_off + i * slot_size` and i is the result blob's count word —
        the number of elements appended so far — read from `res_offset`,
        because the element is built before the append that increments it.
        The count is read into X10, which the caller's count store
        overwrites, and the slot size into X11, so the sequence clobbers
        only X10 and X11 besides X9 itself. x86-64's twin is
        `_emit_relocated_blob_base` over the same arithmetic.
        """
        self._emit_list_base(res_offset)
        self.asm.emit(encode_ldr_xt_xn_imm(10, 9, 0))
        self._emit_list_base(array_off)
        self._emit_mov_imm("X11", slot_size)
        self.asm.emit(encode_mul_xd_xn_xm(11, 10, 11))
        self.asm.emit(encode_add_xd_xn_xm(9, 9, 11))

    def _materialize_compr_element(self, element, res_offset: int, cap: int,
                                   before: int) -> None:
        """Give the element its OWN container per iteration, or refuse.

        X0 on entry holds the element's blob (the scratch the element site
        reserved), and on exit holds the per-iteration copy that
        `_compr_append_elem` appends. The four outcomes:

          * an element `M.comprehension_element_is_flat_container` accepts — a
            container literal with no nested container in it, a `+` over two of
            those, a call that handed a container back, or a nested
            comprehension whose produced values are words — gets a `cap`-slot
            array beside its scratch, and iteration `i`'s copy lands at slot `i`
            — `i` is the result blob's count word, which is the number of
            elements appended so far, so the append that follows stores the copy
            and not the scratch. The copy is `memcpy`, which returns the
            destination in X0 for free.
          * an element `M.comprehension_element_is_relocatable` accepts — a
            container literal that holds containers of its own — was built by
            its own emission in the per-iteration slot it owns (see
            `_emit_relocated_list_base`), so X0 is already the per-iteration
            storage and nothing here moves.
          * anything else that allocated keeps `_refuse_an_element_blob`, whose
            message names the construct and the explicit-loop remedy.

        `before` is `_list_cursor` as the element's emission began, so
        `bytes_ = _list_cursor - before` is the element's own footprint — the
        ledger delta the refusal is asked of, measured BEFORE the array below
        steps the same ledger.

        **The span is the ledger delta PLUS a block the ledger never moved
        over**, which is the shape that made `[mk(y) for y in ys]` answer 90 where
        CPython answers 60: a container a CALL handed back is copied into this
        function's own scratch by `container_returned_blob_sites`, and that table
        parks its blocks ABOVE the blob region precisely so they do not collide
        with the ledger — so one block is rewritten per iteration exactly as a
        display is, the ledger does not move, and a span read off the ledger
        alone was zero and the element aliased. The block's own size is the size
        of the copy, because that is the blob X0 points at.
        """
        bytes_ = self._list_cursor - before
        ret = self._ret_blob_sites.get(id(element))
        if ret is not None:
            bytes_ += ret[0]
        if not bytes_ or cap <= 1:
            return
        if M.comprehension_element_is_flat_container(element):
            # A flat CONCAT's result is reserved AFTER its two operands, so the
            # span is bigger than the blob X0 points at and copying `bytes_`
            # bytes from it would read past the result into whatever the next
            # reservation placed there. `_emit_list_concat` is the one place that
            # reserved it and it recorded the size there.
            blob_size = (self._last_concat_result_bytes
                         if isinstance(element, F.BinaryOp) else bytes_)
        elif M.comprehension_result_is_flat(element) \
                and self._last_compr_result_size > 0:
            blob_size = self._last_compr_result_size
        elif M.comprehension_element_is_relocatable(element):
            # A container literal that holds containers of its own (a list of
            # lists among them): each such container reserved its OWN
            # per-iteration array at the element's own site (see
            # `_emit_relocated_list_base`), and the element's emission left X0
            # on the slot this iteration owns, so the append appends it as-is
            # and nothing here moves.
            return
        else:
            raise CodegenError(M.comprehension_element_blob_refusal(
                f"a comprehension in {self.func_name or '<module>'}", element,
                cap, bytes_))
        array_off = self._reserve_blob(cap * blob_size,
                                       "comprehension element array")
        # count = result element count so far (= this iteration's ordinal).
        self._emit_list_base(res_offset)
        self.asm.emit(encode_ldr_xt_xn_imm(10, 9, 0))
        # dest = array_base + count * blob_size
        self._emit_list_base(array_off)
        self._emit_mov_imm("X11", blob_size)
        self.asm.emit(encode_mul_xd_xn_xm(11, 10, 11))
        self.asm.emit(encode_add_xd_xn_xm(11, 9, 11))
        # memcpy(dest, src, blob_size): X0=dest, X1=src, X2=n.
        self.asm.emit(encode_mov_zr_xn(1, 0))       # X1 = scratch (source)
        self.asm.emit(encode_mov_zr_xn(0, 11))      # X0 = destination
        self._emit_mov_imm("X2", blob_size)
        self._emit_extern_call("memcpy", 3)         # returns dest in X0

    # ── how many times the code being emitted runs ────────────────────
    #
    # A blob's reservation is made ONCE per site, so a site inside a loop has
    # to reserve for the LAST iteration rather than the first. Four questions,
    # and `model.blob_loop_growth` is the arithmetic that turns their answers
    # into a number; x86-64's four are the same four, reading the same model
    # functions, so the two machines cannot size — or refuse — a loop-carried
    # container differently.

    def _blob_loop_push(self, trips, body) -> None:
        """Enter a loop body whose iteration count is bounded by `trips`.

        `None` means "no compile-time bound" (`while`, or a `for … in` over
        something whose length is not a number here) and is NOT the same answer
        as `0` — `model.blob_loop_growth`'s arithmetic multiplies by it and an
        empty range really does run no times, so the two answers cannot be
        collapsed. The table snapshot is what makes `entry` in
        `_blob_site_growth` the length an operand had when the loop started,
        rather than whatever a previous iteration left in it."""
        self._blob_loop_stack.append(
            (trips, dict(self._blob_var_est), M.stmt_bound_names(body)))

    def _blob_loop_pop(self) -> None:
        self._blob_loop_stack.pop()

    def _stmt_loop_trips(self, stmt):
        """`model.walk_stmt_trips`'s reader for one loop statement's header.

        A `while` has no compile-time iteration count and says so. A `for` over
        `range(...)` is a count of literals; a `for … in` over a container is
        that container's own length. A `comptime for` is folded and unrolled
        when its iterable is compile-time-known, so it runs once per value, and
        otherwise it lowers as the ordinary runtime loop."""
        if isinstance(stmt, F.WhileStmt):
            return None
        if isinstance(stmt, F.ComptimeForStmt):
            vals = self._comptime_iterable(stmt.iterable)
            return None if vals is None else max(1, len(vals))
        if isinstance(stmt, F.ForStmt):
            rargs = _range_args(stmt.iterable)
            if rargs is None:
                return self._blob_iter_trip_bound(stmt.iterable)
            return self._blob_range_trip_bound(rargs)
        return 1

    def _blob_range_trip_bound(self, rargs):
        """`model.loop_trip_count` over a `range()` header, or None.

        `_range_info` is what normalises the one-, two- and three-argument
        spellings, so the trip count is read off the same three expressions the
        loop's own head test uses rather than off the argument list."""
        start, stop, step = self._range_info(rargs)
        return M.loop_trip_count(self._static_int(start),
                                 self._static_int(stop),
                                 self._static_int(step))

    def _blob_iter_trip_bound(self, iterable):
        """How many values `for … in iterable` can yield, or None.

        A container's own estimate is the bound, which is what makes
        `for x in [1, 2, 3]` exact. `enumerate(x)`/`reversed(x)`/`sorted(x)`
        yield as many as their argument and `zip(a, b)` as many as its
        LONGEST argument, so those read through rather than take the fallback.
        Everything else — `while`, a generator, an object with `__iter__` — has
        no length here and answers None."""
        e = iterable
        if isinstance(e, F.CallExpr) and isinstance(e.func, F.IdentExpr):
            name = e.func.name
            if name in ("enumerate", "reversed", "sorted", "list", "set"):
                if not e.args:
                    return None
                return self._blob_iter_trip_bound(e.args[0])
            if name == "zip":
                bounds = [self._blob_iter_trip_bound(a) for a in e.args]
                return None if any(b is None for b in bounds) else max(bounds)
            return None
        if self._is_container_expr(e) or isinstance(e, (F.SliceExpr,
                                                         F.Comprehension)):
            return self._blob_est(e)
        return None

    def _blob_est_at_entry(self, e) -> int:
        """`_blob_est(e)` as it stood on entry to the innermost open loop."""
        if not self._blob_loop_stack:
            return self._blob_est(e)
        table = self._blob_loop_stack[-1][1]
        if isinstance(e, F.IdentExpr):
            return table.get(e.name, M.BLOB_ESTIMATE_FALLBACK)
        return self._blob_est(e, exact=True)

    def _blob_site_growth(self, legacy, exact, *operands) -> int:
        """Elements to reserve for a blob-producing SITE inside a loop.

        Two numbers come in and the LARGER goes out, which is what makes this
        change unable to shrink a reservation:

        * `legacy` is what this site reserved before any of it existed —
          `model.BLOB_ESTIMATE_FALLBACK` words for any operand whose length
          this path does not know, which is every bare name. Keeping it as a
          floor is what stops a newly-tracked estimate from turning a program
          that builds into one that hits its run-time guard;
        * `exact` is the same sum with the estimate each binding recorded, and
          it is what the loop arithmetic needs, because "one more element per
          iteration" is only a statement about a number that knows how long the
          operands are.

        `operands` are the expressions both numbers came from, and they carry
        the two things the numbers alone do not: which names the site READS (a
        site whose operands the loop never rebinds produces the same blob every
        time, so `legacy` is the whole reservation) and how long those operands
        were on entry (the growth is per iteration, so `entry` is not
        multiplied).

        A loop whose iteration count is NOT a compile-time number contributes
        no multiplier, which is exactly what the site reserved before. That is
        deliberate: `while` and `for i in range(n)` have no bound to multiply
        by, and the two available answers are a guess (what this used to be, on
        both machines) and a refusal. A refusal here would take away programs
        that build and answer today — `for i in range(n): s.append(x)` is the
        commonest way real code builds a list — to fix a case a message would
        not have fixed anyway. So the multiplier is applied where there is one,
        and the run-time guard keeps answering for the rest, which is what it
        is for."""
        if not self._blob_loop_stack:
            return max(1, legacy)
        reads = set()
        for e in operands:
            reads |= M.blob_names_read(e)
        if not any(reads & bound
                   for _t, _tab, bound in self._blob_loop_stack):
            return max(1, legacy)
        trips = 1
        for t, _tab, _bound in self._blob_loop_stack:
            if t is None:
                return max(1, legacy)
            trips *= t
        entry = max([self._blob_est_at_entry(e) for e in operands] or [0])
        return max(max(1, legacy),
                   M.blob_loop_growth(entry, exact, trips))

    def _emit_comprehension(self, expr: F.Comprehension) -> None:
        """Lower list/set/dict/generator comprehensions to stack blobs.

        Result layout matches `_emit_list` / `_emit_dict`. Generator loops
        use `_ci{d}`/`_cb{d}` temps (allocated by `_collect_var_names`).
        `kind == 'generator'` lowers like a list (same as the interpreter).
        Dict comps store KEY in `.element` and VALUE in `.value`."""
        kind = expr.kind
        is_dict = (kind == "dict")
        gens = expr.generators or []
        if not gens:
            nbytes = 16 if is_dict else 8
            offset = self._reserve_blob(nbytes, "comprehension")
            self._emit_list_base(offset)
            self._emit_mov_imm("X10", 0)
            self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return

        cap = self._compr_cap(expr)
        elem_size = 16 if is_dict else 8
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "comprehension exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        max_cap = (avail - 8) // elem_size
        if cap > max_cap:
            cap = max_cap
        if cap < 0:
            cap = 0
        nbytes = (8 + 16 * cap) if is_dict else (8 + 8 * cap)
        offset = self._reserve_blob(nbytes, "comprehension")
        self._emit_list_base(offset)
        self._emit_mov_imm("X10", 0)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))

        d0 = self._compr_depth
        self._compr_depth = d0 + len(gens)
        # `_container_ctx` is AMBIENT — it is read by `_emit_binop` at whatever
        # depth it finds itself — so a comprehension reached from a container
        # position (a for-iterable, a membership RHS, a parent generator's
        # iterable) inherited that position and lowered its OWN body with it:
        # `[x + 1 for x in [10, 20]]` inside `for y in …` took the concat path,
        # copied an integer as a blob and faulted on both architectures. A
        # comprehension's body is not a container position — inside one, `+` is
        # arithmetic, and the operands decide on their own (`_is_container_expr`
        # on a list literal, a name in `_blob_vars`). So the body is emitted
        # outside it and each generator's ITERABLE re-establishes it below.
        saved_ctx = self._container_ctx
        self._container_ctx = 0
        try:
            self._emit_compr_gen(expr, 0, offset, is_dict, cap, d0)
        finally:
            self._container_ctx = saved_ctx
            self._compr_depth = d0

        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))



    def _take_element_copy(self, node, region):
        """`(src offset, nbytes, dst region base, dst stride)` for the append,
        or None when this element needs no storage of its own.

        `region` is `_compr_element_blob`'s answer and the RECORD is what the
        element's own emission left behind, so a blob the prediction did not see
        is a refusal rather than a silent aliasing bug: `blob_bytes_reserved` and
        the emitters that call `self._materialised[...]` are two readers of one
        layout, and a program that disagrees between them must not get a wrong
        answer."""
        made = self._materialised.pop(id(node), None)
        if made is None:
            return None
        if region is None:
            raise CodegenError(M.comprehension_element_not_sized(
                M.spelled(node)))
        return (made[0], made[1], region[0], region[1])

    def _emit_compr_gen(self, expr: F.Comprehension, gi: int,
                        res_offset: int, is_dict: bool, cap: int,
                        d0: int) -> None:
        """Recursive generator walk: gen[gi] … gen[-1], then append element.

        THE SCOPE STACK IS PUSHED AFTER THE TARGET STORE, and that placement is
        Python's rule rather than a convenience: generator `gi`'s own ITERABLE is
        evaluated in the scope of generators `0 … gi-1`, and the parent frame has
        already pushed exactly that and has not popped it (the pop is in this
        frame's `finally`, below the recursion). So the iterable above reads the
        enclosing scope, and everything from the target store down — the
        conditions, the element, the key, and every nested comprehension inside
        them — reads this generator's own scope as well.
        """
        gens = expr.generators
        if gi >= len(gens):
            # The ELEMENT's own footprint, measured on the ledger this emitter
            # already keeps. A container's blob is reserved by the `_reserve_blob`
            # family through `_list_cursor`, so a non-zero delta across the
            # element's emission IS "this element allocated something", with no
            # list of allocating constructs to keep in step with them — and the
            # comprehension runs that same element `cap` times, so one blob is
            # every iteration's blob and each one overwrites the last.
            # `model.comprehension_element_blob_refusal` has the measurement;
            # the x86-64 backend's leaf is the same two lines.
            _before = self._list_cursor
            if is_dict:
                self._emit_expr(expr.element)  # KEY -> X0
                # Save the KEY ALONE. Saving X0 and X1 together and popping
                # both looked right and was not: the value is evaluated into
                # X0, so the pop that restored the key also overwrote the
                # value, and X1 was left holding whatever the loop had last
                # put there. Every dict comprehension therefore stored a
                # stale value — `{i: 100 + i for i in range(3)}` had the right
                # keys and len, and a wrong value behind each one.
                self.asm.emit(encode_stp_sp_pre(0, 31))
                self._emit_expr(expr.value)      # VALUE -> X0
                self.asm.emit(encode_mov_zr_xn(1, 0))   # X1 = value
                self.asm.emit(encode_ldp_sp_post(0, 31))  # X0 = key
                self._refuse_an_element_blob(expr.element, cap,
                                             self._list_cursor - _before)
                self._compr_append_pair(res_offset, cap)
            else:
                # An element the relocation accepts builds each container it
                # opens in the slot its own iteration owns (see
                # `_emit_relocated_list_base`): the context tells the literal
                # emitters that this element is that shape, and the decision
                # is `model.comprehension_element_is_relocatable`'s so both
                # backends relocate the same elements.
                is_set = expr.kind == "set"
                if is_set:
                    self._require_set_comprehension_element(expr.element)
                reloc = (cap > 1 and not is_set
                         and M.comprehension_element_is_relocatable(
                             expr.element))
                if reloc:
                    self._compr_reloc.append((res_offset, cap))
                try:
                    self._emit_expr(expr.element)
                finally:
                    if reloc:
                        self._compr_reloc.pop()
                self._materialize_compr_element(
                    expr.element, res_offset, cap, _before)
                self._compr_append_elem(res_offset, cap, distinct=is_set)
            return

        gen = gens[gi]
        di = d0 + gi
        ci_name, cb_name = f"_ci{di}", f"_cb{di}"
        ci_reg = self._var_regs.get(ci_name)
        cb_reg = self._var_regs.get(cb_name)

        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        start_label = f"{fn}_cg{wid}_start"
        step_label = f"{fn}_cg{wid}_step"
        false_label = f"{fn}_cg{wid}_false"
        end_label = f"{fn}_cg{wid}_end"

        # Same walk as a for-in, so the same operand it refuses: a `char *`
        # has no count word at offset 0, and one here is read as a count of
        # its own first bytes (measured: SIGBUS walking past the string).
        self._refuse_string_iteration("a comprehension iterable",
                                      gen.iterable)
        # Container ctx for the ITERABLE alone, so a BinaryOp `+` there means
        # list concat: `[x for x in a + b]` is a walk of the concatenation, and
        # without this it took the ALU path and looped forever. The elevation is
        # bounded to this expression because it is ambient — a nested
        # comprehension's body is not a container position (see
        # `_emit_comprehension`). The x86-64 backend's twin.
        self._container_ctx += 1
        try:
            self._emit_expr(gen.iterable)
        finally:
            self._container_ctx -= 1
        self._store_var(cb_name, 0)
        self.asm.emit(encode_movz_wd_imm(0, 0))
        self._store_var(ci_name, 0)

        self._loops.append({"start": start_label, "step": step_label,
                            "break": end_label,
                            "fin_depth": len(self._pending_finally)})
        try:
            self.asm.label(start_label)
            self._load_var(cb_name, 9)
            self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
            if ci_reg is not None:
                self.asm.emit(encode_cmp_xn_xm(ci_reg, 1))
            else:
                self._load_var(ci_name, 0)
                self.asm.emit(encode_cmp_xn_xm(0, 1))
            self.asm.emit(encode_cset_xd_cond(0, "lt"))
            self.asm.emit(encode_cbz_xn(0, 0))
            self.asm.emit_label_rel(false_label, here_offset=-4)

            # `LSL #4` on a dict pair blob and `LSL #3` on a list blob, which is
            # `M.walk_stride`'s decision and the same one `_emit_for_list` asks
            # for the same walk — a comprehension generator binds ONE thing per
            # COUNT, so a dict yields its KEYS and at the element stride it read
            # `k0, v0, k1`: `[k for k in {10: 1, 20: 2, 30: 3}]` built
            # `[10, 1, 20]` and exited 0, and `len` of it agreed with CPython
            # because three PAIRS and three WORDS are the same number — which is
            # why measuring the count could not see it. x86-64's `_emit_compr_gen`
            # is the twin of this line.
            lsl = (encode_add_xd_xn_xm_lsl4
                   if M.walk_stride(self._is_dict_subscript(gen.iterable))
                   == M.PAIR_STRIDE
                   else encode_add_xd_xn_xm_lsl3)
            self.asm.emit(encode_add_xd_xn_imm(2, 9, 8))
            if ci_reg is not None:
                self.asm.emit(lsl(2, 2, ci_reg))
            else:
                self._load_var(ci_name, 0)
                self.asm.emit(lsl(2, 2, 0))
            self.asm.emit(encode_ldr_xt_xn_imm(0, 2, 0))

            # The SHAPE's leaves, for the same reason the `for` statement uses
            # them: `_lbn_target_names` strips a `*rest` leaf's star, so a
            # starred comprehension target would pass validation here and be
            # refused on x86-64.
            ttree = M.for_target_tree(gen.target) if isinstance(
                gen.target, str) else None
            leaves = M.for_target_leaves(ttree) if ttree is not None else []
            if not leaves or any(not n.isidentifier() for n in leaves):
                raise CodegenError(
                    f"comprehension target must be a plain name or tuple "
                    f"of plain names (got {gen.target!r})")
            if isinstance(ttree, list):
                self._emit_for_unpack(ttree, f"{fn}_cgu{wid}")
            else:
                self._store_var(leaves[0], 0)

            # From here down this generator's target is in scope: the
            # conditions, the element/key, and the recursion into the next
            # generator (whose own ITERABLE is evaluated one level up, which is
            # why the push is here and not at the top of the frame). See the
            # method's docstring.
            self._compr_scopes.append(
                self._vkinds.comprehension_generator_scopes(expr)[gi])
            try:
                for cond in gen.conditions or []:
                    if not self._emit_branch_unless(cond, step_label):
                        self._emit_truthy_word(cond)
                        self.asm.emit(encode_cmp_xn_imm(0, 0))
                        self._record_cond_branch()
                        self.asm.emit(encode_cbz_xn(0, 0))
                        self.asm.emit_label_rel(step_label, here_offset=-4)

                self._emit_compr_gen(expr, gi + 1, res_offset, is_dict, cap, d0)
            finally:
                self._compr_scopes.pop()

            self.asm.label(step_label)
            if ci_reg is not None:
                self.asm.emit(encode_add_xd_xn_imm(ci_reg, ci_reg, 1))
            else:
                self._load_var(ci_name, 0)
                self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))
                self._store_var(ci_name, 0)
            self._emit_b_to(start_label)

            self.asm.label(false_label)
            self.asm.label(end_label)
        finally:
            self._loops.pop()



    def _require_set_comprehension_element(self, el) -> None:
        """A set comprehension's element must be a word whose `==` is a word
        compare. Containers are refused (unhashable); the rest is the literal
        rule, except that a COMPUTED integer expression (`x % 2`, which the
        string-kind query cannot classify) is accepted: arithmetic yields an
        integer word, and the string-kind check still refuses a string."""
        if M.set_element_is_container(el):
            raise CodegenError(M.set_comprehension_element_refusal(M.spelled(el)))
        if isinstance(el, F.FloatLiteral):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "float"))
        if self._expr_str_kind(el) == "str" and not isinstance(el, F.StringLiteral):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "str"))

    def _compr_append_elem(self, res_offset: int, cap: int, *,
                           distinct: bool = False) -> None:
        """Append X0 to list result at res_offset; exit(1) past cap.

        `distinct=True` (a set comprehension) first scans the result so far
        (`_emit_set_contains`) and appends nothing when the word is there; the
        capacity is an upper bound on appends, so skipping is always safe."""
        self.asm.emit(encode_stp_sp_pre(0, 2))
        self._emit_list_base(res_offset)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
        self._while_counter += 1
        oob = f"{self.func_name}_cgoob{self._while_counter}"
        ok = f"{self.func_name}_cgok{self._while_counter}"
        dup = f"{self.func_name}_cgdup{self._while_counter}"
        if distinct:
            self._emit_set_contains(9, 1, 0, 3)
            self.asm.emit(encode_cbnz_xn(0, 3))
            self.asm.emit_label_rel(dup, here_offset=-4)
        self._emit_mov_imm("X2", cap)
        self.asm.emit(encode_cmp_xn_xm(1, 2))
        self.asm.emit(encode_cset_xd_cond(3, "cs"))
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(oob, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(4, 4, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
        self.asm.emit(encode_str_xt_xn_imm(0, 4, 0))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 9, 0))
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self._emit_b_to(ok)
        if distinct:
            self.asm.label(dup)          # already a member: unwind, store nothing
            self.asm.emit(encode_ldp_sp_post(0, 31))
            self._emit_b_to(ok)
        self.asm.label(oob)
        self._emit_exit(1)
        self.asm.label(ok)

    def _compr_append_pair(self, res_offset: int, cap: int) -> None:
        """Append (X0=key, X1=value) to dict result; exit(1) past cap."""
        # ONE 16-byte frame slot, with the key at [sp+0] and the value at
        # [sp+8], and both loads reading back exactly those offsets.
        #
        # This used to be two STP pairs — `stp x0, x1` then `stp x1, x31` —
        # which the comment above it read back as "the second stp lands lower,
        # so [sp+0] is the value and [sp+8] is the key". It does not: STP
        # Xrt1, Xrt2 stores Xrt1 at [SP] and Xrt2 at [SP+8], so after those
        # two pushes [sp+8] holds **X31**, a scratch register, and the key was
        # sitting unused at [sp+16]. Every dict comprehension therefore
        # stored a garbage key and the right value: the first pair read 0 out
        # of X31 by luck, so `{i: 100 + i for i in range(3)}[0]` was right and
        # [1] and [2] were a miss (exit 1). The value needed a second slot
        # only because the count load below clobbers X1; a plain STR into the
        # slot the STP already reserved is that, without moving the frame
        # twice or putting the key somewhere the loads cannot see.
        self.asm.emit(encode_stp_sp_pre(0, 31))            # key at [sp+0]
        self.asm.emit(encode_str_xt_xn_imm(1, 31, 8))     # value at [sp+8]
        self._emit_list_base(res_offset)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
        self._emit_mov_imm("X2", cap)
        self.asm.emit(encode_cmp_xn_xm(1, 2))
        self.asm.emit(encode_cset_xd_cond(3, "cs"))
        self._while_counter += 1
        oob = f"{self.func_name}_cpoob{self._while_counter}"
        ok = f"{self.func_name}_cpok{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(oob, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl4(4, 4, 1))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))   # [sp+0] = key
        self.asm.emit(encode_str_xt_xn_imm(0, 4, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 8))   # [sp+8] = value
        self.asm.emit(encode_str_xt_xn_imm(0, 4, 8))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 9, 0))
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self._emit_b_to(ok)
        self.asm.label(oob)
        self._emit_exit(1)
        self.asm.label(ok)

    def _emit_list_star(self, expr) -> None:
        """List literal containing `*iterable` splats — reserve, then append.

        Static list/tuple operands contribute their length; dynamic operands
        are spliced at runtime with a frame-safe cap. The cap is
        `M.dynamic_splat_capacity`'s and not a number written here, so this
        backend and the x86-64 one cannot reserve different amounts for one
        source — which would be a program that builds on one machine and dies
        of the append path's capacity guard on the other.
        """
        cap = M.dynamic_splat_capacity(expr.elements,
                                       M.literal_splat_operand_is_static)
        offset = self._reserve_blob(8 + 8 * cap, "list unpack")
        self._materialised[id(expr)] = (offset, 8 + 8 * cap)
        self._emit_list_base(offset)
        self._emit_mov_imm("X10", 0)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))

        for el in expr.elements:
            if isinstance(el, F.UnaryOp) and el.op == "*":
                op = el.operand
                if M.literal_splat_operand_is_static(op):
                    for sub in op.elements:
                        self._emit_expr(sub)
                        self._compr_append_elem(offset, cap)
                else:
                    self._emit_expr(op)
                    self._emit_star_splice(offset, cap,
                                           self._is_dict_subscript(op))
            else:
                self._emit_expr(el)
                self._compr_append_elem(offset, cap)

        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_star_splice(self, res_offset: int, cap: int,
                          is_dict: bool = False) -> None:
        """X0 = source blob; append every element into the result.

        `is_dict` is `M.walk_stride`'s question about the SOURCE and it decides
        the element address below, for the reason `_emit_compr_gen` asks the same
        question about a comprehension's iterable: a splice binds ONE thing per
        COUNT, and a dict's COUNT is a PAIR, so `[*d]` at the element stride read
        `k0, v0, k1` and built a list of keys and values — `[10, 1, 20]` where
        CPython builds `[10, 20, 30]`, exit 0. The default is `False` so a caller
        with no opinion gets the list stride, which is what every non-dict
        source wants.

        The source base, its count and the index live in X10/X11/X12 — NOT in
        X9/X3, which is what this used and was wrong twice over:

        * `_compr_append_elem` re-derives the RESULT base into X9 (`_emit_list_base`
          writes X9 and nothing else) and puts its capacity flag in X3, so a
          loop keeping the source in X9/X3 read the result blob's own elements
          from the second iteration on. The comment here used to claim "append
          uses X0-X4 and may push/pop, but does not touch X9/X3", which is
          false about X3 outright and about X9 one call deeper.
        * the exit test was inverted: `cset ge` sets the flag when the index has
          REACHED the count, and this branched to `done` when the flag was
          CLEAR — that is, exactly when the loop should run. So the body never
          ran and `[*xs]` built an EMPTY list: it exited 0, and `len` of the
          result was 0, and reading an element of it exited 1. Measured on
          `def main(): a = [1, 2]; b = [*a]; printf("%d", len(b))` → `0`.

        X10-X13 are caller-saved scratch this sequence and the append between
        them all touch nothing of, which is the property the old pair did not
        have; X5 was already the element address here and stays it.
        """
        self.asm.emit(encode_mov_zr_xn(10, 0))         # X10 = src base
        self.asm.emit(encode_ldr_xt_xn_imm(11, 10, 0))  # X11 = src count
        self.asm.emit(encode_movz_wd_imm(12, 0))       # X12 = i = 0
        self._while_counter += 1
        loop = f"{self.func_name}_spl{self._while_counter}"
        done = f"{self.func_name}_spd{self._while_counter}"
        self.asm.label(loop)
        self.asm.emit(encode_cmp_xn_xm(12, 11))
        self.asm.emit(encode_cset_xd_cond(13, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 13))
        self.asm.emit_label_rel(done, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(5, 10, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl4(5, 5, 12) if is_dict
                      else encode_add_xd_xn_xm_lsl3(5, 5, 12))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 5, 0))
        self._compr_append_elem(res_offset, cap)
        self.asm.emit(encode_add_xd_xn_imm(12, 12, 1))
        self._emit_b_to(loop)
        self.asm.label(done)

    def _emit_div_shift_pow(self, e: F.BinaryOp, op: str) -> None:
        """`/` `//` `%` `<<` `>>` `**` on the formal arm64 path.

        Division is UDIV/SDIV; on a SIGNED operand `//` and `%` then apply the
        FLOOR correction (`_emit_floor_correction`), because SDIV truncates
        toward zero and the language's `//` floors and `%` takes the sign of the
        divisor. Which of the three operators that is, is
        `model.division_floors` — one decision read by both backends, and the
        reason `/` keeps truncating here is stated there rather than as a
        `signed and op == "//"` in one backend and nothing in the other.
        Remainder is DIV then MSUB (n - (n/d)*d). Shifts use LSLV/LSRV/ASRV
        (immediate form when the RHS is a small literal), and an amount at or
        past the word's width SATURATES rather than being masked to a shift by
        zero — `model.shift_saturated_is_zero` is the rule and this is only its
        instruction selection. `**` unrolls a small literal exponent.

        The two decisions a shift makes are NOT the same decision, and only
        one of them promotes both operands: a shift's signedness comes from
        the thing being SHIFTED (`model.shift_signedness`), because the right
        operand is a count and a count's signedness says nothing about what to
        shift in. Division and remainder keep the promotion, where the two
        operands really do combine."""
        result_t = common_type(self._ttype(e.left), self._ttype(e.right))
        signed = cmp_signed(result_t)
        if op in ("/", "//", "%"):
            # `INT64_MIN // -1` is the one division whose answer does not fit,
            # and the two architectures do not even fail it the same way — see
            # `model.division_overflow_refusal`, which is the shared decision
            # and the shared message. Asked before anything is emitted because
            # it is decidable here: both operands fold.
            folded_left = M.fold_literal_expr(e.left)
            folded_right = M.fold_literal_expr(e.right)
            reason = M.division_overflow_refusal(
                folded_left, folded_right,
                op if op != "/" else "//", [e.left, e.right])
            if reason:
                raise CodegenError(reason)
            # A nonzero LITERAL divisor cannot be zero, so the divide-by-zero
            # test is dead code — and its taken arm is the exit, which begins
            # with a `bl fflush`, so emitting it put an unfollowable extern call
            # in the image and stopped the universal theorem generating at all.
            # `model.division_needs_zero_guard` is the shared decision, asked by
            # both backends for the reason `division_floors` gives above.
            needs_guard = M.division_needs_zero_guard(folded_right)
            # `model.int_overflow_traps`'s run-time half for `//`, the shape
            # the `+`/`-`/`*` ALU arm landed for (2026-11-02): the build-time
            # half is `division_overflow_refusal` above, and when THAT has just
            # decided the pair the plain `SDIV` below stays the byte-identical
            # emission — a folded case never carries the check. The run-time
            # half fires when the build cannot decide, and it is a PRE-check
            # rather than the flag the `+`/`-` arm reads, measured on this
            # machine rather than assumed: `SDIV` leaves V CLEAR on the
            # overflowing pair (the architecture defines the result as the
            # dividend, and the flags left are the SAME ones `INT64_MIN, 1`
            # leaves, so no flag a post-check could read names the case) and
            # x86-64's `IDIV` raises `#DE` before any flag exists at all, so
            # the one check BOTH backends emit is the sentinel over the two
            # operands, in the trap rather than in a wider word. `model.
            # division_needs_overflow_precheck` adds the sentinel's deadness —
            # the taken arm is the trap's own `bl fflush`, the same cost the
            # zero guard above refuses to pay for a divisor that cannot be
            # zero, and a `// 4` image carrying a dead sentinel re-puts the
            # universal theorem behind the two-calls rule.
            checked = (M.int_overflow_traps(op, result_t)
                       and M.division_needs_overflow_precheck(
                           folded_left, folded_right))
            self._if_counter += 1
            cid = self._if_counter
            fn = self.func_name
            div0_label = f"{fn}_dv{cid}_z"
            ok_label = f"{fn}_dv{cid}_ok"
            self._emit_expr(e.left)
            self.asm.emit(encode_stp_sp_pre(0, 2))
            self._emit_expr_to(e.right, "X1")
            self.asm.emit(encode_ldp_sp_post(0, 2))
            if needs_guard:
                self.asm.emit(encode_cmp_xn_imm(1, 0))
                self.asm.emit(encode_cbz_xn(0, 1))
                self.asm.emit_label_rel(div0_label, here_offset=-4)
            if signed:
                if checked:
                    self._emit_div_overflow_precheck(op)
                self.asm.emit(encode_sdiv_xd_xn_xm(2, 0, 1))
            else:
                self.asm.emit(encode_udiv_xd_xn_xm(2, 0, 1))
            # The FLOOR correction reads X0, so it has to run while X0 still
            # holds the DIVIDEND: `_emit_floor_correction`'s first instruction
            # is the `MSUB` that recomputes the remainder `SDIV` did not leave,
            # and emitting that `MSUB`'s own answer into X0 first (as the `%`
            # arm below used to do) replaced the dividend with the remainder
            # and made the second `MSUB` compute `r - q*d` — `7 // -2` printed
            # `-3` where the source says `-4`, and `7 % 3` printed `-2`.  So
            # the correction is asked FIRST and each arm then finishes the
            # operator itself.  x86-64 needs none of this: `IDIV` leaves `r` in
            # RDX, so its correction reads the remainder where it is.
            if M.division_floors(op, signed):
                (self._emit_floor_remainder if op == "%"
                 else self._emit_floor_quotient)()
            elif op == "%":
                self.asm.emit(encode_msub_xd_xn_xm_xa(0, 2, 1, 0))
            else:
                self.asm.emit(encode_mov_zr_xn(0, 2))
            self._emit_trunc(common_type(self._ttype(e.left),
                                         self._ttype(e.right)))
            if needs_guard:
                self.asm.emit(encode_b(0))
                self.asm.emit_label_rel(ok_label, here_offset=-4)
                self.asm.label(div0_label)
                self._emit_exit(1)
                self.asm.label(ok_label)
            return

        if op in ("<<", ">>"):
            # `model.shift_overflow_refusal` is asked FIRST, before either the
            # immediate form's range test or the saturation arm, because it is
            # the one question about a shift whose answer is a NUMBER the source
            # wrote and this target cannot hold:
            #
            #   * `1 << 64` is 18446744073709551616 in CPython and the
            #     saturating arm below answered 0. `8 >> 64` IS 0 in CPython,
            #     so the refusal is `<<`-only — see `shift_saturated_is_zero`,
            #     whose `>>` row is right and whose `<<` row was a fabrication.
            #   * `1 << 63` does not saturate and still overflows, so the
            #     immediate form's `0..63` range test is not a safety test and
            #     cannot be one.
            #
            # Both are decidable when the AMOUNT is a literal and the BASE is
            # not, and precisely decidable when both are; the variable-base case
            # is the known limit that integer overflow at run time is still untrapped (deleted FORMAL doc).
            reason = M.shift_overflow_refusal(
                op, M.fold_literal_expr(e.right), M.fold_literal_expr(e.left),
                [e.left, e.right])
            if reason:
                raise CodegenError(reason)
            # The signedness that picks ASRV over LSRV is the LEFT operand's
            # own, not the promotion's. `result_t` above is still the answer to
            # "what width is the result", which is a different question and
            # does involve both operands; only the FILL depends on this one.
            # Without the split, `UInt64 >> Int` chose signedness from the
            # unannotated (hence signed) shift AMOUNT and computed
            # 0xFFFFFFFFFFFFFFFF >> 4 as 0xFFFFFFFFFFFFFFFF.
            signed = cmp_signed(M.shift_signedness(self._ttype(e.left)))
            imm_r = e.right
            if isinstance(imm_r, F.IntLiteral) and 0 <= imm_r.value <= 63:
                self._emit_expr(e.left)
                if op == "<<":
                    self.asm.emit(encode_lsl_xd_xn_imm(0, 0, imm_r.value))
                elif signed:
                    self.asm.emit(encode_asr_xd_xn_imm(0, 0, imm_r.value))
                else:
                    self.asm.emit(encode_lsr_xd_xn_imm(0, 0, imm_r.value))
                self._emit_trunc(result_t)
                return
            # A literal amount at or past the word's width is decided HERE,
            # with no branch: the value cannot be shifted that far, and the
            # immediate form's range check above is what sends it to the
            # register form, where the hardware would mask the amount back to
            # a shift by zero. `3 >> 64` was `3` and `3 << 64` was `3`. The
            # saturation rule (and why the arithmetic `>>` case is not simply
            # 0) is `model.shift_saturated_is_zero`; only the SIGN is a runtime
            # fact here, so the operand is still evaluated and `ASR #63`
            # replicates it.
            lit = self._static_int(imm_r)
            # …and a literal NEGATIVE amount is refused rather than emitted,
            # which is the build-time half of the same rule: the amount is
            # decidable here, and a refusal names the line where the run-time
            # trap in `_emit_shift_reg` can only leave a status behind. It has
            # to come BEFORE the saturation test, because a negative amount is
            # below 64 and would otherwise fall through to the register form
            # and be masked. `model.shift_amount_is_trap` is the decision, so
            # x86-64 asks the same question and words it identically.
            #
            # `fold_literal_expr` rather than this backend's `_static_int`:
            # both read a literal, but the shared folder is the one that also
            # answers `0 - 1` and `1 * -1`, and `0 - 1` is the spelling the
            # reproducer in the bug doc used. Two readers of "what does the
            # build know this amount is" is how the two spellings of one
            # literal would come to disagree about whether the build can
            # decide it.
            known = M.fold_literal_expr(imm_r)
            if M.shift_amount_is_trap(known):
                raise CodegenError(M.negative_shift_refusal(op, known))
            lit = self._static_int(imm_r)
            if lit is not None and M.shift_saturates(lit):
                # The OPERAND goes through the normal path first. It used not
                # to, and `_emit_saturated` sign-extended whatever X0 held —
                # which inside a `print(...)` is the address of the format
                # string, so `print(a >> 64)` with `a = 0 - 8` answered 0
                # where CPython answers -1, while x86-64 (which has always
                # emitted the operand here) answered -1. See
                # `_emit_saturated`'s contract.
                self._emit_expr(e.left)
                self._emit_saturated(op, signed)
                self._emit_trunc(result_t)
                return
            # The register form: `_emit_shift_reg` is the ONE emitter for it
            # and carries the saturation rule, so this only has to put the
            # value in X0 and the amount in X1 and step aside. That is the
            # whole consolidation — a second copy of the rule here is what
            # let the `<<=` spelling keep the hardware's masking while the
            # `<<` spelling did not.
            self._emit_expr(e.left)
            self.asm.emit(encode_stp_sp_pre(0, 2))
            self._emit_expr_to(e.right, "X1")
            self.asm.emit(encode_ldp_sp_post(0, 2))
            self._emit_shift_reg(op, signed)
            self._emit_trunc(result_t)
            return

        if op == "**":
            exp = e.right
            # `model.power_overflow_refusal` is asked FIRST and it is the whole
            # of the three defects this operator had, in one place:
            #
            #   * `2 ** 64` is 18446744073709551616 and the unroller below
            #     answered 0 (measured, exit 0);
            #   * `2 ** -1` is 0.5 in CPython — a FLOAT — and the `neg` arm at
            #     the bottom of this method answered a materialised 0, which is
            #     a number the source never wrote;
            #   * `2 ** 1000` reaches the binary-exponentiation loop, which
            #     wraps.
            #
            # All three are decidable here whenever both operands fold, which
            # is the case the corpus and a reader hit first. The variable-base
            # case is `bugs/FORMAL_integer_overflow_at_run_time_is_still_
            # untrapped.md`.
            reason = M.power_overflow_refusal(
                M.fold_literal_expr(e.left), M.fold_literal_expr(exp),
                [e.left, exp])
            if reason:
                raise CodegenError(reason)
            lit = self._static_int(exp)
            if lit is not None and 0 <= lit <= 64:
                n = lit
                if n == 0:
                    self.asm.emit(encode_movz_wd_imm(0, 1))
                    return
                self._emit_expr(e.left)
                if n == 1:
                    return
                if n == 2:
                    # x0 = base * base; no stack traffic needed.
                    self.asm.emit(encode_mul_xd_xn_xm(0, 0, 0))
                else:
                    self.asm.emit(encode_stp_sp_pre(0, 2))  # push base
                    for _ in range(n - 1):
                        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 0))
                        self.asm.emit(encode_mul_xd_xn_xm(0, 0, 1))
                    # Pop without writing x0: the popped value is the pre-MUL
                    # base, and x0 now holds the product.  LDP-post into
                    # (0,2) would restore the base over it, so discard into
                    # x2/x3, which are dead at this point.
                    self.asm.emit(encode_ldp_sp_post(2, 3))
                self._emit_trunc(common_type(self._ttype(e.left),
                                             self._ttype(e.right)))
                return
            if lit is not None and lit < 0:
                # Integer ** negative → 0 (matches Python for |base| > 1
                # and the formal int lattice has no fractions).
                self.asm.emit(encode_movz_wd_imm(0, 0))
                return
            # Runtime exponent: result = 1; while exp > 0: result *= base;
            # exp >>= 1; base *= base (binary exponentiation). Negative exp
            # exits with 0.
            self._if_counter += 1
            pid = self._if_counter
            fn = self.func_name
            loop = f"{fn}_pow{pid}_l"
            body = f"{fn}_pow{pid}_b"
            done = f"{fn}_pow{pid}_d"
            neg = f"{fn}_pow{pid}_n"
            self._emit_expr(e.left)
            self.asm.emit(encode_stp_sp_pre(0, 2))       # base
            self._emit_expr(e.right)
            # X0 = exp
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self.asm.emit(encode_cset_xd_cond(1, "lt"))
            # X1 is a CSET flag, so "exp < 0" is X1 NON-zero: the negative exit
            # is a CBNZ, and the loop head below is the same. Both were CBZ,
            # which asks the flag for `exp >= 0` and `exp > 0` respectively and
            # therefore took the NEGATIVE exit for every non-negative exponent
            # and the loop exit on the first iteration — `2 ** n` for a local
            # `n` answered 0 on arm64 for every exponent, where x86-64's loop
            # (which tests the flags the same way) was right. The third branch
            # here, over `exp & 1`, is a CBZ and is right: the multiply is the
            # thing to SKIP when the bit is clear.
            self.asm.emit(encode_cbnz_xn(0, 1))
            self.asm.emit_label_rel(neg, here_offset=-4)
            # result = 1 in X2; keep exp in X0, base on stack
            self.asm.emit(encode_movz_wd_imm(2, 1))
            self.asm.label(loop)
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self.asm.emit(encode_cset_xd_cond(1, "le"))
            self.asm.emit(encode_cbnz_xn(0, 1))
            self.asm.emit_label_rel(done, here_offset=-4)
            self.asm.label(body)
            # if exp & 1: result *= base  (X1 = exp & 1; skip if zero)
            self.asm.emit(encode_movz_wd_imm(4, 1))
            self.asm.emit(encode_and_xd_xn_xm(1, 0, 4))  # exp & 1
            so = f"{fn}_pow{pid}_so"
            self.asm.emit(encode_cbz_xn(0, 1))
            self.asm.emit_label_rel(so, here_offset=-4)
            self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 0))
            self.asm.emit(encode_mul_xd_xn_xm(2, 2, 5))
            self.asm.label(so)
            # base *= base
            self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 0))
            self.asm.emit(encode_mul_xd_xn_xm(5, 5, 5))
            self.asm.emit(encode_str_xt_xn_imm(5, 31, 0))
            # exp >>= 1
            self.asm.emit(encode_lsr_xd_xn_imm(0, 0, 1))
            self._emit_b_to(loop)
            self.asm.label(done)
            self.asm.emit(encode_mov_zr_xn(0, 2))
            # Drop the base into the two registers the body had scratch for
            # (X4 = the mask 1, X5 = the multiply temp), NOT into (0, 31).
            # LDP-post into X0 is the shape the literal unroller uses above to
            # DISCARD the popped base, and it is right there because x0 holds
            # the answer. Here x0 has just been given the answer too, so
            # popping into it overwrote the result with the base — and
            # `2 ** n` for a local `n` answered 0 (or the base) on arm64 for
            # every exponent, while x86-64's loop, which pops into a scratch,
            # was right. X4 and X5 are dead at `done`: the body writes them and
            # reads neither after the last LSR.
            self.asm.emit(encode_ldp_sp_post(4, 5))     # drop base
            self._emit_trunc(common_type(self._ttype(e.left),
                                         self._ttype(e.right)))
            self._emit_b_to(f"{fn}_pow{pid}_end")
            self.asm.label(neg)
            self.asm.emit(encode_ldp_sp_post(4, 5))
            self.asm.emit(encode_movz_wd_imm(0, 0))
            self.asm.label(f"{fn}_pow{pid}_end")
            return

        raise CodegenError(
            f"unsupported binary operator {op!r} on the formal arm64 path")

    def _emit_floor_correction(self) -> None:
        """`X5 = fdiv_correction(r, d)`, the 0-or-1 word `//` and `%` differ by.

        Called with the truncating remainder `r` in X3 and the divisor `d` in
        X1 — the state `_emit_div_shift_pow`'s `SDIV`+`MSUB` has just produced —
        and it leaves X3 (`r`), X4 (`r XOR d`) and X5 (`c`) written, with X2 (the
        quotient) and X0-X1 untouched.  Both callers need all three, which is why
        this is one function and not two copies of half the sequence.

        THE SEQUENCE, and why each instruction is here:

            MSUB X3, X2, X1, X0   r = n - q*d      the remainder SDIV did not leave
            EOR  X4, X3, X1      t = r XOR d      sign(r) XOR sign(d), as a bit
            CMP  X3, #0 / CSET X5, ne             r != 0
            CMP  X4, #0 / CSET X6, lt             t reads negative
            AND  X5, X5, X6      c = the two ANDed

        **No encoding containing `SDIV` can express a floor.** `SDIV` truncates,
        so every `±tdiv(±n, ±d)` with at most a negation on one side is a
        truncating quotient and the correction has to be CONDITIONAL; negating
        the dividend, the divisor or the quotient computes a different function.
        That is why the dividend is not needed after the divide: the correction
        is decided from `r` and `d` alone, which is what makes the same shape
        expressible on x86-64, where `IDIV` leaves the dividend nowhere.

        Zero NEW instruction steps on either architecture — `MSUB`, `EOR`, `CMP`
        (immediate), `CSET`, `AND`, `SUB` (register) and `ADD` are all already in
        `ProofLib.arm64_step` and in `lib/X86.lean`, so
        `formal/arm64_proof_gen.py` emits their steps mechanically and this costs
        nothing there.  What it does cost is the block's residual goal, and that
        is why `fdiv64`/`frem64` in `lib/ProofLib.lean` are spelled over
        `sdiv64` and this `MSUB`'s remainder rather than over `srem64`: the goal
        is then one proposition over bit-vectors, closed by the two
        `arm64_cset_*` lemmas in `_VALUE_SIMP`, instead of two shapes plus
        `srem64_sub`.  The sequence itself is `model.division_floors`'s
        instruction selection, and `_emit_floor_quotient`/`_emit_floor_remainder`
        say which of the two operators takes which tail."""
        self.asm.emit(encode_msub_xd_xn_xm_xa(3, 2, 1, 0))
        self.asm.emit(encode_eor_xd_xn_xm(4, 3, 1))
        self.asm.emit(encode_cmp_xn_imm(3, 0))
        self.asm.emit(encode_cset_xd_cond(5, "ne"))
        self.asm.emit(encode_cmp_xn_imm(4, 0))
        self.asm.emit(encode_cset_xd_cond(6, "lt"))
        self.asm.emit(encode_and_xd_xn_xm(5, 5, 6))

    def _emit_floor_quotient(self) -> None:
        """`//` on a SIGNED operand: `X0 = q - c`, from `_emit_floor_correction`'s
        `c` in X5 and the truncating quotient in X2.

        One `SUB`, and the model's `fdiv64` is `sdiv64 a b - fdiv_correction a b`
        in the same order, so the residual goal needs no associativity lemma."""
        self._emit_floor_correction()
        self.asm.emit(encode_sub_xd_xn_xm(0, 2, 5))

    def _emit_floor_remainder(self) -> None:
        """`%` on a SIGNED operand: `X0 = n - d*(q - c)`, i.e. `r + d*c`.

        Called after the `SDIV` with X0 the dividend, X1 the divisor and X2 the
        truncating quotient, and it finishes with the answer in X0:

            SUB  X6, X2, X5        X6 = q - c      the FLOORED QUOTIENT
            MSUB X0, X1, X6, X0    X0 = n - d*(q - c) = r + d*c

        **Two instructions, and the second one is the reason `%` costs no more
        than `//`.**  `a - b * fdiv64 a b` is what both backends' `%` computes —
        the FLOOR-CORRECTED QUOTIENT is the thing that gets multiplied, which is
        the same `q - c` `_emit_floor_quotient` already materialises — so the
        source model's `frem64` is the same expression and a dividing block's
        terminal value flow closes on `rfl` instead of on a bit-vector identity.

        Two other spellings were measured and are the reason this one is here,
        and both emit a word `ProofLib.arm64_step` reads as a DIFFERENT
        instruction:

        * **`NEG X6, X5 ; MSUB X0, X1, X6, X3`** — the obvious one — used to
          compute `SP - c` in the model, because `NEG Xd, Xn` is `SUB Xd, XZR,
          Xn` with `Rn = 31` and `arm64_step`'s SUB-register arm read
          `arm64_reg_or_sp 31 s`, so every generated proof of a program with a
          NEG failed with `native_decide … is false`, on every input including
          the ones where `c = 0`
          (the `arm64_step` SUB-register branch, fixed with the rest of that
          class).
          **That arm reads the ZERO register now**, so the word decodes to
          `-X5` and the shadowing is gone; the spelling is still not emitted
          here, and `test_formal_call_proof_gen.py::TestFloorCorrectionDecodes`
          pins that it is not. Whether it now closes the proof is OPEN — the
          second bullet below is the reason the block was written this way and
          it has not been re-measured since.
        * **`SUB`/`MVN`/`AND`/`ADD`** — masking the divisor by `~(c-1)` instead
          of negating it — is correct on both machines (it is what x86-64's
          `_emit_floor_remainder` still does) and it does NOT close the proof:
          the model's `r + b*c` and the machine's `r + (mask(c) AND b)` are two
          expressions, and `bv_decide` declined to split the `ite`s inside `c`.
          Multiplying the corrected quotient removes the question instead of
          answering it.

        `formal/arm64.py`'s `encode_msub_xd_xn_xm_xa` range assert and
        `test_formal_call_proof_gen.py::TestFloorCorrectionDecodes` both record
        what the words decode to, and the second of those is what would have
        caught either of these."""
        self._emit_floor_correction()
        self.asm.emit(encode_sub_xd_xn_xm(6, 2, 5))
        self.asm.emit(encode_msub_xd_xn_xm_xa(0, 1, 6, 0))

    def _emit_compare_chain(self, e: F.CompareChain) -> None:
        """`a < b < c` — each operand evaluated once; results ANDed.

        Left of link i is the right of link i-1 (kept on the stack).
        Result 0/1 in X0."""
        ops = e.ops
        operands = e.operands
        if len(operands) != len(ops) + 1:
            raise CodegenError("malformed compare chain")
        cmp_conds = {
            "<=": ("ls", "le"),
            ">": ("hi", "gt"),
            "==": ("eq", "eq"),
            ">=": ("cs", "ge"),
            "<": ("cc", "lt"),
            "!=": ("ne", "ne"),
            "is": ("eq", "eq"),
            "is not": ("ne", "ne"),
        }
        for op in ops:
            if op not in cmp_conds:
                raise CodegenError(
                    f"unsupported compare-chain operator {op!r} on the "
                    f"formal arm64 path")
        # The CHAIN is a separate emitter that never went through
        # `_emit_binop` — the `s += t` lesson again, one loop over.  Each link
        # compares the same two adjacent operands a plain comparison would, so
        # each link asks the same frame-ordering question.
        for i, op in enumerate(ops):
            self._refuse_frame_order_operand(op, operands[i])
            self._refuse_frame_order_operand(op, operands[i + 1])
            # …and the `.conversion`-against-`None` one, for the same
            # reason: this chain never reaches `_emit_binop`, so a link
            # like `conv == "None"` decided here would answer from the
            # text while the plain comparison refuses.
            self._refuse_template_conversion_none_compare(
                op, operands[i], operands[i + 1])

        self._if_counter += 1
        cid = self._if_counter
        fn = self.func_name
        false_label = f"{fn}_cc{cid}_false"
        end_label = f"{fn}_cc{cid}_end"

        self._emit_expr(operands[0])
        self.asm.emit(encode_stp_sp_pre(0, 2))

        for i, op in enumerate(ops):
            u, s = cmp_conds[op]
            self._emit_expr_to(operands[i + 1], "X1")
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))
            self.asm.emit(encode_cmp_xn_xm(0, 1))
            if cmp_signed(common_type(self._ttype(operands[i]),
                                      self._ttype(operands[i + 1]))):
                self.asm.emit(encode_cset_xd_cond(0, s))
            else:
                self.asm.emit(encode_cset_xd_cond(0, u))
            self.asm.emit(encode_cbz_xn(0, 0))
            self.asm.emit_label_rel(false_label, here_offset=-4)
            if i < len(ops) - 1:
                self.asm.emit(encode_str_xt_xn_imm(1, 31, 0))

        self.asm.emit(encode_ldp_sp_post(0, 2))
        self.asm.emit(encode_movz_wd_imm(0, 1))
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(end_label, here_offset=-4)
        self.asm.label(false_label)
        self.asm.emit(encode_ldp_sp_post(0, 2))
        self.asm.emit(encode_movz_wd_imm(0, 0))
        self.asm.label(end_label)

    def _emit_slice(self, expr: F.SliceExpr) -> None:
        self._emit_slice_parts(expr.obj, expr.start, expr.stop, expr.step)

    def _emit_slice_parts(self, obj, start_e, stop_e, step_e) -> None:
        """`obj[start:stop:step]` → new list blob in X0.

        Python's slice, with the four defaults that depend on the sign of
        `step` — which is a RUN-TIME value on this path, so each default is
        its own word on the stack and the loop picks between them:

        |            | ascending (`step > 0`) | descending (`step < 0`) |
        |------------|------------------------|------------------------|
        | `i` starts at | `start`              | `start`                |
        | while        | `i < stop`           | `i > stop`             |
        | omitted start | 0                   | `count - 1`            |
        | omitted stop  | `count`             | -1                     |

        Both bounds are written once, wrapped (`-2` on a list of 6 is 4) and
        then clamped into `[0, count]`, in Python's order. A step of 0 is a
        `ValueError` in Python and `_exit(1)` here, because there is no
        exception on this path to raise it as — and an exit that flushes
        nothing, which is why the two loop defects below read for a long time
        as "a blob nothing ever filled".

        Result capacity is a static upper bound (literal length or 64).

        A STRING base is refused before any of that, and the reason is the
        count: the loop below reads it from offset 0 of the object, which for a
        `char *` is the first eight CHARACTERS, so the walk starts inside the
        string with a length taken from its own first two letters. Measured on
        both backends, `s = "abcde"; printf("[%s]", s[1:])` died with SIGSEGV
        (exit 139). `model.string_slice_refusal` holds the message and the
        argument for lowering the suffix case later."""
        self._refuse_frame_container_operand("a slice", obj)
        self._refuse_scalar_container_operand("a slice", obj)
        self._refuse_non_container_operand("a slice", obj)
        self._refuse_frame_slot_element("a slice", obj)
        sreason = M.string_slice_refusal(
            self._expr_str_kind(obj), M.spelled(obj))
        if sreason is not None:
            raise CodegenError(sreason)
        if isinstance(obj, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            # `list_literal_reserved_slots`, for the reason `_compr_cap` gives:
            # a `[*a]` literal fills its blob by appending, so what a slice of
            # it can hold is the cap it reserved and not the one `*` written.
            # Measured before this, `[*a][0:2]` with a three-element `a` exited
            # 1 on this backend and answered `2 3 4` on x86-64, whose slice
            # reservation never counted `elements` at all.
            src_cap = M.list_literal_reserved_slots(obj)
        elif isinstance(obj, F.Comprehension):
            src_cap = self._compr_cap(obj)
        else:
            src_cap = 64
        src_cap = max(1, src_cap)
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                f"slice exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        if src_cap > (avail - 8) // 8:
            src_cap = max(1, (avail - 8) // 8)
        offset = self._reserve_blob(8 + 8 * src_cap, "slice")
        self._emit_list_base(offset)
        self._emit_mov_imm("X10", 0)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))

        # ── the six words the loop reads, and WHERE they are.  Six 16-byte
        # pushes, so every slot is a multiple of 16 and the offsets are named
        # once here rather than spelled as bare numbers through the rest of the
        # method — the previous version spelled them and had them drift out of
        # step with the pushes by two slots.
        #
        #   [SP+ 0] step    [SP+16] stop_d   [SP+32] stop
        #   [SP+48] start_d [SP+64] start     [SP+80] src
        SLOT_STEP, SLOT_STOP_D, SLOT_STOP = 0, 16, 32
        SLOT_START_D, SLOT_START, SLOT_SRC = 48, 64, 80

        self._emit_expr(obj)                          # X0 = src base
        self.asm.emit(encode_ldr_xt_xn_imm(9, 0, 0))  # X9 = count
        # Pushed BEFORE anything else is evaluated, because X0 is the only
        # register that holds the source base and the bounds below overwrite
        # it (`mov w0, #1`). Reading the count here rather than from the slot
        # is what makes the omitted-start default (`count - 1`) possible before
        # the pushes exist; the clamps re-read it from the slot afterwards,
        # since evaluating a bound may clobber X9.
        self.asm.emit(encode_stp_sp_pre(0, 2))        # src

        # start, evaluated ONCE.  An explicit bound is pushed twice — the
        # ascending word and the descending word — because the loop reads one or
        # the other and cannot know which; an omitted one pushes 0 and
        # `count - 1`, which is the whole reason the two exist.
        if start_e is None:
            self.asm.emit(encode_movz_wd_imm(4, 0))          # X4 = 0
            self.asm.emit(encode_stp_sp_pre(4, 31))           # start
            self.asm.emit(encode_mov_zr_xn(6, 9))
            self.asm.emit(encode_sub_xd_xn_imm(6, 6, 1))      # count - 1
            self.asm.emit(encode_stp_sp_pre(6, 31))           # start_d
        else:
            self._emit_expr_to(start_e, "X4")
            self.asm.emit(encode_stp_sp_pre(4, 31))           # start
            self.asm.emit(encode_add_xd_xn_imm(6, 4, 0))      # X6 = X4
            self.asm.emit(encode_stp_sp_pre(6, 31))           # start_d
        # stop, the same shape: `count` and -1 when omitted.
        if stop_e is None:
            self.asm.emit(encode_mov_zr_xn(5, 9))             # X5 = count
            self.asm.emit(encode_stp_sp_pre(5, 31))           # stop
            self.asm.emit(encode_movz_wd_imm(6, 1))
            self.asm.emit(encode_neg_xd_xn(6, 6))             # X6 = -1
            self.asm.emit(encode_stp_sp_pre(6, 31))           # stop_d
        else:
            self._emit_expr_to(stop_e, "X5")
            self.asm.emit(encode_stp_sp_pre(5, 31))           # stop
            self.asm.emit(encode_add_xd_xn_imm(6, 5, 0))      # X6 = X5
            self.asm.emit(encode_stp_sp_pre(6, 31))           # stop_d

        if step_e is None:
            self.asm.emit(encode_movz_wd_imm(8, 1))
        else:
            self._emit_expr_to(step_e, "X8")
        self.asm.emit(encode_stp_sp_pre(8, 31))                # step

        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, SLOT_SRC))
        self.asm.emit(encode_ldr_xt_xn_imm(9, 9, 0))          # X9 = count

        # Wrap negatives and clamp into [0, count] — Python's order, three
        # steps per bound.  The two upper clamps compared the COUNT against the
        # bound and wrote the count back when it was the larger of the two
        # (`cmp x9, x4; cset hi` asks "count > bound?"), so every bound BELOW
        # the count was raised to it: `xs[1:3]` became `xs[6:6]` and `xs[2:6]`
        # became `xs[6:6]`, so every forward slice was an empty list while the
        # blob it had just been given was full.  That is the "a consumer reads
        # the result as EMPTY" symptom, and it was these two comparisons.  The
        # lower clamp is new: without it `xs[-99:]` reads before the blob.
        #
        # An EXPLICIT bound clamps to ONE value for both directions, so its
        # descending word is rewritten from the ascending one.  The DEFAULTS are
        # not in [0, count] and must not be: `count - 1` and -1 are how
        # `xs[::-1]` reaches index 0.
        for reg, slot, other, expr, tag in (
                (4, SLOT_START, SLOT_START_D, start_e, "a"),
                (5, SLOT_STOP, SLOT_STOP_D, stop_e, "b")):
            self.asm.emit(encode_ldr_xt_xn_imm(reg, 31, slot))
            self.asm.emit(encode_cmp_xn_imm(reg, 0))
            self.asm.emit(encode_cset_xd_cond(0, "lt"))
            self.asm.emit(encode_cbz_xn(0, 0))
            w = f"{self.func_name}_slw{self._while_counter}{tag}"
            self.asm.emit_label_rel(w, here_offset=-4)
            self.asm.emit(encode_add_xd_xn_xm(reg, reg, 9))
            self.asm.emit(encode_str_xt_xn_imm(reg, 31, slot))
            self.asm.label(w)
            self.asm.emit(encode_ldr_xt_xn_imm(reg, 31, slot))
            self.asm.emit(encode_cmp_xn_xm(reg, 9))
            self.asm.emit(encode_cset_xd_cond(0, "gt"))
            self.asm.emit(encode_cbz_xn(0, 0))
            c = f"{self.func_name}_slk{self._while_counter}{tag}"
            self.asm.emit_label_rel(c, here_offset=-4)
            self.asm.emit(encode_mov_zr_xn(reg, 9))
            self.asm.emit(encode_str_xt_xn_imm(reg, 31, slot))
            self.asm.label(c)
            self.asm.emit(encode_ldr_xt_xn_imm(reg, 31, slot))
            self.asm.emit(encode_cmp_xn_imm(reg, 0))
            self.asm.emit(encode_cset_xd_cond(0, "lt"))
            self.asm.emit(encode_cbz_xn(0, 0))
            f0 = f"{self.func_name}_sll{self._while_counter}{tag}"
            self.asm.emit_label_rel(f0, here_offset=-4)
            self.asm.emit(encode_movz_wd_imm(reg, 0))
            self.asm.emit(encode_str_xt_xn_imm(reg, 31, slot))
            self.asm.label(f0)
            if expr is None:
                continue
            self.asm.emit(encode_ldr_xt_xn_imm(6, 31, slot))
            self.asm.emit(encode_str_xt_xn_imm(6, 31, other))

        # step == 0 → exit 1 (cbnz skips the exit when step != 0)
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, SLOT_STEP))
        self.asm.emit(encode_cmp_xn_imm(8, 0))
        zstep = f"{self.func_name}_slz{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 8))
        self.asm.emit_label_rel(zstep, here_offset=-4)
        self._emit_exit(1)
        self.asm.label(zstep)

        # i → X6, from the word the direction picks.
        #
        # The `cbz` below is the WHOLE of this conditional and its direction is
        # load-bearing: `cset x0, lt` is 1 exactly when step < 0, so `cbz x0`
        # fires when step >= 0 and must JUMP OVER the descending arm rather
        # than into it.  It used to point at that arm — the relocation named the
        # label the code fell through to — so every forward slice started at
        # `stop - 1` and walked DOWN to the result blob's capacity check, which
        # `_exit(1)`'d without printing anything.
        self.asm.emit(encode_cmp_xn_imm(8, 0))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))
        pos_init = f"{self.func_name}_slp{self._while_counter}"
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(pos_init, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(6, 31, SLOT_START_D))
        # …and BRANCH over the ascending load rather than falling into it: with
        # both bounds omitted the two words are `count - 1` and 0, so falling
        # through answered `xs[::-1]` with one element.
        self._emit_b_to(f"{self.func_name}_slm{self._while_counter}")
        self.asm.label(pos_init)
        self.asm.emit(encode_ldr_xt_xn_imm(6, 31, SLOT_START))
        self.asm.label(f"{self.func_name}_slm{self._while_counter}")

        # Loop: the sign of step, then the bound that sign means.
        self._while_counter += 1
        wid = self._while_counter
        loop = f"{self.func_name}_slt{wid}"
        body = f"{self.func_name}_slb{wid}"
        step_lbl = f"{self.func_name}_sls{wid}"
        done = f"{self.func_name}_sld{wid}"
        pos_body = f"{self.func_name}_slq{wid}"
        self.asm.label(loop)
        self.asm.emit(encode_cmp_xn_imm(8, 0))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))  # 1 if step < 0
        self.asm.emit(encode_cbz_xn(0, 0))            # step >= 0 → positive
        self.asm.emit_label_rel(pos_body, here_offset=-4)
        # Descending: body while i > stop_d.  `start` is inclusive and `stop`
        # exclusive, and an omitted stop is -1, which is what lets `xs[::-1]`
        # reach index 0.  This arm used to test `i >= 0` and consult no bound
        # the source wrote at all, so `xs[5:0:-1]` (which starts at 5) walked
        # up from -1 and copied nothing, while `xs[::-1]` — the one input for
        # which 0 is the right bound — was right by coincidence.
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, SLOT_STOP_D))
        self.asm.emit(encode_cmp_xn_xm(6, 5))            # signed: i - stop_d
        self.asm.emit(encode_cset_xd_cond(0, "gt"))
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)
        self._emit_b_to(body)
        self.asm.label(pos_body)
        # Ascending: body while i < stop.  This test DID NOT EXIST — the arm was
        # an unconditional `b body` under a comment that described this one — so
        # with step > 0 the loop ran until the capacity check stopped it,
        # whatever `stop` said.  Each bound is re-read from the stack rather
        # than kept in a register because the append below clobbers X0-X9 and
        # the bound is the one value the loop cannot recompute.
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, SLOT_STOP))
        self.asm.emit(encode_cmp_xn_xm(6, 5))            # signed: i - stop
        self.asm.emit(encode_cset_xd_cond(0, "lt"))
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(done, here_offset=-4)
        self._emit_b_to(body)

        self.asm.label(body)
        # append src[i]
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, SLOT_SRC))
        self.asm.emit(encode_add_xd_xn_imm(5, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(5, 5, 6))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 5, 0))
        self._compr_append_elem(offset, src_cap)
        # X6 survives the append (it clobbers X0-X4 and X9); step does not, so
        # it is re-read from the stack.  The reload of `start` that used to sit
        # here is gone: `_compr_append_elem` overwrites X4 with the element
        # address and nothing in the loop reads it afterwards — both bounds are
        # re-read from their own words because that is the only copy the append
        # cannot take.
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, SLOT_STEP))
        self.asm.emit(encode_add_xd_xn_xm(6, 6, 8))      # i += step
        self._emit_b_to(loop)

        self.asm.label(step_lbl)  # unused alias kept for label uniqueness
        self.asm.label(done)
        for _ in range(6):
            self.asm.emit(encode_ldp_sp_post(0, 31))
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_slice_store(self, target: F.SliceExpr, value) -> None:
        """`obj[a:b] = value` — same-length replace, or a SHORTER-value shrink.

        A formal list blob cannot GROW its length without room its reservation
        did not promise (that is the doc's item 4, the capacity half), so a
        value LONGER than the range stops the program with a DIAGNOSTIC. A
        value the same length is an in-place replace, and a value SHORTER is a
        memmove of the tail down by the difference plus a count bump — the
        same shape `_emit_del_list_range` emits, with `v` written into the
        gap. step must be 1 (or None).

        **The exit was silent, and a silent exit is the worst outcome this path
        has.** Measured on this tree before the gate: `a = [3, 1, 2]` then
        `a[0:1] = [9, 9, 9]` built, ran and **exited 1 with nothing on stdout
        and nothing on stderr** — a program that looks like it ran and did not,
        where CPython's answer is `[9, 9, 9, 1, 2]`. The same source's
        `a[0:1] = [9]` (equal lengths) answered 9 correctly, so the defect only
        showed on the half of the construct this lowering does not implement.
        The SHORTER half (`a[0:1] = []` is `[1, 2]`) is lowered on this tree;
        the LONGER half is what remains, and it is refused — at build time by
        `model.slice_store_static_length_refusal` when the build can see both
        lengths, at run time by the diagnostic arm here when it cannot.
        x86-64 refuses the construct outright; that is a refusal at a wider
        scope than this one, and it names the same reason, so the two are one
        answer at two depths rather than two answers.

        Two things now, and the second is what covers what the first cannot see:

        * `model.slice_store_static_length_refusal` refuses AT BUILD TIME when
          a value LONGER than the range is statically visible — the shape a
          corpus writes, and the shape above;
        * the run-time arm this method still needs, because the receiver's count
          is a word read at run time and a store into a name-bound list cannot
          be decided while emitting, now says WHICH bound it was before it
          stops, through the same `write(2)` every other bounded stop on this
          path uses (`_emit_blob_growth_guard`'s half).
        """
        if target.step is not None:
            st = target.step
            if not (isinstance(st, F.IntLiteral) and st.value == 1):
                raise CodegenError(
                    "slice assignment with step != 1 is not supported on "
                    "the formal arm64 path")
        reason = M.slice_store_static_length_refusal(target, value)
        if reason is not None:
            raise CodegenError(reason)
        obj = target.obj
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        fail_label = f"{fn}_ss{sid}_fail"
        done_label = f"{fn}_ss{sid}_done"

        self._emit_expr(value)
        self.asm.emit(encode_stp_sp_pre(0, 2))  # [SP]=val base
        self._emit_expr(obj)
        self.asm.emit(encode_stp_sp_pre(0, 2))  # [SP]=obj, [SP+16]=val
        self.asm.emit(encode_ldr_xt_xn_imm(9, 31, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(2, 9, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, 16))
        self.asm.emit(encode_ldr_xt_xn_imm(3, 8, 0))

        if target.start is None:
            self.asm.emit(encode_movz_wd_imm(4, 0))
        else:
            self._emit_expr_to(target.start, "X4")
        if target.stop is None:
            self.asm.emit(encode_mov_zr_xn(5, 2))
        else:
            self._emit_expr_to(target.stop, "X5")
        self.asm.emit(encode_cmp_xn_imm(4, 0))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))
        self.asm.emit(encode_cbz_xn(0, 0))
        w1 = f"{fn}_ssw{sid}1"
        self.asm.emit_label_rel(w1, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_xm(4, 4, 2))
        self.asm.label(w1)
        self.asm.emit(encode_cmp_xn_imm(5, 0))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))
        self.asm.emit(encode_cbz_xn(0, 0))
        w2 = f"{fn}_ssw{sid}2"
        self.asm.emit_label_rel(w2, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_xm(5, 5, 2))
        self.asm.label(w2)
        # `start > count` is the question (the count is the SECOND operand, so
        # the subtraction is start - count); the old order asked "count >
        # start?" and clamped on THAT, which raised every in-range bound to the
        # count and made the range empty.
        self.asm.emit(encode_cmp_xn_xm(4, 2))
        self.asm.emit(encode_cset_xd_cond(0, "hi"))
        self.asm.emit(encode_cbz_xn(0, 0))
        c1 = f"{fn}_ssc{sid}1"
        self.asm.emit_label_rel(c1, here_offset=-4)
        self.asm.emit(encode_mov_zr_xn(4, 2))
        self.asm.label(c1)
        self.asm.emit(encode_cmp_xn_xm(5, 2))
        self.asm.emit(encode_cset_xd_cond(0, "hi"))
        self.asm.emit(encode_cbz_xn(0, 0))
        c2 = f"{fn}_ssc{sid}2"
        self.asm.emit_label_rel(c2, here_offset=-4)
        self.asm.emit(encode_mov_zr_xn(5, 2))
        self.asm.label(c2)
        self.asm.emit(encode_cmp_xn_xm(5, 4))
        self.asm.emit(encode_cset_xd_cond(0, "cs"))
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(fail_label, here_offset=-4)
        self.asm.emit(encode_sub_xd_xn_xm(6, 5, 4))
        # `len(value) > len(range)` is the half still unimplemented: a GROWING
        # store needs room past the blob's reserved slots, which is the
        # reservation question the doc's item 4 names. A SHORTER value is a
        # memmove of the tail down by `delta = len(range) - len(value)` and a
        # count bump, both emitted just below, so the run-time arm now refuses
        # only when the value is LONGER.
        self.asm.emit(encode_cmp_xn_xm(3, 6))
        self.asm.emit(encode_cset_xd_cond(0, "ls"))      # 1 when vlen <= range
        self.asm.emit(encode_cbz_xn(0, 0))
        self.asm.emit_label_rel(fail_label, here_offset=-4)
        # --- shift elements [stop, count) DOWN by delta, then drop the count.
        # delta is 0 for the same-length case, where this copies each element
        # onto itself (harmless) and leaves the count alone.
        self.asm.emit(encode_sub_xd_xn_xm(1, 6, 3))       # X1 = delta
        self.asm.emit(encode_mov_zr_xn(7, 5))             # X7 = j = stop
        mloop = f"{fn}_ssm{sid}"
        mend = f"{fn}_sse{sid}"
        self.asm.label(mloop)
        self.asm.emit(encode_cmp_xn_xm(7, 2))             # j vs count
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(mend, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(14, 9, 8))     # X14 = &obj[0]
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 14, 7)) # &obj[j]
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))      # X0 = obj[j]
        self.asm.emit(encode_sub_xd_xn_xm(13, 7, 1))      # j - delta
        self.asm.emit(encode_add_xd_xn_xm_lsl3(13, 14, 13))  # &obj[j-delta]
        self.asm.emit(encode_str_xt_xn_imm(0, 13, 0))     # obj[j-delta] = X0
        self.asm.emit(encode_add_xd_xn_imm(7, 7, 1))
        self._emit_b_to(mloop)
        self.asm.label(mend)
        self.asm.emit(encode_sub_xd_xn_xm(2, 2, 1))       # count -= delta
        self.asm.emit(encode_str_xt_xn_imm(2, 9, 0))      # obj[0] = count
        self.asm.emit(encode_movz_wd_imm(7, 0))
        loop = f"{fn}_ssl{sid}"
        self.asm.label(loop)
        self.asm.emit(encode_cmp_xn_xm(7, 3))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))           # i >= len → done
        self.asm.emit_label_rel(done_label, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_xm(10, 4, 7))
        self.asm.emit(encode_add_xd_xn_imm(11, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(11, 11, 10))
        self.asm.emit(encode_add_xd_xn_imm(12, 8, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(12, 12, 7))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 12, 0))
        self.asm.emit(encode_str_xt_xn_imm(0, 11, 0))
        self.asm.emit(encode_add_xd_xn_imm(7, 7, 1))
        self._emit_b_to(loop)
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(done_label, here_offset=-4)
        self.asm.label(fail_label)
        # SAY WHY before stopping.  A bare `exit(1)` here is what made
        # `a[0:1] = [9, 9, 9]` look like a program that ran and did not, so the
        # run-time arm gets the same `write(2)` every other bounded stop on this
        # path uses.  The message names the CONSTRUCT and not the two counts,
        # because turning X3 and X6 into decimal text is a division loop this
        # emitter does not otherwise have, and a wrong-but-plausible pair of
        # numbers in a diagnostic would be worse than none.
        self._emit_stop_diagnostic(
            "slice assignment: this path shifts the tail and drops the count "
            "when the replacement is SHORTER, and replaces in place when it is "
            "the same length, but a replacement LONGER than the range needs "
            "room the blob did not reserve.  Python resizes instead - "
            "xs[0:1] = [9, 9, 9] on [3, 1, 2] gives [9, 9, 9, 1, 2].\n")
        self._emit_exit(1)
        self.asm.label(done_label)
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))


    def _ttype(self, e) -> IntType:
        return infer_expr(e, self._vtypes, self._call_types)

    def _emit_extend(self, dst: int, src: int, t) -> None:
        """Materialize the full 64-bit representative of type t in X<dst>.

        SXTB/SXTH write a 32-bit result (zero-extended into 64), so 8/16-bit
        signed types need a second SXTW to sign-extend 32 -> 64."""
        t = resolve(t)
        if t.width == 64:
            return
        if t.signed:
            if t.width == 32:
                self.asm.emit(encode_sxtw_xd_wn(dst, src))
            else:
                self.asm.emit({8: encode_sxtb_wd_wn,
                               16: encode_sxth_wd_wn}[t.width](dst, src))
                self.asm.emit(encode_sxtw_xd_wn(dst, dst))
        else:
            self.asm.emit(encode_and_xd_xn_imm(dst, dst, t.width))

    def _emit_trunc(self, t) -> None:
        self._emit_extend(0, 0, t)

    def _emit_cmp(self, l, r, unsigned_cond: str, signed_cond: str,
                  float_reading=None) -> None:
        """A comparison's VALUE: the compare, then a 0/1 in X0.

        The floating half is the three-instruction window `_emit_fcmp_flags`
        documents plus the `CSET`, and the `CSET` is what makes the NaN
        behaviour observable rather than a claim: `a == b` is `FCMP` then
        `CSET eq`, and an unordered compare clears Z, so a NaN compares unequal
        to everything — which is CPython's rule and the opposite of what the
        integer `EQ` would have said had the operands been compared as words.
        """
        if float_reading is not None:
            self._emit_fcmp_flags(l, r)
            self.asm.emit(encode_cset_xd_cond(0, unsigned_cond))
            return
        self._emit_cmp_operands(l, r)
        self.asm.emit(encode_cmp_xn_xm(0, 1))
        if cmp_signed(common_type(self._ttype(l), self._ttype(r))):
            self.asm.emit(encode_cset_xd_cond(0, signed_cond))
        else:
            self.asm.emit(encode_cset_xd_cond(0, unsigned_cond))

    def _emit_expr_to(self, expr, reg: str) -> None:
        self._emit_expr(expr)
        if reg != "X0":
            self.asm.emit(encode_mov_zr_xn(_reg_num(reg), 0))

    def _emit_mov_imm(self, reg: str, imm: int) -> None:
        rd = _reg_num(reg)
        if imm < 0:
            imm = imm & 0xffffffffffffffff
        if imm > 0xffffffffffffffff:
            imm = imm & 0xffffffffffffffff
        if imm == 0:
            self.asm.emit(encode_movz_wd_imm(rd, 0))
        elif imm <= 0xffff:
            self.asm.emit(encode_movz_wd_imm(rd, imm))
        else:
            low16 = imm & 0xffff
            self.asm.emit(encode_movz_wd_imm(rd, low16))
            imm >>= 16
            pos = 16
            while imm > 0 and pos <= 48:
                chunk = imm & 0xffff
                self.asm.emit(encode_movk_xd_imm(rd, chunk, pos))
                imm >>= 16
                pos += 16

    def _emit_shift_reg(self, op: str, signed: bool) -> None:
        """Variable shift X0 = X0 <op> X1 (LSLV/LSRV/ASRV), SATURATING.

        X0 holds the value and X1 the amount on entry; both are live and
        X0 is the result on exit.

        THE ONE register-form shift emitter on this backend. It was not,
        and being the second one is how the same defect reached the source
        twice: `_emit_div_shift_pow` had its own copy, and a program that
        spelled the shift `x <<= n` went through THIS one and got the
        hardware's modulo-64 masking, so `y <<= 64` left `y` unchanged
        while `y = y << 64` zeroed it. Both spellings are the same operator
        and the rule is one rule (`model.shift_saturated_is_zero`), so the
        rule lives here and both callers come to it.

        THREE answers for the amount, in this order, and the order is the
        whole content of this function:

        1. **Negative** → `exit(SHIFT_TRAP_STATUS)`. A negative amount is not
           a shift distance, so there is no value to compute; the hardware
           would mask it to its low six bits and answer a different shift
           entirely (`1 << -1` was `1 << 63`). The compare is SIGNED, and it
           runs BEFORE the saturation compare for exactly the reason
           `shift_amount_is_trap` is a separate rule from `shift_saturates`:
           a negative amount is below 64, so unsigned it would take the
           saturating branch and answer 0 — a third wrong answer rather than
           the one that was there.
        2. **At or past the width** → the saturated value, which is 0 for
           `<<` and for a logical `>>` and the sign-extended word for an
           arithmetic one (`model.shift_saturated_is_zero`).
        3. **In range** → the shift instruction.

        The trap is the same three-instruction `exit` the divide-by-zero arm
        of `_emit_div_shift_pow` emits, and the same status
        (`model.SHIFT_TRAP_STATUS`), so "this program has no answer" is one
        answer on this path. A statically negative amount never reaches here —
        `_emit_div_shift_pow` refuses it at build time, which is the half that
        can name the line."""
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        neg_label = f"{fn}_sh{sid}_neg"
        sat_label = f"{fn}_sh{sid}_sat"
        end_label = f"{fn}_sh{sid}_end"
        self.asm.emit(encode_cmp_xn_imm(1, 0))
        self.asm.emit(encode_b_cond("lt", 8))
        self.asm.emit_label_rel(neg_label, here_offset=-4)
        self.asm.emit(encode_cmp_xn_imm(1, M.SHIFT_WIDTH))
        self.asm.emit(encode_b_cond("ge", 8))
        self.asm.emit_label_rel(sat_label, here_offset=-4)
        if op == "<<":
            self.asm.emit(encode_lslv_xd_xn_xm(0, 0, 1))
        elif signed:
            self.asm.emit(encode_asrv_xd_xn_xm(0, 0, 1))
        else:
            self.asm.emit(encode_lsrv_xd_xn_xm(0, 0, 1))
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(end_label, here_offset=-4)
        self.asm.label(sat_label)
        self._emit_saturated(op, signed)
        self.asm.emit(encode_b(0))
        self.asm.emit_label_rel(end_label, here_offset=-4)
        # The negative-amount trap, laid out after the saturating arm so both
        # arms are reached by one short forward branch and neither falls into
        # the other. `_emit_exit(M.SHIFT_TRAP_STATUS)`, which is the one exit on
        # this backend — and so the same status, the same flush, and the same
        # three instructions — as the divide-by-zero arm of
        # `_emit_div_shift_pow` above.
        self.asm.label(neg_label)
        self._emit_exit(M.SHIFT_TRAP_STATUS)
        self.asm.label(end_label)

    def _emit_saturated(self, op: str, signed: bool) -> None:
        """Materialise the answer a SATURATING shift gives, in X0.

        The decision is `model.shift_saturated_is_zero` and this is only its
        instruction selection, so that a second backend cannot answer the
        same question differently. Two cases, and the second is the one
        a `return 0` saturation gets wrong: `ASR X0, X0, #63` is exactly "the
        sign-extended word", which is 0 for a non-negative operand and -1 for
        a negative one — which is what Python's arithmetic `>>` gives at any
        amount at or past 64.

        **X0 MUST ALREADY HOLD THE VALUE BEING SHIFTED, and that is the
        caller's half of the contract rather than an assumption this can
        make.**  It read "the value being shifted is already in X0", which is
        true only when the shift IS the whole expression statement — and a
        saturating shift in any other position found whatever the enclosing
        expression had left there.  Measured, on `print(a >> 64)` with
        `a = 0 - 8`: the `print` emitter had already materialised its interned
        format string into X0, so the `ASR` sign-extended the ADDRESS of that
        string and `a >> 64` answered **0** where CPython answers -1 — while
        x86-64, whose `_emit_saturated` is the same sequence, answered -1 for
        the same source.  One source, two architectures, one right and one
        wrong, from a register nobody re-read.

        So both callers evaluate the operand first (`_emit_shift`'s literal
        arm, which did not, and `_emit_shift_reg`, which already had it in X0
        from the shift sequence itself), and the image is then the same shape
        whichever of the two reached it."""
        if M.shift_saturated_is_zero(op, signed):
            self.asm.emit(encode_movz_wd_imm(0, 0))
        else:
            self.asm.emit(encode_asr_xd_xn_imm(0, 0, 63))


    def _text_vals(self) -> dict:
        """The text the build knows for a NAME: `comptime` constants, plus the
        locals bound once to a string literal and never stored to again
        (`model.once_bound_string_literals`). Separate from `_comptime_vals` on
        purpose: that table is what `_check_comptime_target` refuses stores to."""
        return {**self._str_lit_vals, **self._comptime_vals}

    def _check_comptime_target(self, name: str, what: str) -> None:
        """Refuse a store to a name that is currently a `comptime` binding.

        The store would otherwise be silently dropped: reads of the name go
        through `_comptime_vals` (which is the whole point — the binding is a
        constant, not a local), so a following `_store_var` would write a slot
        nothing ever reads. That is a silent miscompile, so it is an error.
        Real Mojo rejects the assignment too, for the same reason: a `comptime`
        name is not assignable."""
        if name in self._comptime_vals:
            raise CodegenError(
                f"{what} to comptime binding {name!r} (a `comptime` name is a "
                "compile-time constant and cannot be assigned)")

    def _bind_comptime(self, stmt) -> None:
        """Record a `comptime NAME = value` binding, or fail honestly.

        The decision itself is shared (comptime_eval.resolve_var); what is
        arm64-specific is only that an unresolvable binding is an ERROR here
        rather than a runtime local. The gimple path instead leaves the name
        unbound so a later read hits its unknown-identifier placeholder —
        same observable outcome (the name is not the declared value), reached
        without a hard failure mid-function.
        """
        name = stmt.target
        resolved = comptime_eval.resolve_var(
                stmt, self._comptime_vals, self._comptime_hook)
        if resolved is None:
            raise CodegenError(M.comptime_fold_refusal(name))
        kind, val = resolved
        if kind == "list":
            self._comptime_list_asts[name] = val
        else:
            self._comptime_vals[name] = val

    def _emit_comptime_read(self, name: str) -> None:
        """X0 = the value of the `comptime` binding `name`.

        A string binding is not a machine word here: this path has no
        interned comptime strings, so it materializes the interned literal
        for the text, which is what the value *is* everywhere else a string
        is (see `_emit_expr`'s StringLiteral case and the dict key compare,
        which relies on literals being interned by content).

        A FLOAT binding is the folded double's IEEE bit pattern, which is what
        a `FloatLiteral` materializes and what every other double on this path
        is (see the `FloatLiteral` arm of `_emit_expr`).  It used to reach the
        `int(val)` word path below, so `comptime c = 1.5` read back the integer
        1 — truncation toward zero, which is what a C cast does and what the
        folder's own value is not.  `isinstance(val, float)` is asked BEFORE
        the word path and not instead of it: an int or a bool (which is not a
        `float`) is still a word, and `int()` is still right for it.
        """
        val = self._comptime_vals[name]
        if isinstance(val, str):
            self.asm.emit_adrp_add(0, self._intern_string(val))
            return
        if isinstance(val, float):
            self._emit_mov_imm("X0", M.float_literal_bits(val))
            return
        self._emit_mov_imm("X0", int(val))

    # A `comptime for` over more iterations than this is emitted as the
    # ordinary runtime loop instead of unrolled: the point of folding is a
    # compile-time-known trip count, not a guarantee it is small. The cap is
    # passed to the shared resolver, which is where the expansion happens.
    COMPTIME_UNROLL_CAP = 64

    def _comptime_iterable(self, iterable):
        """The elements of a `comptime for` iterable when they are all known
        at compile time, else None (→ emit the ordinary runtime loop)."""
        return comptime_eval.resolve_for_iterable(
            iterable, self._comptime_vals, self._comptime_list_asts,
            self.COMPTIME_UNROLL_CAP, self._comptime_hook)

    def _emit_comptime_target(self, target, value) -> None:
        """Bind a `comptime for` target for one iteration, as an ordinary
        local assignment (the counter is a real runtime local — only the
        trip count was compile-time here), so a folded and an unfolded
        `comptime for` produce the same shape of code."""
        self._emit_stmt(F.AssignStmt(target=F.IdentExpr(name=target),
                                     value=value, line=0, col=0))

    def _same_pure_expr(self, a, b) -> bool:
        """Structural equality ignoring source positions."""
        if type(a) is not type(b):
            return False
        if isinstance(a, F.IdentExpr):
            return getattr(a, "name") == getattr(b, "name")
        if isinstance(a, F.IntLiteral):
            return getattr(a, "value") == getattr(b, "value")
        if isinstance(a, F.StringLiteral):
            return getattr(a, "value") == getattr(b, "value")
        if isinstance(a, F.BoolLiteral):
            return getattr(a, "value") == getattr(b, "value")
        if isinstance(a, F.UnaryOp):
            return getattr(a, "op") == getattr(b, "op") and self._same_pure_expr(getattr(a, "operand"), getattr(b, "operand"))
        if isinstance(a, F.BinaryOp):
            return (getattr(a, "op") == getattr(b, "op")
                    and self._same_pure_expr(getattr(a, "left"), getattr(b, "left"))
                    and self._same_pure_expr(getattr(a, "right"), getattr(b, "right")))
        # Fall back to structural equality for anything else
        try:
            return a == b
        except Exception:
            return False

    def _is_flag_preserving_load(self, e) -> bool:
        """True when `e` lowers to one load or move, neither of which writes
        the flags.

        That is what makes the no-stack CSEL path sound. The general form has
        to spill, because evaluating an arm clobbers the flags the condition's
        compare just set — but `LDR`/`LDUR`/`MOV`/`MOVZ` leave the flags
        alone, so when every arm is a plain local or literal the two values can
        be materialised after the compare with nothing saved at all.

        Deliberately narrow: any arithmetic, call, or container re-evaluates
        something and is excluded, which is the same reason the purity test is
        narrow. A wrong answer here would be a CSEL reading a stale flag, and
        that is silent."""
        return isinstance(e, (F.IdentExpr, F.IntLiteral, F.StringLiteral,
                              F.BoolLiteral))

    def _csel_family_shape(self, expr):
        """Detect ternary shapes that lower to CSINC/CSINV/CSNEG.

        Measured counts in this tree: csinc 3,255, csinv 483, csneg 362.
        csinc/csneg are gated on ``int_overflow_traps`` for the result type
        because lowering ``a + 1`` / ``0 - a`` on signed 64-bit would wrap
        silently where the current lowering traps on overflow; ``~a`` never
        overflows so csinv is always allowed when shapes match.
        """
        T = expr.then_val
        E = expr.else_val
        if not self._is_flag_preserving_load(T):
            return None
        # Shape 1: T if c else ~T
        if isinstance(E, F.UnaryOp) and getattr(E, "op") == "~":
            if self._same_pure_expr(getattr(E, "operand"), T):
                return ("csinv", T)
        # Shape 2: T if c else T + 1
        if isinstance(E, F.BinaryOp) and getattr(E, "op") == "+":
            if self._same_pure_expr(E.left, T) and isinstance(E.right, F.IntLiteral) and getattr(E.right, "value") == 1:
                rt = self._ttype(expr)
                if not M.int_overflow_traps("+", rt):
                    return ("csinc", T)
                return None
            if self._same_pure_expr(E.right, T) and isinstance(E.left, F.IntLiteral) and getattr(E.left, "value") == 1:
                rt = self._ttype(expr)
                if not M.int_overflow_traps("+", rt):
                    return ("csinc", T)
                return None
        # Shape 3: T if c else 0 - T or -T
        if isinstance(E, F.BinaryOp) and getattr(E, "op") == "-":
            if isinstance(E.left, F.IntLiteral) and getattr(E.left, "value") == 0 and self._same_pure_expr(E.right, T):
                rt = self._ttype(expr)
                if not M.int_overflow_traps("-", rt):
                    return ("csneg", T)
                return None
        if isinstance(E, F.UnaryOp) and getattr(E, "op") == "-":
            if self._same_pure_expr(getattr(E, "operand"), T):
                rt = self._ttype(expr)
                if not M.int_overflow_traps("-", rt):
                    return ("csneg", T)
                return None
        return None


    def _emit_csel_ternary(self, expr) -> None:
        """`a if c else b` branchlessly: evaluate both arms, CSEL between them.

        Ordering is forced by the fact that CSEL reads two registers at once:
        the condition has to be computed before either arm, because an arm's
        evaluation clobbers X0, and the arms have to be on the stack before
        the condition is dropped back in, or the second arm's evaluation would
        destroy the first.

            X0 = c ;  push
            X0 = a ;  push
            X0 = b ;  X1 = b
            X0 = a (pop)
            X2 = c (pop)
            cmp X2, #0 ; csel X0, X0, X1, ne

        `ne` rather than `eq` because Python's ternary tests the condition for
        TRUTHINESS, not equality with zero-by-identity: any non-zero value
        takes the `then` arm.
        """
        self._emit_truthy_word(expr.condition)
        shape = self._csel_family_shape(expr)
        if shape is not None:
            name, T = shape
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self._emit_expr(T)
            if name == "csinv":
                self.asm.emit(encode_csinv_xd_xm_cond(0, 0, 0, "ne"))
            elif name == "csinc":
                self.asm.emit(encode_csinc_xd_xm_cond(0, 0, 0, "ne"))
            elif name == "csneg":
                self.asm.emit(encode_csneg_xd_xm_cond(0, 0, 0, "ne"))
            else:
                raise AssertionError(name)
            return
        if (self._is_flag_preserving_load(expr.then_val)
                and self._is_flag_preserving_load(expr.else_val)):
            # Nothing to spill: the arms are loads, and a load does not write
            # the flags. Compare, materialise both arms, select.
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self._emit_expr(expr.then_val)         # X0 = then arm
            self.asm.emit(encode_mov_zr_xn(1, 0))  # X1 = then arm
            self._emit_expr(expr.else_val)         # X0 = else arm
            # Select X1 when the condition held. The obvious-looking
            # `csel X0, X0, X1, ne` is WRONG here: X0 has been overwritten
            # with the else arm by now, so its "then" operand is the else arm
            # and the ternary comes out inverted. It compiles, runs, and
            # answers with the other value.
            self.asm.emit(encode_csel_xd_xm_cond(0, 1, 0, "ne"))
            return
        self.asm.emit(encode_stp_sp_pre(0, 31))
        self._emit_expr(expr.then_val)
        self.asm.emit(encode_stp_sp_pre(0, 31))
        self._emit_expr(expr.else_val)
        self.asm.emit(encode_mov_zr_xn(1, 0))            # X1 = else arm
        self.asm.emit(encode_ldp_sp_post(0, 31))        # X0 = then arm
        self.asm.emit(encode_ldp_sp_post(2, 31))        # X2 = condition
        self.asm.emit(encode_cmp_xn_imm(2, 0))
        self.asm.emit(encode_csel_xd_xm_cond(0, 0, 1, "ne"))

    def _is_pure_expr(self, e) -> bool:
        """True when evaluating `e` can be neither observed nor fatal.

        The allow-list and every word of why it is that narrow are in
        `formal/model.py::is_pure_expression`, which is where they now live:
        `formal/build.py`'s `_lower_builtin_extremum` asks the same question for
        the same reason — a `TernaryExpr` names its operands twice — so this is
        a delegation rather than a second copy of the answer.
        """
        return M.is_pure_expression(e)


    def _expr_is_tuple_like(self, e) -> bool:
        """True when `e` is a tuple literal, a tuple comprehension, or a NAME
        this function has bound to one.

        The flow-sensitive half of `model.is_tuple_expr`, beside `_set_vars` and
        for the same reason: a name gets its kind from the assignment it is
        bound by, and a tuple is the SAME blob as a list here, so nothing but
        this table can tell `t = (1, 2, 3)` from `a = [1, 2, 3]`.  It has one
        consumer — `model.container_store_refusal`, at the subscript STORE — and
        that is why it is this narrow: nothing else in the value model needs to
        know, because a tuple reads and walks and concatenates exactly as a list
        does and CPython agrees on every one of those.
        """
        if M.is_tuple_expr(e):
            return True
        if isinstance(e, F.IdentExpr):
            return e.name in self._tuple_vars
        if isinstance(e, F.BinaryOp) and e.op == "+":
            # `+` between two tuples is a tuple, so a tuple survives a
            # concatenation; anything else about `+` is another operator's
            # question.
            return (self._expr_is_tuple_like(e.left)
                    and self._expr_is_tuple_like(e.right))
        if isinstance(e, F.SliceExpr):
            return self._expr_is_tuple_like(e.obj)
        return False

    def _refuse_tuple_store(self, target) -> None:
        """Raise when `target`'s base is a TUPLE — a write CPython forbids.

        The emitter half of `model.container_store_refusal`, which holds the
        message and the measurement; asked from this one site on both
        architectures so a subscript store gets the same answer from each.  A
        dict subscript is not a tuple and is not refused, which is why this is
        asked before the dict/sequence split rather than inside the sequence arm
        — the question is about the BASE, and the base is what carries the
        kind.
        """
        base = getattr(target, "obj", None) or getattr(target, "value", None)
        reason = M.container_store_refusal(
            M.spelled(base), self._expr_is_tuple_like(base),
            M.spelled(getattr(target, "index", None)))
        if reason is not None:
            raise CodegenError(reason)

    def _is_container_expr(self, e) -> bool:
        """True when `e` is known to lower to a list/set/tuple blob."""
        if isinstance(e, (F.ListExpr, F.TupleExpr, F.SetExpr,
                          F.Comprehension, F.SliceExpr)):
            return True
        if isinstance(e, F.CallExpr) and isinstance(e.func, F.IdentExpr):
            return e.func.name in ("range", "list", "sorted", "set",
                                   "reversed")
        if isinstance(e, F.BinaryOp) and e.op in ("+", "|", "*", "or", "and",
                                                  "&", "-", "^"):
            return (self._is_container_expr(e.left)
                    or self._is_container_expr(e.right))
        if isinstance(e, F.IdentExpr):
            return e.name in self._blob_vars
        return False

    def _blob_est(self, e, exact: bool = False) -> int:
        """Static upper bound on element count for frame reservation."""
        if isinstance(e, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            # `list_literal_reserved_slots`, NOT `len(e.elements)`: a literal
            # with a `*` operand builds its blob by appending and so occupies
            # the cap it reserved, while `len(elements)` counts the `*a` as ONE
            # element. Measured: `[1, 2] + [*c]` with `c = [7, 8, 9]` estimated
            # 3 elements for a 5-element result, and x86-64 — which checks the
            # run-time total against this estimate rather than trusting it —
            # stopped at the overflow guard. One rule with the two other places
            # a splat literal's size is needed.
            return M.list_literal_reserved_slots(e)
        if isinstance(e, F.Comprehension):
            return self._compr_cap(e)
        if isinstance(e, F.SliceExpr):
            return M.BLOB_ESTIMATE_FALLBACK
        if isinstance(e, F.CallExpr) and isinstance(e.func, F.IdentExpr):
            if e.func.name == "range":
                # Through `_range_info`, not through `args[0..2]` read three
                # times. `range(3)` used to reach `loop_trip_count` as
                # `(3, None, 1)`, and `stop is None` means "no compile-time
                # bound" there, so the ONE-argument spelling — which is how
                # almost every `range` in this repository and the stdlib is
                # written — got `BLOB_ESTIMATE_FALLBACK` from a header that
                # states the answer in its first argument. `_range_info` is the
                # one normaliser for the three spellings (the loop's own head
                # test and `_blob_range_trip_bound` already go through it), and
                # a second hand-rolled reading of the same three arguments is
                # how the two spellings came to disagree.
                si, ti, pi = self._range_info(list(e.args))
                bound = M.loop_trip_count(self._static_int(si),
                                          self._static_int(ti),
                                          self._static_int(pi))
                return bound if bound is not None else M.BLOB_ESTIMATE_FALLBACK
            if e.func.name in ("list", "sorted", "set", "reversed"):
                return M.BLOB_ESTIMATE_FALLBACK
        if isinstance(e, F.BinaryOp) and e.op in ("+", "|", "&", "-", "^"):
            # `&`/`-` produce at most `nL` elements and `^` at most `nL + nR`,
            # so the sum is an upper bound for all four; the emitters reserve
            # that and the growth guard checks the operands against it.
            return self._blob_est(e.left) + self._blob_est(e.right)
        if isinstance(e, F.BinaryOp) and e.op == "*":
            # REPETITION: len(blob) x count. The count has to be the literal the
            # emitter requires (`_emit_list_repeat` refuses anything else), so
            # the reservation is the product rather than the 64 an unknown
            # side gets below — over-reserving is the safe direction here,
            # since it is `frame_blob_refusal` at the end of the frame either
            # way.
            blob, count = ((e.left, e.right)
                           if self._is_container_expr(e.left)
                           else (e.right, e.left))
            n = self._static_int(count)
            if n is None:
                return M.BLOB_ESTIMATE_FALLBACK
            return max(0, self._blob_est(blob) * max(0, n))
        if isinstance(e, F.BinaryOp) and e.op in ("or", "and"):
            return max(self._blob_est(e.left), self._blob_est(e.right))
        if isinstance(e, F.IdentExpr):
            # `exact=False` is the historical answer — the fallback for every
            # name, which is why `s = [0]; s = s + [1]` in a loop reserved 65
            # words and made the 66th element the last this path could answer
            # (measured on both architectures). `exact=True` reads the estimate
            # the binding recorded instead, which is what the loop-growth
            # arithmetic needs; the reservation takes the LARGER of the two, so
            # tracking a name can only ever make a reservation bigger.
            if exact:
                return self._blob_var_est.get(
                    e.name, M.BLOB_ESTIMATE_FALLBACK)
            return M.BLOB_ESTIMATE_FALLBACK
        return M.BLOB_ESTIMATE_FALLBACK

    def _static_int(self, e):
        """A literal integer value for `e`, else None.

        A ONE-LINE wrapper over `model.integer_literal_value` and kept only so
        the call sites below read as before. The rule is the shared reader's
        because x86-64's copy of this method, `raise_exit_status` and
        `_cfg_int_value` all ask the same question, and three private copies is
        how they come to disagree about a NEGATED literal — which is how
        `raise SystemExit(-1)` came to leave status 1 where CPython leaves 255."""
        return M.integer_literal_value(e)

    def _emit_list_concat(self, left, right) -> None:
        """`a + b` as list-blob concat → base pointer in X0.

        **The estimate is multiplied by the loop the site sits in**, because
        the emitted code is one copy however many times it runs, and the value
        it produces is what the next iteration reads. `_blob_site_growth` is
        the whole of that, and the arithmetic is `model`'s so x86-64 sizes the
        same program the same way. Measured on both
        architectures before it: this reservation was the fallback estimate
        plus one element, and there is NO run-time guard on this path, so a
        program that grew past it wrote over whatever the frame had placed
        next — with the growth in a callee that was its caller's `printf`
        argument, which is how `g()` could return the right length and print
        nothing."""
        legacy = max(1, self._blob_est(left) + self._blob_est(right))
        exact = max(1, self._blob_est(left, exact=True)
                   + self._blob_est(right, exact=True))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "list concat exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        self._emit_expr(left)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # left
        self._emit_expr(right)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # right, left
        # Nested emits above may have advanced the cursor — re-clamp.
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "list concat exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        nbytes = 8 + 8 * cap
        offset = self._list_cursor
        self._list_cursor += nbytes
        # The RESULT's own size, recorded here because this is the one place
        # that reserved it. A comprehension whose element is a concat copies
        # this blob per iteration (`_materialize_compr_element`) and must not
        # size the copy from the ledger delta, which also carries the two
        # operands this function reserved just above.
        self._last_concat_result_bytes = nbytes
        # X0 = right ptr (top of stack); pop both into temps via loads.
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, 0))   # right
        self.asm.emit(encode_ldr_xt_xn_imm(7, 31, 16))  # left
        self.asm.emit(encode_ldp_sp_post(0, 31))        # drop right
        self.asm.emit(encode_ldp_sp_post(0, 31))        # drop left
        # counts
        self.asm.emit(encode_ldr_xt_xn_imm(2, 7, 0))    # nL
        self.asm.emit(encode_ldr_xt_xn_imm(3, 8, 0))    # nR
        self.asm.emit(encode_add_xd_xn_xm(4, 2, 3))     # n
        # The guard, BEFORE anything is written into the destination.  X4 is
        # the element total and `cap` is the reservation, and there was no
        # comparison between them anywhere on this path — measured, this is the
        # backend that printed `len=16001` after writing 16001 elements into a
        # 65-element reservation.  See `_emit_blob_growth_guard`.
        self._emit_blob_growth_guard("a list concatenation", 4, cap, "cat")
        self._emit_list_base(offset)
        self.asm.emit(encode_str_xt_xn_imm(4, 9, 0))
        # copy left elements
        self.asm.emit(encode_movz_wd_imm(5, 0))         # i = 0
        self._while_counter += 1
        cl = f"{self.func_name}_lcl{self._while_counter}"
        cld = f"{self.func_name}_lcd{self._while_counter}"
        self.asm.label(cl)
        # i >= nL leaves the loop, so the branch is on NON-zero.  `cbz` here
        # left on the FIRST iteration for every input, and a copy loop that
        # copies nothing is invisible from outside: the count word is written
        # from nL + nR beforehand, so `len(a + b)` was right and every element
        # of the result read 0 — `sum([1, 2] + [3])` answering 0.
        self.asm.emit(encode_cmp_xn_xm(5, 2))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(cld, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(0, 7, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))
        self._emit_list_base(offset)
        self.asm.emit(encode_add_xd_xn_imm(6, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(6, 6, 5))
        self.asm.emit(encode_str_xt_xn_imm(0, 6, 0))
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))
        self._emit_b_to(cl)
        self.asm.label(cld)
        # copy right elements at nL+i
        self.asm.emit(encode_movz_wd_imm(5, 0))         # j = 0
        self._while_counter += 1
        cr = f"{self.func_name}_lcr{self._while_counter}"
        crd = f"{self.func_name}_lrd{self._while_counter}"
        self.asm.label(cr)
        self.asm.emit(encode_cmp_xn_xm(5, 3))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(crd, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(0, 8, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))
        self._emit_list_base(offset)
        self.asm.emit(encode_add_xd_xn_imm(6, 9, 8))
        # + 8*nL, SCALED: the left loop wrote nL elements, so the right one
        # starts nL ELEMENTS further on.  `add x6, x6, x2` added nL BYTES, and
        # the first right-hand element landed six bytes into the left's last
        # one — which is how a correct count and a correct-looking `len`
        # still produced `sum([1, 2] + [3]) == 196609`.
        self.asm.emit(encode_add_xd_xn_xm_lsl3(6, 6, 2))  # + 8*nL
        self.asm.emit(encode_add_xd_xn_xm_lsl3(6, 6, 5))
        self.asm.emit(encode_str_xt_xn_imm(0, 6, 0))
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))
        self._emit_b_to(cr)
        self.asm.label(crd)
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_list_repeat(self, blob, count) -> None:
        """`xs * n` as a list-blob REPETITION → base pointer in X0.

        The construct was not lowered at all before this: `*` reached the
        integer ALU with both operands still holding blob ADDRESSES, so
        `C = [7] * 4` bound `C` to `7*4` scaled by eight — the address of
        nothing — and every read through it walked a count at that address.
        Measured on both architectures before this emitter, on one program per
        architecture: `C = [7] * 4` then `for x in C: n = n + 1` built, ran, and
        died with SIGSEGV (exit 139) where CPython counts 4. A build that
        succeeds and then crashes is the worst of the three answers this
        backend can give, so it was worth the emitter rather than a refusal.

        Two loops and no division: `k` over the repetitions and `i` over the
        source's elements, with `X10` holding `k*nL` so the destination is
        `base + 8 + 8*(X10 + i)` without a multiply. The source blob is read
        through its own count word, so the answer is right for a blob whose
        length this path did not know statically either — the reservation below
        is the estimate and the loop is the truth.

        `count` is the literal: `_emit_binop` refuses a repetition whose count
        it cannot read (`model.list_repeat_count_refusal`), because the
        reservation is made before anything runs and there is no heap to grow
        into afterwards.
        """
        legacy = max(0, self._blob_est(blob) * max(0, count))
        exact = max(0, self._blob_est(blob, exact=True) * max(0, count))
        want = self._blob_site_growth(legacy, exact, blob)
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(M.frame_blob_refusal(
                "a list repetition", self._list_cursor + 8, self._blob_cap))
        cap = max(1, min(want, (avail - 8) // 8))
        self._emit_expr(blob)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # blob
        self._emit_mov_imm("X0", max(0, count))
        self.asm.emit(encode_stp_sp_pre(0, 2))          # count, blob
        # A nested emit above may have advanced the cursor — re-clamp.
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(M.frame_blob_refusal(
                "a list repetition", self._list_cursor + 8, self._blob_cap))
        cap = max(1, min(want, (avail - 8) // 8))
        offset = self._list_cursor
        self._list_cursor += 8 + 8 * cap
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, 0))    # count (top of stack)
        self.asm.emit(encode_ldr_xt_xn_imm(7, 31, 16))   # blob
        self.asm.emit(encode_ldp_sp_post(0, 31))         # drop count
        self.asm.emit(encode_ldp_sp_post(0, 31))         # drop blob
        self.asm.emit(encode_ldr_xt_xn_imm(2, 7, 0))     # nL
        # The guard, BEFORE the loops and before anything is written into the
        # destination.  The total is `nL * count`, computed here into X0 (a
        # register both loops overwrite as they go, which is why the test is
        # here rather than after them): `nL` is the SOURCE's run-time length,
        # read from its own count word, and the reservation is a static
        # estimate of `blob_est(blob) * count`.  There was no comparison
        # between them anywhere on this path.  See `_emit_blob_growth_guard`.
        self.asm.emit(encode_mul_xd_xn_xm(0, 2, 8))
        self._emit_blob_growth_guard("a list repetition", 0, cap, "rep")
        self._emit_list_base(offset)                     # X9 = result base
        self.asm.emit(encode_movz_wd_imm(5, 0))           # k = 0
        self.asm.emit(encode_movz_wd_imm(10, 0))          # k*nL = 0
        self._while_counter += 1
        ck = f"{self.func_name}_rep{self._while_counter}"
        ckd = f"{ck}d"
        self.asm.label(ck)
        self.asm.emit(encode_cmp_xn_xm(5, 8))            # k >= count
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(ckd, here_offset=-4)
        self.asm.emit(encode_movz_wd_imm(6, 0))           # i = 0
        self._while_counter += 1
        ci = f"{self.func_name}_repi{self._while_counter}"
        cid = f"{ci}d"
        self.asm.label(ci)
        self.asm.emit(encode_cmp_xn_xm(6, 2))            # i >= nL
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(cid, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(0, 7, 8))     # src = blob + 8
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 6))  # + 8*i
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))
        self.asm.emit(encode_add_xd_xn_imm(1, 9, 8))     # dst = base + 8
        self.asm.emit(encode_add_xd_xn_xm_lsl3(1, 1, 10))  # + 8*k*nL
        self.asm.emit(encode_add_xd_xn_xm_lsl3(1, 1, 6))  # + 8*i
        self.asm.emit(encode_str_xt_xn_imm(0, 1, 0))
        self.asm.emit(encode_add_xd_xn_imm(6, 6, 1))
        self._emit_b_to(ci)
        self.asm.label(cid)
        self.asm.emit(encode_add_xd_xn_xm(10, 10, 2))    # k*nL += nL
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))     # k += 1
        self._emit_b_to(ck)
        self.asm.label(ckd)
        # The count word is len(blob) * count, computed from the two counts the
        # loops used, so `len(xs * n)` is the number of elements the copy
        # actually wrote rather than the count operand.
        self.asm.emit(encode_mul_xd_xn_xm(0, 2, 8))
        self.asm.emit(encode_str_xt_xn_imm(0, 9, 0))
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_set_contains(self, base_reg: int, count_reg: int, elem_reg: int,
                           out_reg: int) -> None:
        """`out_reg = 1` if `elem_reg` is one of the blob's elements, else 0.

        `base_reg` points at the blob's COUNT word, so the elements start at
        `base_reg + 8` and each element is one 8-byte word -- a set lowers as a
        list of words on this path (`bugs/FORMAL_set_value_model.md`).  This is
        the linear scan `_emit_set_op` runs per element of the other operand,
        lifted out so `&`, `-`, `^` and `|` share one implementation rather
        than four copies of the same loop.

        The comparison is element WORD to element WORD, which for a set of
        strings is a comparison of `char *` ADDRESSES; that is the same limit
        the union's dedup always had, and `bugs/FORMAL_set_value_model.md`
        owns it.

        Clobbers X10/X11/X12 and `out_reg`; X0-X9 and the caller's registers
        are untouched, so a caller can hold the two blob bases in X7/X8 and the
        loop indices in X2/X3/X5 across the call.
        """
        self._while_counter += 1
        top = f"{self.func_name}_scn{self._while_counter}"
        done = f"{self.func_name}_scd{self._while_counter}"
        self.asm.emit(encode_movz_wd_imm(out_reg, 0))     # found = 0
        self.asm.emit(encode_movz_wd_imm(10, 0))          # k = 0
        self.asm.label(top)
        self.asm.emit(encode_cmp_xn_xm(10, count_reg))
        self.asm.emit(encode_cset_xd_cond(12, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 12))
        self.asm.emit_label_rel(done, here_offset=-4)     # k >= count -> not found
        self.asm.emit(encode_add_xd_xn_imm(11, base_reg, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(11, 11, 10))
        self.asm.emit(encode_ldr_xt_xn_imm(11, 11, 0))
        self.asm.emit(encode_cmp_xn_xm(11, elem_reg))
        self.asm.emit(encode_cset_xd_cond(out_reg, "eq"))
        self.asm.emit(encode_cbnz_xn(0, out_reg))
        self.asm.emit_label_rel(done, here_offset=-4)     # found -> done
        self.asm.emit(encode_add_xd_xn_imm(10, 10, 1))
        self._emit_b_to(top)
        self.asm.label(done)

    def _maybe_emit_set_binop(self, left, right, op: str) -> bool:
        """Lower `left {op} right` when it is a set operation, else return False.

        `&`, `^` and `-` between two SETS are set intersection, symmetric
        difference and difference, and they are lowered rather than passed to the
        shared `container_operator_refusal` gate that refuses them for every
        other blob. Only two SETS qualify, so `[1] - [2]` still reaches the gate
        and is refused with CPython's TypeError reason, and x86-64 — which has no
        set emitter at all — keeps refusing all three.
        `_expr_is_set_like` is the flow-sensitive reader `|` already uses, so the
        two set operators cannot disagree about which name is a set.

        ONE predicate for the binary and the augmented spelling, because they are
        separate emitters and the augmented one used to reach the shared gate
        first: `s -= {2}` and `s = s - {2}` are the same source operator and must
        not get one answer from one path and a refusal from the other."""
        if op not in ("&", "^", "-"):
            return False
        if not (M.container_operand_is_blob(self._expr_str_kind(left))
                or M.container_operand_is_blob(self._expr_str_kind(right))):
            return False
        if not (self._expr_is_set_like(left) and self._expr_is_set_like(right)):
            return False
        self._emit_set_op(left, right, op)
        return True

    def _emit_set_filter_pass(self, offset: int, src: int, src_n: int,
                              other: int, other_n: int,
                              keep_present: bool) -> None:
        """Append every `src[i]` whose membership in `other` matches the
        predicate to the result blob at `offset`, whose count is X4.

        This is the inner half of `_emit_set_union`'s second loop, factored out
        because three operators are it with different predicates and one of them
        runs it twice:

            `a & b`   keep the left elements the right holds  (keep_present)
            `a - b`   keep the left elements the right lacks  (not keep_present)
            `a ^ b`   (a - b) then (b - a)                     (twice, swapped)

        `src`/`other` are X-register numbers (7 for the left operand, 8 for the
        right, as `_emit_set_op` loads them) and `src_n`/`other_n` the operand
        count words (2 and 3). The count lives in X4 across BOTH passes of a
        symmetric difference, which is why it is a parameter of the site rather
        than reset here: the two passes append into one result.

        The scan is over `other[0..other_n)`, and the element is read as a whole
        8-byte slot, which is `_emit_set_union`'s dedup compare and the same
        thing CPython means by membership here — a set lowers as a list on this
        path (`bugs/FORMAL_set_value_model.md`), so the elements are words and
        the compare is a word compare."""
        self.asm.emit(encode_movz_wd_imm(5, 0))          # i = 0
        self._while_counter += 1
        lp = f"{self.func_name}_sfp{self._while_counter}"
        lpd = f"{self.func_name}_sfd{self._while_counter}"
        lk = f"{self.func_name}_sfk{self._while_counter}"
        lkd = f"{self.func_name}_sfx{self._while_counter}"
        lkf = f"{self.func_name}_sff{self._while_counter}"
        lskip = f"{self.func_name}_sfs{self._while_counter}"
        self.asm.label(lp)
        self.asm.emit(encode_cmp_xn_xm(5, src_n))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(lpd, here_offset=-4)     # i >= n → done
        # elem = src[i] → X6
        self.asm.emit(encode_add_xd_xn_imm(0, src, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(6, 0, 0))
        # present = 0 → X1
        self.asm.emit(encode_movz_wd_imm(1, 0))
        self.asm.emit(encode_movz_wd_imm(0, 0))          # k = 0
        self.asm.label(lk)
        self.asm.emit(encode_cmp_xn_xm(0, other_n))
        self.asm.emit(encode_cset_xd_cond(10, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 10))
        self.asm.emit_label_rel(lkd, here_offset=-4)     # k >= n → not found
        self.asm.emit(encode_add_xd_xn_imm(10, other, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(10, 10, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(10, 10, 0))
        self.asm.emit(encode_cmp_xn_xm(10, 6))
        self.asm.emit(encode_cset_xd_cond(10, "eq"))
        self.asm.emit(encode_cbnz_xn(0, 10))
        self.asm.emit_label_rel(lkf, here_offset=-4)     # equal → found
        self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))
        self._emit_b_to(lk)
        self.asm.label(lkf)
        self.asm.emit(encode_movz_wd_imm(1, 1))          # present = 1
        self.asm.label(lkd)
        # keep when present == keep_present
        self.asm.emit(encode_movz_wd_imm(10, 1 if keep_present else 0))
        self.asm.emit(encode_cmp_xn_xm(1, 10))
        self.asm.emit(encode_cset_xd_cond(10, "eq"))
        self.asm.emit(encode_cbz_xn(0, 10))
        self.asm.emit_label_rel(lskip, here_offset=-4)   # not equal → skip
        self._emit_list_base(offset)
        self.asm.emit(encode_add_xd_xn_imm(10, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(10, 10, 4))
        self.asm.emit(encode_str_xt_xn_imm(6, 10, 0))
        self.asm.emit(encode_add_xd_xn_imm(4, 4, 1))     # count++
        self._emit_list_base(offset)
        self.asm.emit(encode_str_xt_xn_imm(4, 9, 0))
        self.asm.label(lskip)
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))
        self._emit_b_to(lp)
        self.asm.label(lpd)

    def _emit_set_op(self, left, right, op: str) -> None:
        """`a & b`, `a - b` and `a ^ b` as set operations over list blobs.

        Result is a fresh list blob in X0: the left's elements the right holds
        (`&`), the left's the right lacks (`-`), or the elements exactly one side
        holds (`^`). arm64 is the backend that lowers these; x86-64 has no set
        emitter at all and refuses them, which is `BACKEND_ONLY` in
        `test_formal_container_methods.py` and the same split `|` already has.

        **The capacity and the guard are the union's, with one difference.**
        An intersection or a difference can hold at most `nL` elements, so the
        reservation is `_blob_est(left)` and the guard's total is `nL`; a
        symmetric difference is the union of two disjoint differences and can
        hold `nL + nR`, so its reservation and guard are the union's `nL + nR`.
        Reserving `nL + nR` for all three would be safe but would spend the
        frame's remaining blob area for nothing, and the frame is the resource
        `frame_blob_refusal` exists to bound.

        The elements are compared as whole 8-byte slots for the reason
        `_emit_set_union`'s dedup gives: a set lowers as a list here, so an
        element is a word and `1 in {1, 2}` is a word compare."""
        symdiff = op == "^"
        legacy = max(1, self._blob_est(left)
                     + (self._blob_est(right) if symdiff else 0))
        exact = max(1, self._blob_est(left, exact=True)
                    + (self._blob_est(right, exact=True) if symdiff else 0))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "a set operation exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        self._emit_expr(left)
        self.asm.emit(encode_stp_sp_pre(0, 2))           # left
        self._emit_expr(right)
        self.asm.emit(encode_stp_sp_pre(0, 2))           # right, left
        # Nested emits above may have advanced the cursor — re-clamp.
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "a set operation exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        nbytes = 8 + 8 * cap
        offset = self._list_cursor
        self._list_cursor += nbytes
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, 0))    # right
        self.asm.emit(encode_ldr_xt_xn_imm(7, 31, 16))   # left
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldr_xt_xn_imm(2, 7, 0))     # nL
        self.asm.emit(encode_ldr_xt_xn_imm(3, 8, 0))     # nR
        if symdiff:
            self.asm.emit(encode_add_xd_xn_xm(4, 2, 3))  # nL + nR
            what = "a set symmetric difference"
            tag = "ssd"
        else:
            self.asm.emit(encode_mov_zr_xn(4, 2))        # nL
            what = "a set intersection" if op == "&" else "a set difference"
            tag = "sin" if op == "&" else "sdf"
        self._emit_blob_growth_guard(what, 4, cap, tag)
        self._emit_list_base(offset)
        self.asm.emit(encode_movz_wd_imm(4, 0))          # count = 0
        self.asm.emit(encode_str_xt_xn_imm(4, 9, 0))
        if symdiff:
            # (a - b) then (b - a); the two are disjoint by construction, so
            # appending the second to the first is the whole of `^` and no
            # dedup pass is needed.
            self._emit_set_filter_pass(offset, 7, 2, 8, 3, False)
            self._emit_set_filter_pass(offset, 8, 3, 7, 2, False)
        else:
            self._emit_set_filter_pass(offset, 7, 2, 8, 3, op == "&")
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_set_union(self, left, right) -> None:
        """`a | b` as set union over list blobs (right deduped into left
        copy). Result is a fresh list blob of unique elements in X0."""
        # Build via concat then… for sweep purposes concat is enough to
        # compile; full dedup would need a membership scan per element.
        # Dedup: append left as-is, then for each right elem scan result.
        legacy = max(1, self._blob_est(left) + self._blob_est(right))
        exact = max(1, self._blob_est(left, exact=True)
                   + self._blob_est(right, exact=True))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "set union exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        self._emit_expr(left)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # left
        self._emit_expr(right)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # right, left
        # Nested emits above may have advanced the cursor — re-clamp.
        avail = self._blob_cap - self._list_cursor
        if avail < 8:
            raise CodegenError(
                "set union exceeds the formal frame "
                f"({self._list_cursor + 8} > {self._blob_cap} bytes)")
        cap = min(want, (avail - 8) // 8)
        if cap < 1:
            cap = 1
        nbytes = 8 + 8 * cap
        offset = self._list_cursor
        self._list_cursor += nbytes
        self.asm.emit(encode_ldr_xt_xn_imm(8, 31, 0))   # right
        self.asm.emit(encode_ldr_xt_xn_imm(7, 31, 16))  # left
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldr_xt_xn_imm(2, 7, 0))    # nL
        self.asm.emit(encode_ldr_xt_xn_imm(3, 8, 0))    # nR
        # THE COUNT IS nL, NOT nL + nR, and the two are indistinguishable in
        # every shape that only ITERATES the result — which is why the wrong one
        # was here so long.  The result starts out holding the nL left-hand
        # elements and NOTHING else, so the count that describes it is nL; the
        # dedup loop below grows it by one per element it actually appends.
        #
        # With nL + nR written here, `len` and a subscript both read a number no
        # store produced: `{1,2} | {2,3}` had count 4 over the three words
        # [1, 2, 3] and two unwritten ones, then appended `3` at index 4 and
        # made the count 5.  Measured, `printf("len=%d", len({1,2}|{2,3}))`:
        # arm64 5, CPython 3; `c[0], c[1], c[2]` was 1, 2, 0.  Iterating the
        # same blob read all five slots and summed 6, which is the right answer
        # from the right three elements and two zeros — so a case that walks the
        # union cannot see this, and the existing one could not either.
        #
        # `once` above stays the sum, because it is a RESERVATION: nL + nR is
        # how many words the result can need, and the reservation is what keeps
        # the append loop's `result[count]` store inside the blob.  **And it is
        # a reservation with no run-time check against it**, which is the third
        # site this guard closes: the append loop below writes one element per
        # right-hand element that is not already present, so its worst case is
        # nL + nR — and `nL`/`nR` are the operands' own run-time count words,
        # read two instructions above, which the static estimate cannot see.
        # The guard is emitted here, before the copy loops and before anything
        # is stored, with the sum in X4 exactly as a concatenation computes it.
        # See `_emit_blob_growth_guard`.
        self.asm.emit(encode_add_xd_xn_xm(4, 2, 3))        # nL + nR (reservation)
        self._emit_blob_growth_guard("a set union", 4, cap, "uni")
        self.asm.emit(encode_mov_zr_xn(4, 2))            # n = nL (elements present)
        self._emit_list_base(offset)
        self.asm.emit(encode_str_xt_xn_imm(4, 9, 0))
        # copy all of left into result[0..nL)
        self.asm.emit(encode_movz_wd_imm(5, 0))
        self._while_counter += 1
        ul = f"{self.func_name}_sul{self._while_counter}"
        uld = f"{self.func_name}_sud{self._while_counter}"
        self.asm.label(ul)
        self.asm.emit(encode_cmp_xn_xm(5, 2))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))          # i >= nL → done
        self.asm.emit_label_rel(uld, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(0, 7, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))
        self._emit_list_base(offset)
        self.asm.emit(encode_add_xd_xn_imm(6, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(6, 6, 5))
        self.asm.emit(encode_str_xt_xn_imm(0, 6, 0))
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))
        self._emit_b_to(ul)
        self.asm.label(uld)
        # append right elements not already in result[0..count)
        # X2=nL, X3=nR, X5=j; result count reloaded each inner scan
        self.asm.emit(encode_movz_wd_imm(5, 0))         # j = 0
        self._while_counter += 1
        ur = f"{self.func_name}_sur{self._while_counter}"
        ur_next = f"{self.func_name}_sun{self._while_counter}"
        urd = f"{self.func_name}_srd{self._while_counter}"
        urs = f"{self.func_name}_sus{self._while_counter}"
        urd2 = f"{self.func_name}_su2{self._while_counter}"
        self.asm.label(ur)
        self.asm.emit(encode_cmp_xn_xm(5, 3))
        self.asm.emit(encode_cset_xd_cond(0, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(urd, here_offset=-4)     # j >= nR → done
        # elem = right[j]
        self.asm.emit(encode_add_xd_xn_imm(0, 8, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(6, 0, 0))     # X6 = elem
        # scan result[0..count)
        self._emit_list_base(offset)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))     # count
        self.asm.emit(encode_movz_wd_imm(0, 0))          # k = 0
        self.asm.label(urs)
        self.asm.emit(encode_cmp_xn_xm(0, 1))
        self.asm.emit(encode_cset_xd_cond(4, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(urd2, here_offset=-4)    # not found → append
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(4, 4, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(4, 4, 0))
        self.asm.emit(encode_cmp_xn_xm(4, 6))
        self.asm.emit(encode_cset_xd_cond(4, "eq"))
        self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(ur_next, here_offset=-4)  # found → next j
        self.asm.emit(encode_add_xd_xn_imm(0, 0, 1))
        self._emit_b_to(urs)
        self.asm.label(urd2)
        # append: result[count] = elem; count++
        self._emit_list_base(offset)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(4, 4, 1))
        self.asm.emit(encode_str_xt_xn_imm(6, 4, 0))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 9, 0))
        self.asm.label(ur_next)
        self.asm.emit(encode_add_xd_xn_imm(5, 5, 1))
        self._emit_b_to(ur)
        self.asm.label(urd)
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))

    def _emit_str_membership(self, left, right, invert: bool) -> None:
        """`needle in haystack` with a STRING haystack — `strstr`/`strchr`.

        The measured state of this before it existed as a string path, on both
        backends: `if "ell" in s:` for `s = "hello"` terminated the process
        with SIGBUS. A string haystack that was not a syntactic literal fell
        through to the blob scan, which read the first eight bytes of the
        CHARACTERS as a `[count]` header and walked off the end of the mapping.

        Two libc calls, one per needle shape, and which one is decided by
        `model.string_membership_lowering` so that this backend and the x86-64
        one cannot disagree about what a given `in` is:

            needle is a char *   ->  strstr(HAYSTACK, NEEDLE) != NULL
            needle is a byte     ->  strchr(HAYSTACK, BYTE)    != NULL

        THE ARGUMENT ORDER IS THE WHOLE METHOD for `strstr`, and it is the
        reason this is not a one-liner: `strstr("bc", "abcabcabc")` is a
        well-defined NULL, so getting it backwards does not crash, does not
        look wrong in the image, and returns FALSE for every haystack that
        contains its needle — which is every real use of `in`.

        Two libc calls rather than the hand-written scans that were here
        before, for the reason the `strspn` change gives for `lstrip`: the
        call IS the algorithm, it cannot be half-right, and there is then
        nothing here to keep in step between two architectures. The substring
        scan that was here had a real bug of exactly the kind a second
        implementation of a libc routine has — it tested `hay[i] == 0` for the
        loop exit but read `hay[i + b]` for the compare, so a needle that
        matched a PREFIX walked one byte past the terminator.

        THE RESULT IS 0/1 IN X0, and that is not a detail: there is no BOOL
        kind distinct from INT on this path (which is why `__mlir_bool__` is
        refused), so "0/1" and "a bool" are the same thing here and a `cset`
        of a flag is the whole of it. `not in` inverts at the end, once.

        EDGE CASES, all of which the caller reaches and two of which are
        answered by libc rather than by us:

          * an EMPTY needle is TRUE, and `strstr` agrees: it returns the
            haystack itself, which is non-NULL. The old scan had a special
            case for it, and a membership test that says an empty needle is
            absent is wrong in the direction that HIDES bugs.
          * a needle LONGER than the haystack is FALSE, and `strstr` agrees:
            the terminator cannot match a non-terminator byte.
          * a needle at offset 0 and a needle at the very END both come back
            non-NULL, and both are TRUE.
          * the byte case with byte == 0 is the ONE thing libc gets wrong for
            this representation: `strchr(s, 0)` returns a pointer to the
            terminator, so a bare `!= NULL` would make `0 in "abc"` TRUE where
            Python says FALSE — and on this path it is certainly false, since
            the only NUL in a string is the one that ends it. So the byte is
            tested against zero in front of the call and the answer is
            materialised without calling anything.
        """
        # Both operands literal is a COMPILE-TIME answer, and it is taken first
        # because it is the one case where the answer is not a question about
        # the representation at all. The empty needle is TRUE here, which is
        # Python's rule and also what `strstr` would say, so the constant and
        # the call cannot disagree.
        #
        # BOTH SIDES ARE DECODED before the substring test, and that is what
        # keeps the constant and the call agreeing now that the call's operands
        # are interned decoded text. `"t" in "\t"` is a needle of `t` against a
        # haystack of one TAB, so it is FALSE; folding it on the raw source text
        # made it TRUE, because the raw haystack is a backslash and a `t` and
        # contains a `t`. Measured: `str_membership_two_literals`-shaped programs
        # disagreed between the literal fold and the same expression with a name
        # in it. `fire_compiler.decode_c_escapes` is the one decoder, the same
        # one `_intern_string` below uses — see
        # FORMAL_string_literal_escape_is_not_decoded.
        if isinstance(left, F.StringLiteral) and isinstance(right, F.StringLiteral):
            # The EMPTY needle is TRUE, which is Python's rule and what
            # `strstr` returns for it (the haystack itself, non-NULL). Folding
            # it to False because `bool("")` is False made the
            # both-operands-literal case disagree with the call the same
            # expression makes when either side is a name.
            needle = F.decoded_literal(left)
            haystack = F.decoded_literal(right)
            found = needle == "" or needle in haystack
            self.asm.emit(encode_movz_wd_imm(
                0, (0 if found else 1) if invert else (1 if found else 0)))
            return
        how = M.string_membership_lowering(
            self._expr_str_kind(left), self._expr_str_kind(right))
        if how is None:
            # The caller only routes here for a string haystack, so `how` is
            # None exactly when the NEEDLE is neither a string nor an integer:
            # no `strstr` and no `strchr` can be called, and the blob scan the
            # caller would otherwise use would read the needle's bytes at
            # whatever integer it happens to hold. Refused by name.
            raise CodegenError(
                f"`{'not in' if invert else 'in'}` with a string on the right "
                f"and {M.spelled(left)} on the left is refused: the needle's "
                f"kind is neither a string nor an integer, so there is no "
                f"`{M.STRING_SEARCH_SYMBOL}` and no "
                f"`{M.STRING_BYTE_SEARCH_SYMBOL}` to make the call with. "
                f"Annotate it, or bind it to a string or a byte this path can "
                f"see the type of")
        self._while_counter += 1
        hit = f"{self.func_name}_smh{self._while_counter}"
        miss = f"{self.func_name}_smn{self._while_counter}"
        end = f"{self.func_name}_smx{self._while_counter}"
        # 32 bytes of scratch at [sp, sp+32): haystack at +0, needle at +8.
        # An expression leaves its value in X0 and a call clobbers every
        # caller-saved register, so BOTH operands have to survive the call —
        # the same discipline `_emit_strcmp_flags` and `_emit_str_find` use,
        # and for the same measured reason (`"abc" == "abc"` was FALSE on
        # arm64 when one operand was parked in a register across a call).
        _emit_sub_imm(self.asm, 31, 31, 32)
        self._emit_expr(right)
        self.asm.emit(encode_str_xt_xn_imm(0, 31, 0))        # [sp+0] = haystack
        if how == M.STRING_MEMBERSHIP_BYTE:
            # The needle is a byte VALUE, not a pointer, so it is masked here
            # rather than dereferenced: `s[1]` and a subscript are how a byte
            # is spelled, and both are integers that may be wider than 8 bits.
            # The mask is the byte the C comparison would use.
            self._emit_expr(left)
            self.asm.emit(encode_and_xd_xn_imm(0, 0, 8))
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))    # [sp+8] = byte
            self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))    # X1 = byte
            # `strchr(s, 0)` is non-NULL — it returns the TERMINATOR — so the
            # zero byte has to leave BEFORE the call, and it leaves as ABSENT,
            # which is what Python says and what the representation guarantees:
            # the only NUL in a string is the one that ends it. `cbz` (branch
            # if ZERO) to the miss block, NOT `cbnz`: the inverted test reads
            # the same on the page and inverts the whole table, so every real
            # byte came back absent and only `0 in s` came back present.
            self.asm.emit(encode_cmp_xn_imm(1, 0))
            self.asm.emit(encode_cbz_xn(1, 0))
            self.asm.emit_label_rel(miss, here_offset=-4)    # 0 in s is False
            # AAPCS: the HAYSTACK is the first argument and goes in X0. Loading
            # the byte into X0 and the haystack into X0 as well is a
            # two-operand mistake that reads as a one-instruction slip, and it
            # showed up as `98 in "abc"` returning FALSE on both backends with
            # every instruction in the image correct — libc was handed the byte
            # as the haystack and walked off the end of the mapping looking
            # for a NUL.
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))    # X0 = haystack
            self._emit_extern_call(M.STRING_BYTE_SEARCH_SYMBOL, 2)
        else:
            self._emit_expr(left)
            self.asm.emit(encode_str_xt_xn_imm(0, 31, 8))    # [sp+8] = needle
            self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 8))    # X1 = needle
            self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))    # X0 = haystack
            self._emit_extern_call(M.STRING_SEARCH_SYMBOL, 2)
        self.asm.emit(encode_cmp_xn_imm(0, 0))               # NE iff found
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(hit, here_offset=-4)
        self.asm.emit(encode_movz_wd_imm(0, 0))              # NULL → absent
        self._emit_b_to(end)
        # `miss` — the `0 in s` exit — is placed BETWEEN the two, and BRANCHES
        # to `end` rather than falling into it, so the `hit` block's own fall
        # through lands on `end` and not on the constant that overwrites it.
        # With the labels the other way round, every present needle came out
        # absent: the image was correct in every instruction and returned
        # FALSE for `"ell" in "hello"` on both backends. Measured, and it is
        # the reason this comment is here rather than a `b` nobody questions.
        self.asm.label(miss)
        self.asm.emit(encode_movz_wd_imm(0, 0))
        self._emit_b_to(end)
        self.asm.label(hit)
        self.asm.emit(encode_movz_wd_imm(0, 1))              # non-NULL → present
        self.asm.label(end)
        # The SP restore comes AFTER the constant materialisations, and those
        # are flag-free, so the result in X0 is the only thing anything
        # downstream reads. `not in` inverts HERE, once, rather than at each of
        # the exits — three inversions is three chances for one of them to be
        # the one that is missing.
        if invert:
            self.asm.emit(encode_cmp_xn_imm(0, 0))
            self.asm.emit(encode_cset_xd_cond(0, "eq"))
        _emit_add_imm(self.asm, 31, 31, 32)

    def _emit_string_addr(self, reg: int, label: str) -> None:
        """X{reg} = address of interned string `label` (ADRP+ADD)."""
        self.asm.emit_adrp_add(reg, label)

    def _emit_range_list(self, rargs: list) -> None:
        """Materialize range(...) as a list blob [count][i0…] in X0.

        Static when start/stop/step are all int literals; otherwise a
        runtime loop with a frame-safe cap (overflow → exit(1))."""
        start_e, stop_e, step_e = self._range_info(rargs)
        si = self._static_int(start_e)
        ti = self._static_int(stop_e)
        pi = self._static_int(step_e)
        if si is not None and ti is not None and pi is not None:
            if pi == 0:
                raise CodegenError("range() step must not be zero")
            vals = []
            v = si
            if pi > 0:
                while v < ti:
                    vals.append(v)
                    v += pi
            else:
                while v > ti:
                    vals.append(v)
                    v += pi
            n = len(vals)
            size = 8 * (1 + n)
            if self._list_cursor + size > self._blob_cap:
                raise CodegenError(M.frame_blob_refusal(
                    "a range() literal", self._list_cursor + size,
                    self._blob_cap))
            offset = self._list_cursor
            self._list_cursor += size
            self._emit_list_base(offset)
            self._emit_mov_imm("X10", n)
            self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
            for i, val in enumerate(vals):
                self._emit_mov_imm("X0", val)
                self._emit_list_base(offset)
                self._emit_blob_store(9, 8 * (i + 1), 0)
            self.asm.emit(encode_mov_zr_xn(0, 9))
            return
        # Dynamic: evaluate start/stop/step onto stack, loop, append.
        self._emit_expr(start_e)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # start
        self._emit_expr(stop_e)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # stop, start
        self._emit_expr(step_e)
        self.asm.emit(encode_stp_sp_pre(0, 2))          # step, stop, start
        elem_cap = max(1, min(
            256, (self._blob_cap - self._list_cursor - 8) // 8))
        nbytes = 8 + 8 * elem_cap
        if self._list_cursor + nbytes > self._blob_cap:
            raise CodegenError(
                f"range() exceeds the formal frame "
                f"({self._list_cursor + nbytes} > {self._blob_cap} bytes)")
        offset = self._list_cursor
        self._list_cursor += nbytes
        self._emit_list_base(offset)
        self._emit_mov_imm("X10", 0)
        self.asm.emit(encode_str_xt_xn_imm(10, 9, 0))
        # idx = start (X4), stop in X5, step in X6
        self.asm.emit(encode_ldr_xt_xn_imm(4, 31, 32))  # start
        self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 16))  # stop
        self.asm.emit(encode_ldr_xt_xn_imm(6, 31, 0))   # step
        # step == 0 → exit(1)
        self.asm.emit(encode_cmp_xn_imm(6, 0))
        self.asm.emit(encode_cset_xd_cond(0, "eq"))
        self._while_counter += 1
        zstep = f"{self.func_name}_rsz{self._while_counter}"
        zok = f"{self.func_name}_rsk{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(zstep, here_offset=-4)
        self._emit_b_to(zok)
        self.asm.label(zstep)
        self._emit_exit(1)
        self.asm.label(zok)
        # loop
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        start_label = f"{fn}_rl{wid}_start"
        step_label = f"{fn}_rl{wid}_step"
        end_label = f"{fn}_rl{wid}_end"
        oob = f"{fn}_rl{wid}_oob"
        oob_end = f"{fn}_rl{wid}_oe"
        # determine loop condition by step sign (runtime branch once)
        # We re-check each iteration: if step > 0 use lt, else gt.
        self.asm.label(start_label)
        self.asm.emit(encode_cmp_xn_imm(6, 0))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))     # 1 if step < 0
        self._while_counter += 1
        neg = f"{fn}_rn{self._while_counter}"
        pos = f"{fn}_rp{self._while_counter}"
        after = f"{fn}_ra{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(neg, here_offset=-4)
        # step >= 0: continue while idx < stop
        self.asm.emit(encode_cmp_xn_xm(4, 5))
        self.asm.emit(encode_cset_xd_cond(0, "lt"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(after, here_offset=-4)
        self._emit_b_to(end_label)
        self.asm.label(neg)
        # step < 0: continue while idx > stop
        self.asm.emit(encode_cmp_xn_xm(4, 5))
        self.asm.emit(encode_cset_xd_cond(0, "gt"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(after, here_offset=-4)
        self._emit_b_to(end_label)
        self.asm.label(after)
        # append idx if count < elem_cap
        self._emit_list_base(offset)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))
        self.asm.emit(encode_cmp_xn_imm(1, elem_cap))
        self.asm.emit(encode_cset_xd_cond(0, "cs"))
        self.asm.emit(encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(oob, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(2, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(2, 2, 1))
        self.asm.emit(encode_str_xt_xn_imm(4, 2, 0))
        self.asm.emit(encode_add_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 9, 0))
        self.asm.label(step_label)
        self.asm.emit(encode_add_xd_xn_xm(4, 4, 6))     # idx += step
        self._emit_b_to(start_label)
        self.asm.label(end_label)
        # Drop step/stop/start BEFORE materialising the result. `ldp_sp_post`
        # writes X0 and X1, so computing the blob base into X0 first and
        # popping afterwards returned the loop's `start` (0 for range(n))
        # instead of the blob address. Every consumer of a range() value —
        # including the comprehension generator, which stores the address as
        # its loop bound and then does `ldr xN, [xBound]` — therefore read
        # through a null pointer and the program died with SIGSEGV, or
        # silently walked whatever was at address 0.
        self.asm.emit(encode_ldp_sp_post(0, 31))        # drop step/stop/start
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self.asm.emit(encode_ldp_sp_post(0, 31))
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, 9))
        self._emit_b_to(oob_end)
        self.asm.label(oob)
        self._emit_exit(1)
        self.asm.label(oob_end)

    def _emit_del(self, stmt) -> None:
        """`del target…` — list index/slice remove, dict key shift-delete.

        Bare Ident/Member del is a no-op (no GC; SRA slots persist).

        The SubscriptExpr arm below used to sit UNDER the SliceExpr arm's
        `continue`, so every subscript target fell off the end of the loop body
        and emitted no instructions at all: `del lst[0]` and `del lst[1:3]`
        built, ran, exited 0, and removed nothing, on both list and dict
        (`len(a)` still 3, `a[0]` still 10). A silent no-op where the source
        says "remove" is the one outcome this backend may not produce, and the
        four `_emit_del_*` helpers it needed were dead code behind that one
        `continue` — written, reviewed, and stranded.

        A multi-element subscript index is refused BEFORE the branches below,
        for the same reason: `del a[i, j]` is not one of the three lowered
        shapes, and the refusal belongs where the shape is still visible.

        The shapes this cannot lower are refused through the shared
        `M.del_refusal`, so this backend and its x86-64 twin say the same
        words about the same source."""
        for target in stmt.targets:
            if isinstance(target, (F.IdentExpr, F.MemberExpr)):
                continue
            if isinstance(target, F.SubscriptExpr) and (
                    M.is_multi_index(target.index)
                    or M.is_mlir_template(target)):
                # The dict-known container key falls through to
                # `_emit_del_dict_key`, which materialises the needle and
                # compares element-wise at run time — the same admission
                # placement and the dict scan ask, so `del` cannot disagree
                # with a read of the same key. An inadmissible spelling
                # (a nested-container or float element) keeps its refusal.
                if (M.is_multi_index(target.index)
                        and not M.is_mlir_template(target)
                        and self._is_dict_subscript(target.obj)
                        and M.container_key_is_admissible(target.index)
                        and M.dict_scan_keys_are_containers(
                            self._vkinds, target.obj)):
                    pass
                elif (M.is_multi_index(target.index)
                        and not M.is_mlir_template(target)
                        and self._is_dict_subscript(target.obj)
                        and M.container_key_is_admissible(target.index)):
                    # Dict-known and admissible, but the del scan would
                    # dereference a candidate this function cannot
                    # establish is a blob (see `_emit_dict_lookup_addr`).
                    raise CodegenError(M.container_key_candidate_refusal(
                        M.spelled(target.obj), M.spelled(target.index)))
                else:
                    why = M.multi_index_refusal_for(
                        target, self._is_dict_subscript(target.obj),
                        self._functions, self._structs)
                    raise CodegenError(
                        f"del {why}" if why is not None else
                        "del on a subscript with a tuple index is not supported "
                        "on the formal arm64 path")
            # A `del` from a DICT inside a walk over it changes the size
            # unconditionally, so whether CPython would accept the program is
            # decidable while emitting — unlike the store's INSERT arm, which
            # asks the same rule at run time (`dict_walk_mutation_message`).  A
            # `del` from a LIST inside the walk is not refused: CPython permits
            # it and this path agrees.
            if isinstance(target, F.SubscriptExpr):
                walk = M.del_during_walk_refusal(
                    M.spelled(target.obj),
                    self._is_dict_subscript(target.obj),
                    self._for_list_depth)
                if walk is not None:
                    raise CodegenError(walk)
            why = M.del_refusal(
                target,
                self._is_string_subscript(target.obj)
                if isinstance(target, F.SubscriptExpr) else False,
                self._del_base_is_pointer(target))
            if why is not None:
                raise CodegenError(why)
            if isinstance(target, F.SliceExpr):
                self._emit_del_slice(target)
                continue
            if isinstance(target, F.SubscriptExpr):
                if self._is_dict_subscript(target.obj):
                    self._emit_del_dict_key(target)
                    continue
                if isinstance(target.index, F.SliceExpr):
                    self._emit_del_slice_index(target)
                    continue
                self._emit_del_list_index(target)
                continue
            # Dict/list slot behind a bare MemberExpr base is handled
            # above via _member_slot_key; unknown shapes fall through.
            raise CodegenError(
                f"unsupported del target on the formal arm64 path "
                f"(got {type(target).__name__})")

    def _del_base_is_pointer(self, target) -> bool:
        """Whether `target`'s base is a POINTER rather than a container.

        The READ path's own question — `subscript_base_lowering`, which answers
        `"load"` for a pointer whose pointee width this module established —
        asked here so `del` over a `Pointer` is refused instead of taking the
        buffer's first word for a count. A `SliceExpr` target has the same base
        as a subscript, and `del p[0:2]` is the same mistake with two bounds.
        """
        obj = getattr(target, "obj", None)
        if obj is None:
            return False
        shape, _width, _signed, _why = M.subscript_base_lowering(
            self._cur_fn, obj, self._structs, self._functions, self._structs)
        return shape == "load"

    def _emit_del_list_index(self, target) -> None:
        """`del lst[i]` / `del obj.attr[i]` — shift left, count-- (OOB → exit).

        Base may be IdentExpr or an IdentExpr-rooted MemberExpr (SRA slot);
        evaluated once via `_emit_expr` into X10 after the bounds-checked
        element address is pushed."""
        if not isinstance(target.obj, (F.IdentExpr, F.MemberExpr)):
            raise CodegenError(
                "del on a non-name list is not supported on the formal "
                "arm64 path")
        self._emit_subscript_addr(target)   # X0 = &elem (bounds-checked)
        self.asm.emit(encode_stp_sp_pre(0, 2))  # elem addr
        self._emit_expr(target.obj)
        self.asm.emit(encode_mov_zr_xn(10, 0))  # X10 = base
        self.asm.emit(encode_ldr_xt_xn_imm(1, 10, 0))  # count
        # i = (elem - (base+8)) / 8
        self.asm.emit(encode_ldr_xt_xn_imm(0, 31, 0))  # elem addr
        self.asm.emit(encode_add_xd_xn_imm(2, 10, 8))
        self.asm.emit(encode_sub_xd_xn_xm(0, 0, 2))
        self.asm.emit(encode_lsr_xd_xn_imm(0, 0, 3))
        # shift elements [i+1, count) → [i, count-1)
        self.asm.emit(encode_add_xd_xn_imm(3, 0, 1))  # j = i+1
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop = f"{fn}_dls{wid}"
        endl = f"{fn}_dle{wid}"
        self.asm.label(loop)
        # `CBNZ` and not `CBZ`: the exit is the `>= count` case, and the
        # scanner in `_emit_dict_lookup_addr` spells the same test the same
        # way. With `CBZ` the loop left before its own body on every
        # iteration, so the count came down and the elements did not move —
        # `del a[0]` on `[10, 20, 30]` printed `2 10`, which is a shorter
        # list rather than a removal. Invisible until now only because
        # nothing reached this function (see `_emit_del`).
        self.asm.emit(encode_cmp_xn_xm(3, 1))
        self.asm.emit(encode_cset_xd_cond(4, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(endl, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(5, 10, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(5, 5, 3))
        self.asm.emit(encode_ldr_xt_xn_imm(6, 5, 0))
        self.asm.emit(encode_sub_xd_xn_imm(5, 5, 8))
        self.asm.emit(encode_str_xt_xn_imm(6, 5, 0))
        self.asm.emit(encode_add_xd_xn_imm(3, 3, 1))
        self._emit_b_to(loop)
        self.asm.label(endl)
        self.asm.emit(encode_sub_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 10, 0))
        self.asm.emit(encode_ldp_sp_post(0, 1))

    def _emit_del_dict_key(self, target) -> None:
        """`del d[k]` / `del obj.d[k]` — shift-delete; missing → exit(1),
        WITH A DIAGNOSTIC.

        The exit status is right — deleting a key that is not there is a
        `KeyError` in CPython and there is no value to invent — but it was
        silent, and a silent exit cannot be told from an assert, a divide by
        zero or a crash.  Measured on this tree, both backends: `del d["a"]`
        twice, the second of which misses, exits 1 with nothing on stdout and
        nothing on stderr.  `model.dict_lookup_miss_message` is the same
        sentence a READ's miss now says, for the same reason: it is one rule
        ("that key is not in that dict") at two sites.
        """
        if not isinstance(target.obj, (F.IdentExpr, F.MemberExpr)):
            raise CodegenError(
                "del on a non-name dict is not supported on the formal "
                "arm64 path")
        base_name = (target.obj.name if isinstance(target.obj, F.IdentExpr)
                     else _member_slot_key(target.obj))
        if base_name is None:
            raise CodegenError(
                "del on a non-name dict is not supported on the formal "
                "arm64 path")
        self._emit_expr(target.index)
        self.asm.emit(encode_stp_sp_pre(0, 2))  # key
        self._load_var(base_name, 9)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 9, 0))  # count
        self.asm.emit(encode_movz_wd_imm(2, 0))       # i = 0
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        loop = f"{fn}_ddk{sid}"
        miss = f"{fn}_ddm{sid}"
        found = f"{fn}_ddf{sid}"
        shift = f"{fn}_dds{sid}"
        shd = f"{fn}_ddd{sid}"
        end = f"{fn}_dde{sid}"
        self.asm.label(loop)
        self.asm.emit(encode_cmp_xn_xm(2, 1))
        self.asm.emit(encode_cset_xd_cond(3, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(miss, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_imm(5, 2, 0))
        self.asm.emit(encode_add_xd_xn_xm_lsl4(4, 4, 5))
        self.asm.emit(encode_ldr_xt_xn_imm(4, 4, 0))  # pair key
        _del_elems = M.container_key_elements(target.index)
        # A name-bound blob needle takes the run-time-count compare under
        # the same two gates as the lookup scan (the dict scan's own
        # admission, asked at `_emit_del` for the literal spelling).
        _del_dyn = (_del_elems is None
                    and M.dict_scan_keys_are_containers(self._vkinds,
                                                        target.obj)
                    and M.container_name_needle_is_blob(self._vkinds,
                                                        target.index))
        if _del_elems is not None or _del_dyn:
            # Container key: element-wise at run time against the
            # materialised needle at [SP+0], the dict scan's own compare.
            # X5 is the result word; the helper touches X10-X13 only (the
            # dyn form widens that to X14/X15 for its element temps).
            if _del_elems is not None:
                self._emit_key_blob_eq(len(_del_elems), 4, 5)
            else:
                self._emit_key_blob_eq_dyn(4, 5)
            self.asm.emit(encode_cbnz_xn(0, 5))
        else:
            self.asm.emit(encode_ldr_xt_xn_imm(5, 31, 0))  # want key
            self.asm.emit(encode_cmp_xn_xm(4, 5))
            self.asm.emit(encode_cset_xd_cond(4, "eq"))
            self.asm.emit(encode_cbnz_xn(0, 4))
        self.asm.emit_label_rel(found, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(2, 2, 1))
        self._emit_b_to(loop)
        self.asm.label(found)
        # shift pairs [i+1, count) → [i, count-1); count--
        self.asm.emit(encode_add_xd_xn_imm(2, 2, 1))  # j = i+1
        self.asm.label(shift)
        # `CBNZ`, matching the scan loop above: `j >= count` is the exit.
        self.asm.emit(encode_cmp_xn_xm(2, 1))
        self.asm.emit(encode_cset_xd_cond(3, "ge"))
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(shd, here_offset=-4)
        self.asm.emit(encode_add_xd_xn_imm(4, 9, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl4(4, 4, 2))
        self.asm.emit(encode_ldr_xt_xn_imm(5, 4, 0))
        self.asm.emit(encode_ldr_xt_xn_imm(6, 4, 8))
        self.asm.emit(encode_sub_xd_xn_imm(4, 4, 16))
        self.asm.emit(encode_str_xt_xn_imm(5, 4, 0))
        self.asm.emit(encode_str_xt_xn_imm(6, 4, 8))
        self.asm.emit(encode_add_xd_xn_imm(2, 2, 1))
        self._emit_b_to(shift)
        self.asm.label(shd)
        self.asm.emit(encode_sub_xd_xn_imm(1, 1, 1))
        self.asm.emit(encode_str_xt_xn_imm(1, 9, 0))
        self.asm.emit(encode_ldp_sp_post(0, 1))
        self._emit_b_to(end)
        self.asm.label(miss)
        self._emit_stop_diagnostic(M.dict_lookup_miss_message(
            base_name or "<expr>", M.spelled(target.index)))
        self._emit_exit(1)
        self.asm.label(end)

    def _emit_del_slice(self, target) -> None:
        """`del obj[a:b]` bare SliceExpr — range remove on a list name/slot."""
        if not isinstance(target.obj, (F.IdentExpr, F.MemberExpr)):
            raise CodegenError(
                "del slice on a non-name list is not supported on the "
                "formal arm64 path")
        key = (target.obj.name if isinstance(target.obj, F.IdentExpr)
               else _member_slot_key(target.obj))
        if key is None:
            raise CodegenError(
                "del slice on a non-name list is not supported on the "
                "formal arm64 path")
        self._emit_del_list_range(key, target.start, target.stop,
                                  target.step)

    def _emit_del_slice_index(self, target) -> None:
        """`del obj[i:j]` SubscriptExpr with SliceExpr index."""
        sl = target.index
        if sl.step is not None:
            raise CodegenError(
                "del slice with step is not supported on the formal arm64 "
                "path")
        if not isinstance(target.obj, (F.IdentExpr, F.MemberExpr)):
            raise CodegenError(
                "del slice on a non-name list is not supported on the "
                "formal arm64 path")
        key = (target.obj.name if isinstance(target.obj, F.IdentExpr)
               else _member_slot_key(target.obj))
        if key is None:
            raise CodegenError(
                "del slice on a non-name list is not supported on the "
                "formal arm64 path")
        self._emit_del_list_range(key, sl.start, sl.stop, None)

    def _emit_del_list_range(self, name: str, start, stop, step) -> None:
        """Remove [start, stop) from list `name` (memmove tail + count).

        Bounds are Python-normalized: a negative bound gains the count, one
        still negative after that clamps to 0, `stop` clamps to
        [start, count], and start >= stop removes nothing. Callers reject a
        step.

        TWO THINGS THIS FUNCTION HAD WRONG, both of them measured, and both of
        them invisible while the function was unreachable.

        **The branches were backwards.** Each test is spelled
        `cset X3, <cond>` then a `CBZ`/`CBNZ X3` that `emit_label_rel` points
        at the SKIP label — so the body runs when the condition is TRUE. The
        previous version wrapped that in an extra unconditional `encode_b(0)`,
        which inverts it: with `cset X3, lt` and `CBNZ X3, #0` followed by
        `B <clamp-to-zero>`, a NON-negative bound went to the clamp and a
        negative one was wrapped. So `del lst[1:3]` normalized `start` to 0
        and then `stop = max(stop, start)` took it the other way, `n_del`
        came out 0, and the list was unchanged — the silent no-op this whole
        construct is about, reached for a second time and by a different
        route. `_emit_slice_store` above is the same normalization written the
        other way round, and that one works.

        **The base and the count were live across the bound EXPRESSIONS.**
        `X10` (base) and `X1` (count) were loaded first and the bounds were
        evaluated afterwards, and a bound is where a call, a nested
        subscript or a blob materialization runs — any of which writes
        scratch registers. They are pushed here instead, and the copy loop
        reloads them, which costs two loads and removes the question.
        """
        if step is not None:
            raise CodegenError(
                "del slice with step is not supported on the formal arm64 "
                "path")
        self._load_var(name, 10)                       # X10 = base
        self.asm.emit(encode_ldr_xt_xn_imm(1, 10, 0))  # X1 = count
        self.asm.emit(encode_stp_sp_pre(1, 31))        # [SP+0] count
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        # --- start index → X2 ---
        # ALWAYS pushed, omitted bound included: the count sits at [SP+16]
        # once start is on the stack, and a conditional push would make every
        # later offset conditional too (`del lst[:2]` read the count out of
        # the slot `start` had not taken and removed nothing).
        if start is None:
            self.asm.emit(encode_movz_wd_imm(2, 0))
        else:
            self._emit_expr_to(start, "X2")
            self._emit_slice_bound_normalize(2, 0)
        self.asm.emit(encode_stp_sp_pre(2, 31))         # [SP+0] start
        # --- stop index → X4 ---
        if stop is None:
            self.asm.emit(encode_ldr_xt_xn_imm(4, 31, 16))   # stop = count
        else:
            self._emit_expr_to(stop, "X4")
            self._emit_slice_bound_normalize(4, 16)
            self.asm.emit(encode_ldr_xt_xn_imm(2, 31, 0))    # start
        # stop = min(stop, count)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 31, 16))  # X1 = count
        self.asm.emit(encode_cmp_xn_xm(4, 1))
        self.asm.emit(encode_cset_xd_cond(3, "hi"))      # 1 when stop > count
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(f"{fn}_dru{wid}", here_offset=-4)
        self.asm.emit(encode_mov_zr_xn(4, 1))           # stop = count
        self.asm.label(f"{fn}_dru{wid}")
        # stop = max(stop, start)  (empty when stop <= start)
        self.asm.emit(encode_cmp_xn_xm(4, 2))
        self.asm.emit(encode_cset_xd_cond(3, "lt"))      # 1 when stop < start
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(f"{fn}_drv{wid}", here_offset=-4)
        self.asm.emit(encode_mov_zr_xn(4, 2))           # stop = start
        self.asm.label(f"{fn}_drv{wid}")
        # n_del = stop - start; if 0 → done
        self.asm.emit(encode_sub_xd_xn_xm(5, 4, 2))
        self.asm.emit(encode_cmp_xn_imm(5, 0))
        self.asm.emit(encode_cset_xd_cond(3, "eq"))
        self._while_counter += 1
        dskip = f"{fn}_drs{self._while_counter}"
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(dskip, here_offset=-4)
        # The bounds may have clobbered the base and the count; both are on the
        # stack, so reload rather than trust the registers.
        self._load_var(name, 10)
        self.asm.emit(encode_ldr_xt_xn_imm(1, 10, 0))
        # copy [stop, count) → [start, start + (count - stop))
        self.asm.emit(encode_mov_zr_xn(6, 4))             # j = stop
        self._while_counter += 1
        mloop = f"{fn}_drm{self._while_counter}"
        mend = f"{fn}_dre{self._while_counter}"
        self.asm.label(mloop)
        self.asm.emit(encode_cmp_xn_xm(6, 1))
        self.asm.emit(encode_cset_xd_cond(3, "ge"))      # 1 when j >= count
        self.asm.emit(encode_cbnz_xn(0, 3))
        self.asm.emit_label_rel(mend, here_offset=-4)
        self.asm.emit(encode_sub_xd_xn_xm(7, 6, 4))       # j - stop
        self.asm.emit(encode_add_xd_xn_xm(7, 7, 2))       # + start
        self.asm.emit(encode_add_xd_xn_imm(0, 10, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(0, 0, 6))
        self.asm.emit(encode_ldr_xt_xn_imm(0, 0, 0))
        self.asm.emit(encode_add_xd_xn_imm(8, 10, 8))
        self.asm.emit(encode_add_xd_xn_xm_lsl3(8, 8, 7))
        self.asm.emit(encode_str_xt_xn_imm(0, 8, 0))
        self.asm.emit(encode_add_xd_xn_imm(6, 6, 1))
        self._emit_b_to(mloop)
        self.asm.label(mend)
        self.asm.emit(encode_sub_xd_xn_xm(1, 1, 5))       # count -= n_del
        self.asm.emit(encode_str_xt_xn_imm(1, 10, 0))
        self.asm.label(dskip)
        # pop start and count — on BOTH paths, `dskip` included, because the
        # push above is unconditional and a pop that only sometimes happens is
        # a stack that only sometimes comes back.
        self.asm.emit(encode_ldp_sp_post(2, 31))
        self.asm.emit(encode_ldp_sp_post(1, 31))

    def _emit_slice_bound_normalize(self, reg: int, count_off: int) -> None:
        """Python's negative-index rule for one slice bound, in `reg`.

        A negative bound gains the count; one still negative after that
        clamps to 0, because `del lst[-99:2]` on a four-element list removes
        two elements and not the whole list. `count_off` is the byte offset
        from SP of the count pushed by the caller, so this is safe to run
        between two bound EXPRESSIONS — which may write any scratch register.

        The idiom is `_emit_slice_store`'s, which is the one in this file that
        runs: `cset` the condition, `CBZ` past the body, and point the `CBZ`
        at the label after it. Everything about `del` that was wrong was this
        shape spelled the other way round.
        """
        self._while_counter += 1
        w = self._while_counter
        fn = self.func_name
        wrapped = f"{fn}_drw{w}"
        clamped = f"{fn}_drcl{w}"
        self.asm.emit(encode_cmp_xn_imm(reg, 0))
        self.asm.emit(encode_cset_xd_cond(3, "lt"))
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(wrapped, here_offset=-4)
        self.asm.emit(encode_ldr_xt_xn_imm(17, 31, count_off))   # X17 = count
        self.asm.emit(encode_add_xd_xn_xm(reg, reg, 17))
        self.asm.label(wrapped)
        self.asm.emit(encode_cmp_xn_imm(reg, 0))
        self.asm.emit(encode_cset_xd_cond(3, "lt"))
        self.asm.emit(encode_cbz_xn(0, 3))
        self.asm.emit_label_rel(clamped, here_offset=-4)
        self.asm.emit(encode_movz_wd_imm(reg, 0))
        self.asm.label(clamped)

    def _require_set_word_element(self, el) -> None:
        """Refuse a set element whose equality is not a word comparison.

        Eligible: an integer/bool, a string LITERAL (interned by content), and
        an unclassified word that is a plain name (the corpus's unannotated
        integer parameter). Refused: a float, a string that is not a literal
        (possibly computed, hence not interned), anything else unclassified."""
        if isinstance(el, F.FloatLiteral):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "float"))
        if isinstance(el, F.StringLiteral):
            return
        kind = self._expr_str_kind(el)
        if kind == "str" or (kind is None and not isinstance(
                el, (F.IntLiteral, F.BoolLiteral, F.IdentExpr))):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), kind))

    def _emit_deduped_set(self, expr, kept, dropped) -> None:
        """A set literal whose element words are known at compile time: the
        list blob of its distinct elements. The capacity the append scan found
        is keyed by the SET node, so it is carried to the replacement list."""
        if not dropped:
            self._emit_list(expr)
            return
        lst = F.ListExpr(elements=kept, line=expr.line, col=expr.col)
        cap = self._list_caps.get(id(expr))
        if cap is not None:
            self._list_caps[id(lst)] = cap
        try:
            self._emit_list(lst)
        finally:
            self._list_caps.pop(id(lst), None)

    def _emit_set_literal(self, expr: F.SetExpr) -> None:
        """Set literal with runtime deduplication for non-canonical elements."""
        if self._compr_reloc:
            raise CodegenError(M.set_runtime_element_refusal_in_comprehension(
                M.spelled(expr)))
        has_star = any(isinstance(el, F.UnaryOp) and el.op == "*"
                       for el in expr.elements)
        if has_star:
            raise CodegenError("star unpack in set literal not supported")
        n = len(expr.elements)
        cap = max(n, self._list_caps.get(id(expr), n))
        size = 8 * (1 + cap)
        if self._list_cursor + size > self._blob_cap:
            raise CodegenError(M.frame_blob_refusal(
                "a set literal", self._list_cursor + size, self._blob_cap))
        offset = self._list_cursor
        self._list_cursor += size
        self._materialised[id(expr)] = (offset, size)

        base_reg = 9
        count_reg = 2
        elem_reg = 0
        found_reg = 3
        self._emit_list_base(offset)
        self._emit_mov_imm(f"X{count_reg}", 0)
        self.asm.emit(encode_str_xt_xn_imm(count_reg, base_reg, 0))
        for i, el in enumerate(expr.elements):
            self._require_set_word_element(el)
            # Evaluate element
            self._emit_expr(el)  # result in elem_reg (X0)
            # Reload base and count
            self._emit_list_base(offset)
            self.asm.emit(encode_ldr_xt_xn_imm(count_reg, base_reg, 0))
            # Check if contains
            self._emit_set_contains(base_reg, count_reg, elem_reg, found_reg)
            self._while_counter += 1
            skip = f"{self.func_name}_sls{self._while_counter}_{i}"
            # if found, skip insertion
            self.asm.emit(encode_cbnz_xn(0, found_reg))
            self.asm.emit_label_rel(skip, here_offset=-4)
            # Not found - insert (use X10 which is clobbered by set_contains but we don't need old value)
            self._emit_list_base(offset)
            self.asm.emit(encode_ldr_xt_xn_imm(count_reg, base_reg, 0))
            # store at base+8 + 8*count
            self.asm.emit(encode_add_xd_xn_imm(10, base_reg, 8))
            self.asm.emit(encode_add_xd_xn_xm_lsl3(10, 10, count_reg))
            self.asm.emit(encode_str_xt_xn_imm(elem_reg, 10, 0))
            # increment count
            self.asm.emit(encode_add_xd_xn_imm(count_reg, count_reg, 1))
            self._emit_list_base(offset)
            self.asm.emit(encode_str_xt_xn_imm(count_reg, base_reg, 0))
            self.asm.label(skip)
        self._emit_list_base(offset)
        self.asm.emit(encode_mov_zr_xn(0, base_reg))



    def _emit_malloc(self, size: int) -> int:
        """Allocate memory using heap_malloc (exported from heap host module), return pointer in X16.
        Returns 0 on failure.
        """
        # Align size to 16 bytes for proper alignment of closure structs
        size = (size + 15) & ~15
        
        # Move size to X0 (first argument for heap_malloc)
        self._emit_mov_imm("X0", size)
        
        # Call heap_malloc via extern call
        self._emit_extern_call("heap_malloc", total=1)
        
        # Result is in X0, move to X16
        self.asm.emit(encode_mov_zr_xn(16, 0))
        return 16  # X16 holds the pointer

    def _emit_env_allocation(self, capture_names: list) -> int:
        """Allocate and initialize environment struct for captured variables.
        Returns register number holding pointer to environment struct, or 0 on failure.
        """
        if not capture_names:
            return 0
        
        # Environment struct layout: [var1, var2, ...] (each 8 bytes)
        env_size = len(capture_names) * 8
        env_ptr_reg = self._emit_malloc(env_size)
        if env_ptr_reg == 0:
            return 0
        
        # env_ptr is in X16 (returned by _emit_malloc)
        # Initialize each captured variable
        for i, cname in enumerate(capture_names):
            # Load the captured variable's value from current frame
            # Use _load_var which correctly handles register homes, spills, and frame slots
            self._load_var(cname, 0)
            
            # Store at offset i*8 in environment
            # env_ptr is in X16, value is in X0
            offset = i * 8
            self.asm.emit(encode_str_xt_xn_imm(0, 16, offset))
        
        return 16  # Return env_ptr register (X16)

    def _emit_closure_creation(self, lam_name: str, lam_expr: F.LambdaExpr) -> None:
        """Create a closure struct for a capturing lambda and return its address in X0.
        
        Closure layout (16 bytes):
        [0]: code_ptr (Pointer[UInt8]) - function entry point
        [8]: env_ptr  (Pointer[UInt8]) - captured environment
        
        The environment is allocated on the heap and contains captured variables.
        """
        # Prevent double emission in two-pass compilation
        if getattr(self, "_closure_emitted", None) is None:
            self._closure_emitted = set()
        if lam_name in self._closure_emitted:
            return
        self._closure_emitted.add(lam_name)
        
        lam_func = self._functions.get(lam_name)
        if not lam_func:
            self.asm.emit(encode_movz_wd_imm(0, 0))
            return
        
        capture_names = getattr(lam_func, "_capture_names", [])
        if not capture_names:
            # Non-capturing lambda, just return function address
            self.asm.emit_adrp_add(0, lam_name)
            return
        
        # Single allocation for closure + environment
        # Layout: [code_ptr (8), env_ptr (8), captured_var_0 (8), captured_var_1 (8), ...]
        # env_ptr points to the captured_vars section (offset 16)
        num_captures = len(capture_names)
        total_size = 16 + num_captures * 8
        # Align to 16 bytes
        total_size = (total_size + 15) & ~15
        
        closure_ptr_reg = self._emit_malloc(total_size)
        if closure_ptr_reg == 0:
            self.asm.emit(encode_movz_wd_imm(0, 0))
            return
        
        # Check for NULL pointer from malloc
        self._if_counter += 1
        malloc_fail_label = f"malloc_fail_{self._if_counter}"
        self.asm.emit(encode_cbz_xn(0, 16))
        self.asm.emit_label_rel(malloc_fail_label, here_offset=-4)
        # malloc failed - call exit(1)
        self._emit_mov_imm("X0", 1)
        self._emit_extern_call("exit", total=1)
        self.asm.label(malloc_fail_label)
        
        # closure_ptr is in X16
        # Store code pointer at offset 0
        self.asm.emit_adrp_add(1, lam_name)
        self.asm.emit(encode_str_xt_xn_imm(1, 16, 0))
        
        # Compute env_ptr = closure_ptr + 16 (points to captured variables)
        # Store env_ptr at offset 8
        self.asm.emit(encode_add_xd_xn_imm(1, 16, 16))
        self.asm.emit(encode_str_xt_xn_imm(1, 16, 8))
        
        # Initialize captured variables at offsets 16, 24, 32, ...
        for i, cname in enumerate(capture_names):
            self._load_var(cname, 0)
            offset = 16 + i * 8
            self.asm.emit(encode_str_xt_xn_imm(0, 16, offset))
        
        # Return closure pointer in X0
        self.asm.emit(encode_mov_zr_xn(0, 16))

def _always_returns(stmts: list) -> bool:
    """Whether a statement list provably returns on every path.

    ITERATIVE over the sibling stream, recursive only into the branches of a
    compound statement.  That split is not a style choice: the previous
    version recursed once per SIBLING (`return _always_returns(rest)`), so a
    function of N statements needed N Python frames and a straight-line
    `main` of a little over a thousand statements died with a bare
    `RecursionError` — the whole diagnostic, naming a function whose name
    says nothing about the program.  A generated program is exactly that
    shape (a few hundred `printf` calls in one function), and the sibling
    count is unbounded where the block NESTING depth is not, so the limit
    was an artefact of the walk rather than a property of the analysis.

    The predicate is unchanged, statement for statement: a `return` answers
    True; an `if` answers True when every one of its branches does, and
    otherwise falls through to the statements after it; a loop always falls
    through, because its body may not run.  An `if` with neither `elif`s nor
    an `else` has one branch, cannot answer for all of them, and falls
    through — which is why the branch count is the test, and why an EMPTY
    `else_body` (`[]`, not `None`) is still no `else`."""
    cur = stmts or []
    i, n = 0, len(cur)
    while i < n:
        st = cur[i]
        i += 1
        if isinstance(st, F.ReturnStmt):
            return True
        if isinstance(st, F.IfStmt):
            branches = [st.then_body]
            branches += [b for _c, b in (st.elifs or [])]
            if st.else_body:
                branches.append(st.else_body)
            # Fewer than two branches: the `if` can fall through, so it says
            # nothing about the statements after it — the same answer the
            # recursive walk gave, reached a different way.
            if len(branches) >= 2 and all(_always_returns(b) for b in branches):
                # All branches return — but statements after the if still
                # matter, and a list that ends here has reached its end.
                if i >= n:
                    return True
        # A loop, an `if` that falls through, and anything else all answer
        # the same question: is there a `return` later in this list?
    return False


def _reg_num(reg: str) -> int:
    reg = reg.upper()
    _regs = {
        "X0": 0, "X1": 1, "X2": 2, "X3": 3, "X4": 4, "X5": 5, "X6": 6, "X7": 7,
        "X8": 8, "X9": 9, "X10": 10, "X11": 11, "X12": 12, "X13": 13, "X14": 14,
        "X15": 15, "X16": 16, "X17": 17, "X18": 18, "X19": 19, "X20": 20,
        "X21": 21, "X22": 22, "X23": 23, "X24": 24, "X25": 25, "X26": 26,
        "X27": 27, "X28": 28, "X29": 29, "X30": 30,
        "X31": 31, "SP": 31, "XZR": 31, "WZR": 31,
    }
    if reg not in _regs:
        raise ValueError(f"Unknown register: {reg}")
    return _regs[reg]
