#!/usr/bin/env python3
"""x86-64 code generator for the formal path — consumes fire_compiler's AST.

Maps fire_compiler nodes (the project's real AST; fire_compiler.py is the
single source of truth) to x86-64 machine code, using the System V AMD64
integer convention so the extern path needs no thunk:
- arguments: RDI, RSI, RDX, RCX, R8, R9
- return value: RAX
- locals: RBX, R12, R13, R14, R15 (callee-saved), overflow to RBP-relative
  spill slots
- expression temporaries: RAX (result), R10/R11 (scratch), RDX:RAX for the
  one-operand divide forms
- frame pointer: RBP; the stack grows down

Ported from /Users/mrs/net/chatgpt/claude/formal/compiler/codegen.py (the toy
formal compiler's x86-64 backend) and re-targeted from that project's mini-AST
onto fire_compiler nodes, mirroring formal/arm64_codegen.py's structure and
its `compile()` contract. That toy's register handling collapsed every local
onto RBX and its variable reads returned the last assignment rather than the
named one; the register allocation here is the same shape the arm64 backend
uses (locals in callee-saved registers, spill slots past the fifth).

Scope: the integer/boolean surface — literals, variables, the arithmetic and
bitwise operators, comparisons and compare chains, short-circuit and/or,
if/elif/else, while, for over range(), break/continue, augmented assignment,
recursion, and calls out to externs. Container and string values (lists,
dicts, sets, comprehensions, subscripts, slices, string literals) are NOT
lowered here: they need a heap/blob runtime that the toy x86-64 path never
had and that the proof model in lib/ProofLib.lean does not describe. They
raise CodegenError naming the construct rather than silently miscompiling.
"""

from formal.type_vocab import (IntType, DEFAULT_INT_TYPE, function_var_types,
                          common_type, infer_expr, resolve, cmp_signed,
                          parse_type_name, mask_of, TYPE_NAMES,
                          STRING_TYPE_NAMES, DICT_TYPE_NAMES,
                          DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES,
                          BOOL_TYPE_NAMES)
from formal.x86_64 import *  # noqa: F401,F403 — encoders, Reg, Assembler

import collections

import fire_compiler as F
import mojo.middle.comptime as comptime_eval
from formal import model as M
from formal import last_words as LW
from formal import monomorph
from formal.last_words import X8664LastWords
from formal.model import CodegenError, IDENTITY_TYPE_CTORS
from mojo.middle.boundnames import bound_names_in_order

# Bytes of stack the frame always reserves BELOW the spill slots: expression
# temporaries live in 16-byte slots (see _push_slot), and a function that used
# none would otherwise be sitting exactly at the spill area.
_TEMP_SLACK = 256

# Sizes of the push/pop slots the codegen uses. Both are 16 bytes so that RSP
# is 16-byte aligned at every point where a CALL can happen — the System V AMD64
# requirement, and the thing an SSE-using or variadic callee (a libc `printf`)
# will fault on if it is violated. A left operand or an argument therefore
# occupies a whole 16-byte slot, not 8: the low 8 bytes hold the value and the
# high 8 are padding.
_SLOT = 16

#: Linux `__NR_exit_group` on x86-64 (asm/unistd_64.h): the syscall the ELF
#: startup stub ends with. `exit_group` rather than `exit` (60) because it
#: is what the C library's `exit` issues on glibc — every thread of the
#: process leaves, which is the semantics the Mach-O `ret` path gets from
#: dyld calling `exit` on the way out. A named constant for the same reason
#: as arm64's `DARWIN_SYS_EXIT`: a raw `syscall` has no symbol to catch a
#: wrong number written out twice.
LINUX_SYS_EXIT_GROUP = 231

# How many incoming arguments this backend passes IN TOTAL — six in registers
# plus a stack area for the rest.  SysV AMD64 passes arguments 0..5 in
# RDI/RSI/RDX/RCX/R8/R9 and arguments 6 and up in the CALLER's frame at
# `[RSP + 0]`, `[RSP + 8]`, … as the callee enters, so a seventh argument is an
# ordinary load rather than a hole.  The refusal that used to sit at
# `len(ARG_REGS)` on both ends was true about the register count and wrong
# about the consequence: `fnmatch.mojo`'s `match_core(7)` — and every file that
# imports it — is a program this ABI can express.
#
# The bound is a FRAME bound and not an ABI one: every parameter past the sixth
# needs a home (a callee-saved register or a spill slot) and the spill area is
# finite.  Eighteen stack arguments is far past any call in this corpus and well
# inside `_TEMP_SLACK`, so the number is a backstop rather than a design choice.
# It is `formal/arm64_codegen.py`'s `_MAX_INCOMING_ARGS` and not a re-derivation:
# the two backends have to agree about how many arguments a function may take,
# because a source file that builds on one and not the other is the disagreement
# this project cannot have.
_MAX_INCOMING_ARGS = 24

# Where a STACK argument sits, relative to the frame pointer the callee's own
# prologue established: the saved RBP at `[RBP+0]`, the return address the CALL
# pushed at `[RBP+8]`, and the caller's outgoing area from there.  One
# definition, read by both ends of the convention — the callee that loads
# `[RBP + _STACK_ARG_OFF + 8k]` and the call site that stores to `[RSP + 8k]` at
# a moment when its own RSP is at the bottom of the reserved area — because two
# spellings of the same ABI number is one more thing to keep in step.
_STACK_ARG_OFF = 16

# Bytes of frame reserved for container blobs (list/tuple/dict pair blobs,
# comprehension results, slice views). A blob is [count:i64][element…], built
# in the frame rather than on a heap — formal has no allocator — and lives
# until the function returns. The cursor grows UP from the frame bottom (so a
# nested container sits above its parent, as in the arm64 backend) and is
# capped just below the spill/saved-register area.
#
# The VALUE is `formal/model.py::X86_64_CONTAINER_BUDGET`, next to arm64's
# `ARM64_CONTAINER_BUDGET`. It is 8x smaller and deliberately so: this region
# has to sit inside the frame this backend's own locals, spill area and
# receiver frames are laid out against, and raising it is a frame-layout change
# with a proof obligation on `lib/X86.lean`'s stack-floor and frame-bound
# lemmas. What the pair buys is `MIN`-of-the-two deciding anything that must
# hold on both machines — `formal/model.py::CONTAINER_BUDGET`.
_BLOB_BYTES = M.X86_64_CONTAINER_BUDGET

# The local a frame-returning function keeps the CALLER'S block address in.
# A name rather than a dedicated register, so the word goes through the same
# register-or-spill-slot home every other local has; the leading underscores
# keep it out of any name the source can spell, which matters because this
# backend's callee-saved set is only five registers wide and a reserved one
# would cost a local a register on every function.
_SRET_LOCAL = "__sret_block"

# The local a one-field MUTATOR keeps the ADDRESS of its caller's one-word cell
# in, for arm64's `_RECV_CELL_LOCAL` reason and the same three instructions'
# worth of work: the cell address has to survive from the prologue — where the
# receiver is read out of it — to every exit, where it is written back.
# `model.receiver_writeback_name` is the rule.
_RECV_CELL_LOCAL = "__receiver_cell"

# Condition-code pairs for the six comparisons, as (unsigned, signed) setcc
# mnemonics. The literal's type picks the row: `int` is unsigned 64-bit, so
# `n < 0` on an unannotated parameter is an unsigned comparison — the same
# lattice formal/type_vocab.py encodes and the arm64 backend follows.
_CMP_CONDS = {
    "<=": ("setbe", "setle"),
    "<": ("setb", "setl"),
    ">=": ("setae", "setge"),
    ">": ("seta", "setg"),
    "==": ("sete", "sete"),
    "!=": ("setne", "setne"),
    # Identity on the formal path is unboxed integer value equality (no heap
    # objects, no interning table) — same reading the arm64 backend uses.
    "is": ("sete", "sete"),
    "is not": ("setne", "setne"),
}
# ── IEEE-754 binary64 ─────────────────────────────────────────────────────
#
# A `double` is ONE 64-bit word holding its bit pattern, in the general register
# file between operations and in XMM0/XMM1 only ACROSS one.  XMM0..XMM7 are the
# whole reachable set and not an arbitrary cut: SysV AMD64 allocates variadic
# `double` arguments from exactly those eight, so the arithmetic registers and
# the call's floating arguments are the same eight.
#
# `UCOMISD` reports UNORDERED as `ZF=1 PF=1 CF=1`, which is what makes this
# table necessary rather than a re-spelling of `_CMP_CONDS`: `setb` and `setbe`
# are TRUE for a NaN and `sete` calls it equal to everything, so four of the six
# operators would be wrong. `LT` and `LE` are therefore read off the SWAPPED
# compare with the two unsigned conditions that are false for unordered
# (`seta`/`setae` read `CF=0`, and an unordered compare sets CF). `EQ` and `NE`
# have no such condition at all — one condition cannot read `ZF=1 and PF=0` —
# so they are the conjunction of two SETcc, which is what `_emit_float_cmp`
# emits and why it takes a reading rather than a mnemonic.
#
# The operand ORDER is `formal/model.py`'s decision (`float_comparison`), not
# this table's, so that arm64 and this backend cannot answer "what does `a > b`
# mean with a NaN in it" separately. Here it is re-applied on top, because
# `seta`/`setae` only read the swapped order; the net effect is that `>` and
# `<` emit the same instruction sequence modulo the SETcc, which is correct on
# both machines rather than a coincidence either.
X86_FLOAT_READINGS = {
    M.FLOAT_LT: ("seta", True),
    M.FLOAT_LE: ("setae", True),
    M.FLOAT_EQ: ("sete", False),
    M.FLOAT_NE: ("setne", False),
}

_SETCC = {
    "sete": encode_sete, "setne": encode_setne, "setl": encode_setl,
    "setle": encode_setle, "setg": encode_setg, "setge": encode_setge,
    "setb": encode_setb, "setbe": encode_setbe, "seta": encode_seta,
    "setae": encode_setae,
}
_ALU_RR = {
    "+": encode_add_r64_r64,
    "-": encode_sub_r64_r64,
    "*": encode_imul_r64_r64,
    "&": encode_and_r64_r64,
    "|": encode_or_r64_r64,
    "^": encode_xor_r64_r64,
}
_SHIFT_IMM = {"<<": "<<", ">>": ">>"}
_SHIFT_CL = {"<<": "<<", ">>": ">>signed"}


def _always_returns(stmts: list) -> bool:
    """Whether every path through `stmts` ends in a return.

    Drives the implicit `return 0` a function needs so execution cannot fall
    off the end of the body into whatever follows it in .text."""
    for s in stmts or []:
        if isinstance(s, F.ReturnStmt):
            return True
        if isinstance(s, F.RaiseStmt):
            return True
        if isinstance(s, F.IfStmt):
            branches = [s.then_body] + [b for _c, b in (s.elifs or [])]
            if s.else_body:
                branches.append(s.else_body)
            # An elif chain with no final else has a reachable fall-through,
            # so it does not count as always returning.
            if len(branches) < 2:
                continue
            if all(_always_returns(b) for b in branches):
                return True
        if isinstance(s, F.WhileStmt):
            # `while True:` with no break never falls through.
            cond = s.condition
            if (isinstance(cond, F.BoolLiteral) and cond.value) \
                    and not _has_break(s.body):
                return True
        if isinstance(s, F.TryStmt):
            if _always_returns(s.body) and _always_returns(s.finally_body or []):
                return True
    return False


def _has_break(stmts: list) -> bool:
    """Whether `stmts` contains a `break` that belongs to THIS loop.

    A break inside a nested loop belongs to that loop, so the walk does not
    descend into one."""
    for s in stmts or []:
        if isinstance(s, F.BreakStmt):
            return True
        if isinstance(s, F.IfStmt):
            if _has_break(s.then_body):
                return True
            for _c, body in (s.elifs or []):
                if _has_break(body):
                    return True
            if _has_break(s.else_body):
                return True
        if isinstance(s, F.TryStmt):
            if _has_break(s.body):
                return True
    return False


def _range_args(iterable):
    """range(...) arguments from a fire ForStmt iterable, else None."""
    if (isinstance(iterable, F.CallExpr)
            and isinstance(iterable.func, F.IdentExpr)
            and iterable.func.name == "range"):
        return list(iterable.args)
    return None



def _collect_var_names(f: F.FunctionDef) -> list:
    """Parameters first, then locals in first-assignment order.

    The bound names come from the shared middle-end walk
    (`bound_names_in_order`) — the same list the arm64 backend allocates from,
    so a name that is a local here is a local there. The only additions are
    the loop control temps, which are backend-local (they hold a loop's bound,
    step, index or iterable pointer, not a source-level value) and are
    appended after every real name so they only ever spill.
    """
    names = bound_names_in_order(f.body, f.params)
    # A name the function declares `global` is NOT a local of it, whatever the
    # assignment walk said: `global G; G = G + 1` assigns G, so the walk reports
    # it bound, and giving it a register here would make the function keep TWO
    # homes for one word — a register, which the emitter would read back as the
    # current value, and the `__DATA` slot, which is where the module's value
    # lives. The arm64 backend excludes exactly these names, from the same
    # shared helper, so the two cannot allocate differently for one program.
    module_globals = M.global_names_bound_in(f)
    if module_globals:
        names = [n for n in names if n not in module_globals]
    seen = set(names)

    # Loop-bound flags, one per name `model.loop_bound_flags` flags: a `for`
    # whose range is a run-time fact binds its target only if it runs, so the
    # image carries a word per such name — zero at entry, set by every store
    # of the name, and branched on at a read that may be unbound. Backend-local
    # like the loop temps: the name is not in the source, so it goes through
    # the same append-only path rather than the bound-name walk. The ORDER is
    # `sorted` because `_emit_function` derives the same name from the same
    # call, and a name whose position depends on set iteration order would be
    # a different local on the two reads of the same function. The arm64
    # allocator appends the same names after its own locals, so the two
    # architectures flag the same loops from the same shared reader.
    flags = M.loop_bound_flags(f)
    if flags:
        for i, name in enumerate(sorted(flags)):
            lb = f"_lb{i}"
            if lb not in seen:
                seen.add(lb)
                names.append(lb)

    def walk(stmts, depth: int, acc: list) -> None:
        """Track the deepest loop nesting, whatever kind.

        EVERY loop consumes a depth, range() included: `_emit_loop` indexes
        its `_fe{d}`/`_fs{d}` bound/step temps with the same counter
        `_emit_for_list` uses for `_fi{d}`/`_fb{d}`, and both need a fresh
        index inside a nested loop or they would collide with the enclosing
        one's. So this walk counts loops, not kinds — an earlier version that
        let a range() loop share its parent's depth built the temp list for
        the wrong function and failed at emit time with "no home for _fb1"."""
        for s in stmts or []:
            # A ComptimeForStmt that does not fold is emitted as the
            # ordinary runtime loop (both backends convert it), consuming
            # the same depth temps — the arm64 half of this fix is beside
            # its `_fb0 has no home` refusal (step-22-c round 6, locus 4).
            if isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
                acc[0] = max(acc[0], depth)
                walk(s.body, depth + 1, acc)
                walk(getattr(s, "else_body", None), depth + 1, acc)
            elif isinstance(s, F.IfStmt):
                walk(s.then_body, depth, acc)
                for _c, body in (s.elifs or []):
                    walk(body, depth, acc)
                walk(s.else_body, depth, acc)
            elif isinstance(s, F.WhileStmt):
                walk(s.body, depth, acc)
                walk(s.else_body, depth, acc)
            elif isinstance(s, F.TryStmt):
                walk(s.body, depth, acc)
                for h in (s.handlers or []):
                    walk(h.body, depth, acc)
                walk(s.else_body, depth, acc)
                walk(s.finally_body, depth, acc)
            elif isinstance(s, F.WithStmt):
                walk(s.body, depth, acc)

    acc = [-1]
    walk(f.body, 0, acc)
    if acc[0] >= 0:
        # All four loop-temp families for every depth: the emitter indexes
        # them with one counter, so a depth only used by a range() loop may
        # still need the _fi/_fb pair reserved (and vice versa).
        for i in range(acc[0] + 1):
            for name in (f"_fe{i}", f"_fs{i}", f"_fi{i}", f"_fb{i}"):
                if name not in seen:
                    seen.add(name)
                    names.append(name)

    # Comprehension generator loops: one index + one iterable-pointer temp per
    # generator, counted from a base depth that leaves the for-in temps alone
    # (so a comprehension inside a for, or the reverse, cannot alias).
    def walk_compr(node, depth: int, acc: list) -> None:
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, (list, tuple)):
            # A STATEMENT LIST is what this is called with (`f.body`), and it is
            # also what an `elif` arm's body is: `IfStmt.elifs` is a list of
            # `(cond, body)` TUPLES, and the dataclass-field walk below
            # iterates a tuple's items — handing the `body` LIST straight to
            # `walk_compr`, which then found no `__dataclass_fields__` and
            # returned. So a comprehension inside an `elif` reserved no
            # `_ci{d}`/`_cb{d}` at all and the emitter refused the program with
            # "main: '_cb0' has no home" while arm64 built and ran it.
            #
            # arm64's `walk_compr_temps` has had this arm all along, with the
            # same argument for it (a comprehension whose temps were never
            # reserved fell through to X19, aliased one register, and read
            # `ldr xN, [x0]`), which is what makes this a copy that drifted
            # rather than a second design.
            for x in node:
                walk_compr(x, depth, acc)
            return
        if isinstance(node, F.Comprehension):
            n = len(node.generators or [])
            if n:
                acc[0] = max(acc[0], depth + n - 1)
            for g in node.generators or []:
                # `depth + n`, for the emitter's reason and not Python's: this
                # backend's `_emit_comprehension` raises `_compr_depth` to
                # `d0 + len(gens)` for the whole walk, the iterable included,
                # so a comprehension reached from a generator's iterable is
                # EMITTED at `depth + n`. Reserving it at `depth` gave the
                # allocator `_ci{d}` and left the emitter asking for
                # `_ci{d+n}`, which it reports as "has no home".
                walk_compr(g.iterable, depth + n, acc)
                for c in g.conditions or []:
                    walk_compr(c, depth + n, acc)
            walk_compr(node.element, depth + n, acc)
            walk_compr(node.value, depth + n, acc)
            return
        if hasattr(node, "__dataclass_fields__"):
            for fname in node.__dataclass_fields__:
                if fname in ("line", "col"):
                    continue
                val = getattr(node, fname, None)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, tuple):
                            for y in item:
                                walk_compr(y, depth, acc)
                        else:
                            walk_compr(item, depth, acc)
                elif isinstance(val, tuple):
                    for y in val:
                        walk_compr(y, depth, acc)
                else:
                    walk_compr(val, depth, acc)

    acc_c = [-1]
    for st in (f.body or []):
        walk_compr(st, 0, acc_c)
    if acc_c[0] >= 0:
        for i in range(acc_c[0] + 1):
            for name in (f"_ci{i}", f"_cb{i}"):
                if name not in seen:
                    seen.add(name)
                    names.append(name)

    # `print`-of-a-container loop temps: one blob-pointer + one index per
    # nesting depth, `_ppb{d}`/`_ppi{d}`, reserved at the FIXED depth the
    # model caps the plan at (`PRINT_LOOP_MAX_DEPTH`) — the cap and the
    # reservation are one number, so a plan can never reach a depth the
    # allocator did not reserve. The gate, `model.print_container_loop_flags`,
    # is a SUPERSET of what emits (a loop is only emitted for a container
    # operand, and a container is never a value literal), so the reservation
    # may be unused — an unused temp is a spare local, and a missing one is a
    # loop whose index has no home, which is the direction that faults.
    # arm64's twin appends the same names after its own locals.
    if M.print_container_loop_flags(f):
        for i in range(M.PRINT_LOOP_MAX_DEPTH):
            for name in (f"_ppb{i}", f"_ppi{i}"):
                if name not in seen:
                    seen.add(name)
                    names.append(name)
    return names


def _comptime_param_names(f: F.FunctionDef) -> list:
    """`def f[a, b](…)`'s comptime parameter names, in declaration order.

    A THIN wrapper over `comptime_eval.param_names`, which is the shared reader
    the arm64 backend and the gimple backend both go through — the RULE for
    which bracket names are parameters is not restated here."""
    return comptime_eval.param_names(f)


def _allocation_split(f: F.FunctionDef):
    """`(register-eligible names, address-taken names)` for a function.

    The same shape and the same reason as arm64's `_allocation_split`: a COMPTIME
    parameter is only ever READ in the body, never assigned, so
    `bound_names_in_order` — which walks assignments — does not list it, and
    without it here it got no register home at all.  Every read then fell back
    to the first incoming register, so the generic's comptime and runtime
    parameters aliased each other: with `type` unmoved, `x` landed in the
    register `type` was passed in and `f(3, 7)` returned 3 where the source says
    307.

    Comptime parameters first (they are LEADING arguments — the prologue reads
    the shared `model.incoming_args` and the call site passes the bracket
    expressions ahead of the runtime ones), then the runtime parameters, then
    the loop control temps, then the remaining locals.  A comptime name that is
    ALSO a runtime parameter — a shadowed declaration — keeps the runtime
    parameter's home, so the de-dup below cannot hand one register to two names.
    That is arm64's rule, asked through the same two shared helpers, rather than
    a second reading of it.

    **The second list is the by-reference receiver's** (`model.receiver_writeback_name`):
    a one-field mutator receives the ADDRESS of its caller's storage, and a
    callee-saved register has no address, so those locals are removed from the
    register-eligible half rather than appended to it.  "Past every
    register-eligible name" has to mean "in no register at all" — a function with
    fewer locals than registers would otherwise hand the one receiver a register
    and the call site would have nothing to pass.  Split rather than one list
    because three readers need the halves separately (`_emit_function`'s
    allocation, `var_register_map`, and the call site's address check) and a
    mismatch between them is a local with two homes.
    """
    names = _collect_var_names(f)
    ct = _comptime_param_names(f)
    nparams = len(f.params or [])
    params = names[:nparams]
    rest = names[nparams:]
    taken = set(params) | set(rest)
    ct = [n for n in ct if n not in taken]
    temps = [n for n in rest
             if n[:3] in ("_fi", "_fb", "_ci", "_cb", "_pp")]
    others = [n for n in rest if n not in set(temps)]
    base = ct + params + temps + others
    pinned_set = {n for n in getattr(f, "_address_taken", ()) if n in set(names)}
    ordered = [n for n in base if n not in pinned_set]
    pinned = [n for n in getattr(f, "_address_taken", ())
              if n in set(names) and n not in set(ordered)]
    return ordered, pinned


def _allocation_order(f: F.FunctionDef) -> list:
    """Every local of `f`, registers first — `_allocation_split`'s two halves.

    One list for the readers that walk the locals in allocation order; the
    register/spill boundary is `register_home_count`, not a position here."""
    ordered, pinned = _allocation_split(f)
    return ordered + pinned


def register_home_count(f: F.FunctionDef) -> int:
    """How many of `f`'s locals get a callee-saved register.

    `len(register-eligible)` capped by the register file, and NOT `len(all
    locals)`: the address-taken names are the ones with no register, which is the
    whole point of the by-reference receiver convention."""
    ordered, _pinned = _allocation_split(f)
    return min(len(ordered), len(CALLEE_SAVED))


def var_register_map(f: F.FunctionDef) -> dict[str, Reg]:
    """Variable -> callee-saved register, matching `_emit_function`.

    Exported for a future proof generator, the way formal/arm64_codegen.py
    exports its own `var_register_map`: per-value facts have to name the register
    the codegen actually allocated. Only `register_home_count(f)` names appear —
    the rest live in spill slots, and the address-taken ones live there
    DELIBERATELY (`model.receiver_writeback_name`)."""
    names = _allocation_order(f)
    return {name: CALLEE_SAVED[i]
            for i, name in enumerate(names[:register_home_count(f)])}


def _callee_symbol(func) -> str | None:
    """Flatten a CallExpr callee to a symbol name string.

    IdentExpr → its name; MemberExpr → the dotted chain (`obj.method` →
    "obj.method", `os.path.join` → "os.path.join"). A dotted name is never in
    `self._functions`, so `_emit_call` lowers it to a call to that extern —
    which is how a module-level or method call reaches the C library. Same
    reading as the arm64 backend, so the two agree on what a callee name is.

    A `SubscriptExpr` over a plain name is a comptime SPECIALIZATION, `f[a, b]`,
    and answers the bare name — the same `comptime_eval.specialization_name`
    arm64's `_specialization_of` asks, so the RULE is the shared one and this
    is not a third copy of it. It is only sound because `_emit_call` now also
    passes the bracket expressions AHEAD of the call-time arguments, which is
    the half that was missing: with a callee prologue that reserves a
    register per comptime parameter (both backends read the shared
    `model.incoming_args`, comptime first) and a call site that passed only
    the runtime arguments, `f[1](3, 7)` would have built an image in which `x`
    read 7 and `y` read whatever was in RSI before — a wrong number with exit
    0. Which is why this arm and the `_specialization_args` call below landed
    together rather than one at a time: each of the three halves on its own is
    either a loud refusal or a silently wrong image, and the pair that matters
    is the NAME and the CALL SITE.  The regression that keeps them together is
    `test_formal_receiver_position.py`'s `COMPTIME_ABI_CASES` and
    `test_formal_specialized_method_call.py`'s `x86_abi_specialized_method_call_
    on_both`, which run every spelling on BOTH machines — reverting only the
    prologue half makes all three fail on a WRONG NUMBER rather than on a
    refusal, which is precisely the failure a refusal-shaped expectation
    cannot see.
    """
    if isinstance(func, F.SubscriptExpr):
        return comptime_eval.specialization_name(func)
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


def _member_slot_key(expr) -> str | None:
    """Local-slot key for an IdentExpr-rooted MemberExpr chain (`a.b.c` →
    `"a.b.c"`); None when the root is not a plain name (a call result, etc.).

    A formal value is one word, so each named-base field of a struct is a
    distinct int64 local; this is the name that field has."""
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
    function's body. The nested FunctionDef itself IS yielded."""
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
    """(node, receiver, method, args) for every `recv.method(...)` in `fn`."""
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
        from mojo.middle.boundnames import _lbn_target_names
        return name in _lbn_target_names(target)
    return False


def _dotted(func) -> str:
    """`recv.method` as written, for a diagnostic that quotes the source."""
    name = _callee_symbol(func)
    return name if name else type(func).__name__


def _call(name: str, args: list):
    """A synthesized CallExpr for a builtin lowered into another call.

    `print` is lowered by rewriting it into a `printf` call, and building that
    call as an AST node (rather than special-casing printf inside the argument
    shuffle) means it goes through exactly the path a printf written by hand
    does — same argument registers, same variadic convention, same return."""
    return F.CallExpr(func=F.IdentExpr(name=name), args=list(args))


def _for_target_refusal(tree):
    """Why `tree` (`model.for_target_tree`'s output) is not a `for` target, or
    None when it is one.

    A target is a single plain name, or a tuple/list of them, where a leaf may
    be a trailing `*name` rest binding — the one spelling `_emit_for_unpack`
    binds as a REST blob rather than as an element. This reader is shared by the
    for-loop and the comprehension so the two cannot come to disagree about
    which spellings are targets (the shape a private copy produced for the
    nested-group arity check, before `model.for_target_tree`).
    """
    bad = "must be a plain name or tuple of plain names"
    if tree is None:
        return bad
    if isinstance(tree, str):
        # A bare `*rest` target (`for *rest in …`) is not Python and is not a
        # target here; a single plain name is.
        return None if tree.isidentifier() else bad
    if not tree:
        return bad
    for i, child in enumerate(tree):
        if isinstance(child, list):
            why = _for_target_refusal(child)
            if why is not None:
                return why
            continue
        if not isinstance(child, str):
            return bad
        if child.startswith("*"):
            if i != len(tree) - 1 or not child[1:].strip().isidentifier():
                return bad
        elif not child.isidentifier():
            return bad
    return None


class X86_64Codegen(X8664LastWords):
    """x86-64 code generator over the fire_compiler AST."""

    def __init__(self, test_input: int = 10, extern_style: str = "stub",
                 dylib_syms: dict = None, comptime_hook=None,
                 module_source: str = "", dylib_exports: list = None,
                 globals_base: int = None, target_fmt: str = "macho",
                 import_aliases: dict = None, extern_decls: dict = None,
                 entry_args: list = None, opt: bool = False,
                 disable_stack_limit: bool = False):
        """test_input: the value the startup stub passes to the entry.

        opt: run the verified peephole pass (`formal/peephole.py`) over the
          emitted instruction list. No x86-64 rule is enabled yet — see
          `X86_RULES` there — so this runs the pass and rewrites nothing, which
          is what makes the flag safe to expose on this backend before the
          proofs exist.

        extern_style: how a call to an unbound symbol is emitted.
          "stub" — `call rel32` to a __TEXT,__stubs trampoline that jumps
            through a GOT slot. What the Mach-O image carries, and what
            `formal.macho.compute_macho_got_addrs` hands back to
            `Assembler.resolve_extern`.
          "got" — `call [rip+disp32]` straight through the GOT slot, which
            needs no stub section. What the ELF image carries
            (`formal.elf.compute_got_addrs`), matching the toy x86-64 path
            this was ported from.

        target_fmt: the container this unit is being emitted for, `"macho"` or
        `"elf"` — the same choice `extern_style` above makes, carried
        separately because it is a PLATFORM fact rather than an encoding one:
        `_extern_symbol` asks `model.target_libc_symbol` which spelling of a C
        name this target binds, and the two C libraries this backend can emit
        for disagree about that (macOS exports `readdir$INODE64` beside
        `readdir`; glibc has only one `readdir`). Defaults to `"macho"`, which
        is what `extern_style`'s own default means; `formal.build._make_codegen`
        passes the real one for both.

        dylib_syms: {source-level callee name: the spelling a linked formal
        dylib exports it under}. A call whose callee is not defined in this
        module but appears here is emitted against the mangled spelling, so
        the recorded extern symbol is the one the linked dylib actually
        defines. Built by formal.build._codegen_and_link from the dylib
        manifests.

        comptime_hook / module_source: the compile-time evaluation hook
        `(name, args) -> int | None` built by
        `formal.comptime_runner.make_call_hook`, and the module's own source.
        ACCEPTED AND STORED, NOT YET USED: the arm64 backend folds these into
        comptime specialization (a `f[x]` subscript call whose arguments are
        all compile-time constants is expanded inline instead of called), and
        this backend has no specialization pass yet, so every call still
        lowers to a real `call`. Nothing here silently pretends to specialize
        — a comptime-parameterized call is emitted as an ordinary call, which
        runs correctly as long as the callee is a real function.
        """
        if extern_style not in ("stub", "got"):
            raise CodegenError(
                f"unknown extern_style {extern_style!r} (expected stub|got)")
        self.opt = bool(opt)
        self.test_input = test_input
        self.disable_stack_limit = bool(disable_stack_limit)
        # The startup stub's argument values, already NORMALISED by
        # `formal/build.py::_make_codegen` (the one place both backends are
        # constructed), so this backend and its proof generator read the same
        # list rather than each re-deriving it.  For the one-argument entry
        # every program in the corpus has, this is `[test_input]`.
        self.entry_args = list(entry_args) if entry_args else [test_input]
        self.extern_style = extern_style
        self._target_fmt = target_fmt
        self._dylib_syms = dict(dylib_syms or {})
        # The same libraries' MANIFEST export entries, in the same order
        # `_dylib_syms` was built in, indexed flat by bare name (so a bare
        # callee resolves to the entry `_dylib_syms` resolved it to, by
        # construction rather than by a second copy of the same precedence
        # rule) and by module identity, which is what makes `mod.f(...)` — the
        # spelling `import mod` binds — resolve. The entry carries the declared
        # signature, so a call's result can be classified instead of guessed.
        # The same three tables, and the same `model.dylib_export_lookup`, as
        # the arm64 backend: one contract, two emitters. The third is the
        # names a module publishes by RE-EXPORT rather than by definition, and
        # all three come from `model.dylib_export_tables` — the one builder,
        # because the indexing was two copies of the same three questions,
        # which is two places for them to disagree about which library owns a
        # name.
        (self._dylib_by_name, self._dylib_by_module,
         self._dylib_forwarded) = M.dylib_export_tables(dylib_exports)
        # `{local name: (module as spelled, defining name)}` — what
        # `from m import f as g` binds. The flat map above is keyed by the
        # DEFINING name and a call site spells the LOCAL one, so without this
        # an aliased call found nothing and the image bound a symbol no library
        # defines. Consulted only for a bare callee that is an alias, and
        # resolved against the MODULE's export table, never the flat one. See
        # `model.dylib_aliased_export`, which both backends read.
        self._import_aliases: dict = dict(import_aliases or {})
        # `{export symbol: FunctionDef}` — the callee's OWN declaration, read
        # from the source each linked library was compiled from
        # (`formal/imports.py`'s `external_declarations`). Keyed by the symbol
        # the call binds, not by the name it is spelled, so a name collision
        # between two libraries cannot hand a call the wrong signature. Without
        # it an extern call passed `list(e.args)` and nothing more, and a
        # parameter the caller omitted kept whatever the caller last put in that
        # register. Same table and the same reason as the arm64 backend's.
        self._extern_decls: dict = dict(extern_decls or {})
        self._comptime_hook = comptime_hook
        self._module_source = module_source
        # Where this unit's module-global data segment is MAPPED. A parameter
        # and not a lookup, because it differs per container (macho_linker and
        # elf define separate constants) and because every slot access has to be
        # computed against it BEFORE the image exists. None means "this unit has
        # no module globals", which is the ordinary case.
        self._globals_base = globals_base
        self.asm = Assembler()
        self._functions = {}
        # Functions a try at the ones after them leaves out
        # (`build._emission_error`).
        self.already_emitted: frozenset = frozenset()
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
        # `_returnless`.
        self._text_measured = None
        # Lazily filled by `_emit_function` with `model.dict_update_room`'s
        # `(incoming, room)` tables for the whole image: the pairs each dict
        # literal must reserve beyond its own census because a call site hands
        # it to a function that updates the parameter it lands in, and the room
        # each function's `update` arm may insert with per (function,
        # parameter). One walk over every body, so once per compile like
        # `_returnless` — and the same model function on both backends, so the
        # two architectures reserve and check the same numbers (arm64's twin
        # comment says the same, and the two have to keep agreeing).
        self._update_room_tables = None
        self._update_room: dict = {}
        self._handed_back: dict = {}
        # Whether this unit is a `.py` file; `formal.build._make_codegen` says.
        self.python_source = False
        self._stored_members_memo = None
        # Lazily filled by `_callee_returned_parameter`: `{name: index or None}`
        # for the call whose result is its own argument handed back. Computed
        # once per callee, because it walks the callee's body.
        self._returned_parameter: dict = {}
        # Filled by `compile()`: a callable NAME -> the label a call to it
        # lands on, and the per-definition labels it points at, which are not
        # published in `info["labels"]`. arm64's `_entry_labels` is the same
        # pair, for the reason `compile()` gives there.
        self._entry_labels: dict = {}
        self._internal_labels: set = set()
        self._def_labels: list = []
        self._current_function = None
        # The FUNCTION NODE, not just its name — the pointer value model reads
        # a receiver's declared pointee from the function being emitted.  See
        # arm64's `_emit_function`.
        self._cur_fn = None
        self._if_counter = 0
        # The element width the subscript being emitted reads and writes at, in
        # bytes.  `_emit_subscript_addr` sets it on every path — a container
        # element is 8, a string byte is 1, a declared pointee is its own — and
        # the load and the store read it, so the address computation and the
        # instruction that uses it cannot disagree.  Same rule and same reason as
        # the arm64 backend's `_sub_width`, and the decision is
        # `model.subscript_base_lowering` so the two cannot drift.
        self._sub_width = 8
        # …and whether that element is SIGNED, which picks the extending load
        # (`MOVSX`/`MOVSXD` versus `MOVZX`/`MOV r32`) for a sub-word element.
        # Set from the same tuple that gives the width; defaulted `True` because
        # width 8 has no extension to choose.
        self._sub_signed = True
        self._while_counter = 0
        # Per-print-of-a-container label counter: each container loop of a
        # `print` gets a fresh id so its loop nest's labels
        # (`_pl{pid}_{d}_…`) cannot collide with a sibling container's, the
        # arm64 backend's twin reading the same shared plan.
        self._print_loop_counter = 0
        self._var_regs = {}
        self._var_spills = {}
        self._spill_bytes = 0
        self._frame_bytes = 0
        # `{name: "_lb{i}"}` — the loop-bound flag of each name
        # `model.loop_bound_flags` flags in THIS function: the target of a
        # `for` whose range is a run-time fact, read where it may be unbound.
        # Zero at entry, set by every store of the name (the flag SETS are the
        # stores, through `_store_var`), read as a `TEST`/`JZ` at a load whose
        # position `_mub` says may be unbound. Empty unless the function has
        # one; reset per function. The x86-64 twin of arm64's, reading the
        # same shared model function, so the two flag the same loops.
        self._lb_flags: dict = {}
        # The flagged names whose flag may be ZERO at the point of emission:
        # the "may be unbound" state the `JZ` check is gated on. One mutable
        # set with save/restore + OR-at-join discipline, because a branch forks
        # the paths and a store on one arm is not a store on the other.
        # `_store_var` clears a name as it stores it, loops and if-arms save
        # and restore around their bodies, and a join unions the arms. Reset
        # per function.
        self._mub: set = set()
        # The one label every unbound check in the CURRENT function branches
        # to (keyed on its per-definition label; None when the function has no
        # flagged name). Set in `_emit_function`; the body's checks emit
        # forward `JZ` references to it before the label is defined, the same
        # forward reference every branch in this file makes.
        self._lb_unbound_label: str = None
        # PCs of the conditional branches that test an `if`/`elif`/`while`/
        # ternary condition, so a later proof generator can tell an `if`'s own
        # branch from a short-circuit `and`/`or`'s (same reason, and the same
        # `cond_branches` key, as formal/arm64_codegen.py).
        self._cond_branch_pcs = []
        # ADDRESSES of the calls this emitter made as its OWN — currently the
        # stack-floor guard's `exit` trap, one per guarded prologue.  Published
        # in `compile()`'s `info` as `compiler_traps`, and read by
        # `formal/x86_64_proof_gen.py` so a call site the COMPILER emitted is not
        # read as a call site the PROGRAM makes.  See `_emit_stack_floor_guard`
        # for why that distinction is the difference between a run test and no
        # run test, and `test_formal_call_proof_gen.py::
        # TestCompilerTrapIsNotAProgramCall` for what is asserted about it.
        self._compiler_trap_addrs: list = []
        # ADDRESSES of the calls the float-repr helper made — its `snprintf`
        # and `strtod`.  The helper is this emitter's own (emitted after the
        # function bodies when a float is printed), so its call sites are not
        # calls the PROGRAM makes: `formal/x86_64_proof_gen.py::_program_externs`
        # subtracts them for the same reason it subtracts the traps, and not
        # doing so suppresses the run tests of every image that prints a float.
        # Published in `compile()`'s `info` as `float_repr_calls`.
        self._float_repr_call_addrs: list = []
        # Set by `_emit_float_print_operand`, the only thing that calls the
        # helper. The helper is emitted only when this is set, so an image whose
        # program formats no float carries no helper and no `snprintf`/`strtod`.
        self._float_repr_used: bool = False
        # What the call being emitted has put below its caller's RSP when the
        # next argument is evaluated; `_emit_float_print_operand` reads it.
        self._outgoing_bytes: int = 0
        # The functions whose prologue carries the stack-floor guard, filled by
        # `compile()` once the whole image's call graph is known — see
        # `model.stack_floor_guarded_names`. The x86-64 twin of arm64's, from the
        # same shared function, so the two machines cannot disagree about which
        # prologues are guarded.
        self._guarded_names: set = set()
        # ── A multi-field receiver, BY REFERENCE ──────────────────────────
        # The x86-64 twin of arm64's, over the SAME shared layout
        # (`formal/model.py`'s `struct_constructor_sites` / `struct_frame_bytes`),
        # because a representation the two backends lay out differently is a
        # representation one of them computes on wrongly. `_frame_sites` is
        # `{id(call): (struct, offset)}`; the frames sit at the bottom of the
        # frame's blob region and the blob cursor starts above them, which is
        # what keeps a method's own list/dict blobs off the receiver it was
        # handed. `_frame_slots` is `formal/build.py`'s
        # `{f"{holder}.{field}": slot}`, consulted by `_load_var`/`_store_var`.
        self._frame_sites: dict = {}
        self._frame_recv_bytes = 0
        self._frame_slots: dict = {}
        # Blocks for frames this function RECEIVES from a callee that returns
        # one, and the struct this function itself returns: the two halves of
        # the same convention, read from the one whole-image table
        # `formal/build.py`'s fixpoint published.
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
        self._image_returns_frame: dict = {}
        self._entry_name = None
        # `{"h.a.b": slot}` — a NESTED frame read, which is two loads
        # and therefore not something `_frame_slots` can express.
        self._frame_nested_slots: dict = {}
        # The NAMES in this function that hold a frame address, as opposed to
        # the slot table above: `_frame_slots` says which `h.f` is a load, and
        # the holder set says which `h` is a frame at all — which is what tells
        # a `h.f.g` chain (a field of a field, no layout) from an ordinary
        # `a.b.c` member path. Reset per function; arm64 keeps the same pair.
        self._frame_holders: set = set()
        # Enclosing loops, innermost last: `start` (continue target for
        # `while`), `step` (continue target for `for`, which must still
        # advance the counter), `break` (label after the loop's else).
        self._loops = []
        # Nesting depth of for-range loops currently being emitted; selects
        # the `_fe{d}`/`_fs{d}` temps. Reset per function.
        self._for_depth = 0
        self._string_vars = set()
        # Nonzero while evaluating a for-iterable / membership RHS: a
        # BinaryOp `+`/`|` there means list/set concatenation, not the
        # integer ALU form.
        self._container_ctx = 0
        # Nesting depth of for-in (blob iteration) loops; selects the
        # `_fi{d}`/`_fb{d}` temps. Reset per function.
        self._for_depth = 0
        # …and the BLOB-walk depth beside it, which counts ONLY
        # `for x in <container>`.  `_for_depth` above counts a
        # `for … in range(...)` as well, and `del d[k]` inside a range loop is
        # legal CPython, so the two are different questions —
        # `model.del_during_walk_refusal` needs the second one and must not be
        # given the first.  arm64's twin is `_for_list_depth`; two names for one
        # fact is the drift this change is about, so it is stated here.
        self._for_blob_depth = 0
        # Base depth for comprehension generator temps (`_ci{d}`/`_cb{d}`),
        # so a comprehension nested in a for-list cannot alias its temps.
        self._compr_depth = 0
        # The RESULT blob size of the most recently emitted comprehension; arm64's
        # `_last_compr_result_size`. A comprehension used as another
        # comprehension's ELEMENT is byte-copied per iteration, and its blob size
        # is this recorded reservation rather than the ledger delta (which also
        # carries the nested iterables). 0 means "no comprehension emitted here".
        self._last_compr_result_size = 0
        # The SIZE of the result blob the last `_emit_list_concat` reserved, for
        # the same reason and the same reader: a `+` whose element is a
        # comprehension element reserves its two operands' blobs first and its
        # result last, so the ledger delta is bigger than the blob RAX points at
        # and the per-iteration copy has to be sized from the result alone.
        # `_emit_list_concat` is the one place that reserved it. 0 means "no
        # concat emitted here", and a 0 there is a refusal rather than a
        # zero-byte copy.
        self._last_concat_result_bytes = 0
        # The COMPREHENSION scope stack: `model.ValueKinds`.
        # `comprehension_generator_scopes` maps, outermost first, pushed by
        # `_emit_compr_gen` after each generator's target store. A comprehension
        # is its own scope in Python 3, so its loop variable is not a local of
        # this function and `ValueKinds.locals` must not answer for it — the
        # stack is what `_expr_str_kind` consults instead. Balanced by a
        # `finally` per generator; also cleared per function below.
        self._compr_scopes: list = []
        # Enclosing try-finally bodies, outermost first. Flushed before a
        # return/break/continue so the finally runs on those paths too.
        self._pending_finally = []
        # The `fin` lists currently being emitted by a flush, and those already
        # emitted for the exit path being unwound. Identity-keyed re-entrancy
        # guards that replace the old destructive truncation (see
        # `_flush_pending_finally`; the same fix on arm64).
        self._emitting_finally = set()
        self._finished_finally = set()
        self._exception_in_flight = False
        self._with_suppress_resume_labels = []
        self._diverged = False
        self._suppress_to_resume = False
        self._pending_try_handlers = []
        # Names bound to a string address this function (a StringLiteral RHS
        # or an alias of one). A subscript on one of these is a byte load, not
        # a list index. Reset per function.
        self._string_vars = set()
        # Names bound to a dict pair-blob pointer, whose subscript is a key
        # lookup rather than an index. Mutually exclusive with the above.
        self._dict_vars = set()
        # Names bound to a SET, which `_blob_vars` cannot distinguish
        # from a list because a set lowers as one.  arm64's twin carries the
        # same table, and the same question — `a | b` is a union only when
        # both sides are sets, and Python defines `|` for nothing else.
        self._set_vars = set()
        # Names bound to a TUPLE, for the same reason as the set
        # above and for the same missing fact — a tuple lowers as a
        # list here — but asked by a different question: a tuple is
        # IMMUTABLE, so a subscript store into one is refused.
        self._tuple_vars = set()
        # Names bound to a RANGE.  A range materialises as a [count][ints]
        # blob like a list of ints, so nothing but this table tells
        # `r = range(3)` from a mutable list — and `del` on a range is a
        # TypeError in CPython (a range is immutable), not a list deletion.
        self._range_vars = set()
        # Names bound to a list/tuple/set blob. This is what makes `a + b`
        # on two LOCALS a concatenation: without it, two bare idents are
        # indistinguishable from two integers, and the operator silently
        # lowers to pointer arithmetic.
        self._blob_vars = set()
        # …and the element-count estimate for each of them, so that a blob's
        # reserved size follows the binding that produced it instead of falling
        # back to `model.BLOB_ESTIMATE_FALLBACK` for every name. The two tables
        # are written together in `_note_binding` and reset together, because
        # an estimate for a name `_blob_vars` no longer holds is a promise
        # about a blob that is not there.
        self._blob_var_est: dict = {}
        # The loops the code being emitted sits inside, innermost last, as
        # `(trip count or None, name estimates on entry, names its body
        # binds)`. A blob-producing site reads this to learn whether its
        # reservation has to survive more than one execution —
        # `model.blob_loop_growth` is the arithmetic, `model.stmt_bound_names`
        # the second half of the question and `model.blob_names_read` the
        # first.
        self._blob_loop_stack: list = []
        # Names bound to a FILE DESCRIPTOR (the lowered `open`, or an alias of
        # one). `write`/`close` lower to the C library's `write(2)`/`close(2)`,
        # so the receiver has to be one, and `open(2)` is the only thing on
        # this path that produces one — see model.VALUE_METHOD_RECEIVERS for
        # what went wrong without this. Reset per function.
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
        # arm64's twin carries the same table and the same readers.
        self._conversion_vars = set()
        # Names bound by `for <name> in <Template>`: each holds one of the
        # Template's PARTS per iteration — a literal chunk (a bare `char *`)
        # or an `MojoTStrInterpolation *`, told apart only by the runtime's
        # registries — so the name classifies as `TEMPLATE_PART_KIND` and
        # `print` routes it through the runtime's word spelling
        # (`TemplatePartPrintOperand`). arm64's twin carries the same table
        # and the same readers. Reset per function.
        self._template_part_vars = set()
        self._str_lit_vals: dict = {}   # per function: model.once_bound_string_literals
        # String-literal data, appended after all the code: (label, bytes).
        # `_str_intern` maps content to label so equal literals share one
        # address. Both persist across compile()'s two-pass re-emit so the
        # labels stay unique.
        self._strings = []
        self._str_counter = 0
        # Per-image counter for the lazy module-global initializer's skip label;
        # unique per function because the assembler's labels are.
        self._gi_counter = 0
        self._fn_local_names: set = set()
        self._str_intern = {}
        # {function name: model.ValueKinds}, for the whole module. `_functions`
        # is fixed for a compile, so a callee's answer is the same at every
        # call site and there is no reason to re-derive it per function.
        self._vkinds_cache: dict = {}
        # `{name: DictExpr}` for the CURRENT function's single-literal locals,
        # set beside `_vkinds` in `_emit_function`.
        self._spread_mappings: dict = {}

    # ── entry point ──────────────────────────────────────────────────

    def compile(self, stmts: list, base_addr: int = 0x100001000,
                emit_startup: bool = True, structs: list = None) -> tuple:
        """Compile a fire_compiler module statement list to x86-64 code.

        `structs` is the module's struct declarations (`formal/build.py` calls
        both backends through one `_codegen_and_link` and hands both the same
        list). Accepting it here is what keeps `--backend=x86_64` from dying
        with a TypeError on a keyword meant for the other backend (see
        "the arm64 instruction-coverage survey", "Landed alongside: dylib_syms"),
        and USING it is what keeps the two backends from disagreeing about
        which callee names are types: without it a struct constructor fell
        through to the extern path and became a `call _Point` against a symbol
        nothing defines, so `--arch=x86-64` built an image that arm64 refused
        and that then died in dyld. Which names are types is a decision of the
        shared model, not of one backend.

        `stmts` is Parser(...).parse_module()'s output — may contain imports,
        module-level assigns, etc.; only FunctionDefs are lowered. If a `main`
        function is present it is the entry (first in the emitted order);
        otherwise the first FunctionDef is.

        The returned `info` mirrors the arm64 backend's: `labels` maps every
        label to its absolute address, `external_syms`/`extern_calls` describe
        the unbound calls the binary format has to stub, and `base_addr` /
        `func_offset` locate the entry — a proof generator and the binary
        emitters both read these rather than recomputing the layout."""
        functions = [s for s in stmts if isinstance(s, F.FunctionDef)]
        if not functions:
            raise CodegenError("no function definitions to compile")
        if emit_startup:
            functions = M.entry_function(functions)
        # The module's struct declarations, by name. `formal/build.py` hands
        # both backends the same list through one `_codegen_and_link`, so
        # consuming it here is what lets the two agree about which callee names
        # are TYPES rather than functions — the decision belongs to
        # formal.model, and a backend that ignores the list decides it alone.
        self._structs = {st.name: st for st in (structs or [])
                         if getattr(st, "name", None)}
        for f in functions:
            # async def and generators lower as ordinary functions: formal
            # has no event loop / iterator protocol, so `await` is identity
            # and `yield` leaves its value in RAX (compile-only fidelity).
            self._functions[f.name] = f
        # Which prologues carry the stack-floor guard, settled ONCE for the
        # whole image before any function is emitted (the guard is decided per
        # function, so it cannot be answered while a prologue is being written).
        # The x86-64 twin of arm64's, from the same shared function.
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

        # A NAME is not an ADDRESS, and this is arm64's rule read from the same
        # shape: every DEFINITION gets an entry label of its own and the NAME is
        # bound to the last of them below, once every body has been emitted.
        # `self._functions[f.name] = f` above means an overloaded name — or a
        # class whose two `__init__` overloads are renamed one — is ONE function
        # in this image and a call reaches whichever body was registered last;
        # that rule is deliberate and `test_formal_run.py`'s `overload_*_CASES`
        # assert the answer the last body computes. What was not deliberate was
        # reaching the assembler with `self.asm.label(f.name)`, which
        # implemented the rule as a silent rebinding of one label — the defect
        # `Assembler.label` refuses (fixed 2026-10-03 in 3656dc87). The
        # reachable set is unchanged: a call still lands on the last body, at
        # the same address.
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

        # Float-repr helper labels are internal.
        self._internal_labels.add(M.FLOAT_REPR_SYMBOL)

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
            self.asm.label(M.PROGRAM_ENTRY_SYMBOL)
            # **The frame is established FIRST, and the two 8-byte words it
            # accounts for are the whole of the container difference.**
            #
            # SysV x86-64 wants RSP 16-byte aligned AT a `call` — the same
            # statement as "a callee's entry sees it 8 mod 16", because the
            # call pushes its return address. The two entries do not arrive on
            # the same stack:
            #
            #   * Mach-O: dyld CALLS the entry point as a function, so one
            #     return address is already on the stack and RSP is 8 mod 16.
            #     `push rbp` takes it to 0, and every `call` below is aligned
            #     exactly as `_emit_library_floor_init` documents for a
            #     function the loader calls. Measured on this tree: the
            #     trailing `ret` returns to dyld and the process exits with the
            #     entry function's value (x86-64 Mach-O images run under
            #     Rosetta here).
            #   * ELF: ld.so JUMPS to the process entry — the kernel built the
            #     stack (`argc` at `[rsp]`) and nothing pushed a return
            #     address, which is the platform ABI's 16-byte alignment for a
            #     process entry — so RSP is 0 mod 16. `push rbp` takes it to 8,
            #     and the 8 bytes dyld's call would have spent are reclaimed
            #     explicitly, so the body below runs at 0 mod 16 in BOTH
            #     containers. Without that pad `call main` is issued at 8 mod
            #     16: `main` then sees an entry residue of 0 instead of 8, and
            #     every call in its whole tree is 8 bytes off the alignment
            #     the ABI promises — a misalignment any callee's SSE spill
            #     turns into a fault. The ELF exit tail's `call fflush` is the
            #     same fact from the other end; it is aligned only because the
            #     pad is released before `pop rbp` below.
            #
            # Save/restore RBP around the call as the stub's own frame, so the
            # entry function's result lands in RAX with the stub still able to
            # leave: that value becomes the process exit status, which is what
            # makes a formal build runnable (same contract as the arm64
            # startup stub).
            self.asm.emit(encode_push_r64(Reg.RBP))
            self.asm.emit(encode_mov_r64_r64(Reg.RBP, Reg.RSP))
            if self._target_fmt == "elf":
                self.asm.emit(encode_sub_r64_imm8(Reg.RSP, 8))
            # The stack floor is read HERE: inside the frame, on the aligned
            # stack the block above provides, and outside every function body.
            #
            # FRAME first, then this read: the read is a `call` (`getrlimit`),
            # so it must be issued at 0 mod 16. This is the same order arm64
            # uses (its `stp` frame save comes before its read) and the same one
            # `_emit_library_floor_init` documents for the dylib initializer.
            #
            # This is where the runtime read belongs on this backend, and the
            # reason is the WALKER rather than taste. `getrlimit` is a `call`, and
            # `formal/x86_64_endtoend_test.py::_tree` treats a call that leaves
            # the image as a LEAF — the run is proved to reach the call and stops
            # there. A `getrlimit` inside the guard's own prologue therefore ends
            # every guarded function's path tree at 11 instructions, and the whole
            # 45-example corpus drops from 69 leaves / 2718 steps to 49 / 539:
            # `bittest` loses the three leaves its own conditional produces, which
            # is not a step-count move but a loss of proof coverage.
            #
            # The startup stub is emitted before any function body and is not
            # part of any `_body` (`_plan` decodes from `info["func_offset"]`,
            # which is `first_func_name`), so nothing walks it. The floor is in
            # `__DATA` and outlives the stub, so every guarded prologue reads it
            # with four already-proven instructions and no call of its own.
            #
            # BEFORE the argument materialisation below, because the read needs
            # RDI and RSI for `getrlimit(RLIMIT_STACK, &rlim)` and RDI is where
            # argument 0 goes. Emitted after it, the stub handed `main` the
            # resource SELECTOR as its first argument: measured as
            # `deep(0..5000)` all refusing with the trap, the tell being that
            # every depth tripped at once instead of at its own budget.
            #
            # Nothing else is saved: after it the four `entry_arg_values` MOVs
            # set whatever the entry takes, so there is no caller-saved register
            # to protect and no callee-saved one to borrow — which is why this
            # needs no `push`/`pop` of its own, and so why `lib/X86.lean` needs
            # no `pop` lemma for it.
            self._emit_stack_floor_init()
            if functions[0].params:
                # One materializer per entry argument, in argument order, for
                # the same reason arm64's startup stub has one per argument: a
                # `def main(n: Int, m: Int)` receives its second parameter in
                # RSI, and the proof's concrete run test compares against
                # exactly what is emitted here.  The values are normalised by
                # `formal/build.py::_make_codegen` (`model.entry_arg_values`),
                # so the one-argument entry every program in the corpus has
                # still emits the single `MOV` it always did, and a nullary
                # entry still emits none.
                for _ai, _av in enumerate(
                        self.entry_args[:len(functions[0].params)]):
                    self._emit_mov_imm(ARG_REGS[_ai], _av)
            self.asm.emit(encode_call_rel32(0))
            self.asm.emit_label_rel32(first_func_name, here_offset=-4)
            # Release the slot the ELF entry did not have, so `pop rbp` restores
            # RSP to the value the PROCESS started with: the ELF tail runs its
            # `fflush` call on that stack (16-byte aligned), and the Mach-O arm
            # never took the slot, so its `ret` still finds dyld's return
            # address on top.
            if self._target_fmt == "elf":
                self.asm.emit(encode_add_r64_imm8(Reg.RSP, 8))
            self.asm.emit(encode_pop_r64(Reg.RBP))
            if self._target_fmt == "elf":
                # An ELF image has no dyld to return to: the process entry
                # is JUMPED to (by ld.so, ultimately by the kernel), so the
                # stub's `ret` would jump to whatever word sits on top of
                # the entry stack. The ELF tail ends the process itself,
                # with the entry's result as the exit status — see
                # `_emit_elf_exit_tail`. The Mach-O stub keeps its `ret`:
                # dyld calls the entry point as a function and exits with
                # its return value, which is the contract that path runs on.
                self._emit_elf_exit_tail()
            else:
                self.asm.emit(encode_ret())

        # Emit functions with ellipsis/pass-only bodies first to catch
        # ellipsis refusals before returnless-call checks in other functions
        def _has_ellipsis_body(fn):
            try:
                if len(getattr(fn, 'body', []) or []) == 1:
                    s = fn.body[0]
                    if isinstance(s, F.ExprStmt) and isinstance(getattr(s, 'value', None), F.EllipsisLiteral):
                        return True
            except Exception:
                pass
            return False
        ellipsis_funcs = []
        other_funcs = []
        for f in functions:
            if _has_ellipsis_body(f):
                ellipsis_funcs.append(f)
            else:
                other_funcs.append(f)
        reordered = ellipsis_funcs + other_funcs
        nth = {}
        self._entry_labels = {}
        self._internal_labels = set()
        self._def_labels = []
        for f in reordered:
            n = nth.get(f.name, 0) + 1
            nth[f.name] = n
            label = f"{f.name}__def{n}"
            self._internal_labels.add(label)
            self._def_labels.append(label)
            self._entry_labels[f.name] = label
        functions = reordered
        # A LIBRARY's stack-floor initializer, when one is needed. Emitted BEFORE
        # the bodies, where the startup stub sits in an executable, and for the
        # same reason as arm64's: a function nothing branches to, registered as
        # the first load-time entry below. Here it is also the same frame state:
        # `_frame_bytes` is only reassigned inside `_emit_function`, so at this
        # point it is the value the stub reads.
        self._floor_init_label = None
        if not emit_startup and self._guarded_names:
            self._floor_init_label = M.LIBRARY_FLOOR_INIT_LABEL
            self._internal_labels.add(M.LIBRARY_FLOOR_INIT_LABEL)
            self._emit_library_floor_init()

        for f, label in zip(M.each_function(functions), self._def_labels):
            if f.name in self.already_emitted:
                continue
            self._emit_function(f, label)
        if self.already_emitted:
            raise M.EmissionTried

        # Float-repr helper, once, after all function bodies, and only when a
        # float is printed (see `_float_repr_used`).
        if self._float_repr_used:
            self._emit_float_repr_helper()

        # Every body is out, so a NAME can be bound to the one a call reaches.
        # Before `resolve()`, so the startup `call` above and every `call` in a
        # body are patched out of it, and with the per-definition labels kept
        # out of `info["labels"]`, so a reader of that map sees one address per
        # name — which is what `build.py`'s dylib export table and
        # `x86_64_proof_gen.py` ask it for.
        for name, label in self._entry_labels.items():
            self.asm.labels[name] = self.asm.labels[label]

        # String literal data goes after the code: its label is what the
        # RIP-relative LEAs point at, so it has to exist before resolve().
        exec_code_end = len(self.asm.sections["text"])
        for label, data in self._strings:
            self.asm.label(label)
            self.asm.emit(data)

        self.asm.resolve()
        self.peephole_stats = None
        if self.opt:
            from formal.peephole import peephole_x86
            self.peephole_stats = collections.Counter()
            peephole_x86(self.asm, self.peephole_stats)
        code = bytes(self.asm.sections["text"])
        external_syms = list({sym for sym, _, _, _ in self.asm.extern_refs})
        extern_calls = sorted(
            ({"sym": sym, "addr": pos, "kind": kind}
             for sym, pos, _, kind in self.asm.extern_refs
             if kind in ("call", "call_got")),
            key=lambda c: c["addr"])
        info = {
            "base_addr": base_addr,
            "entry_offset": self.asm.labels.get(first_func_name, 0),
            "func_offset": self.asm.labels.get(first_func_name, 0),
            "exec_code_end": exec_code_end,
            "labels": {n: a for n, a in self.asm.labels.items()
                       if n not in self._internal_labels},
            # The float-repr helper's entry, published separately because it is
            # internal and so absent from `labels`. It is emitted after every
            # function body when a float is printed, and `None` otherwise, so a
            # consumer that decodes a body linearly from its entry must stop at
            # it when it is present. `x86_64_decode.body_end` is the one reader.
            "float_repr_addr": self.asm.labels.get(M.FLOAT_REPR_SYMBOL),
            # One past the last byte of the image. The bound a body's linear
            # decode stops at when the image has neither a string pool nor a
            # float-repr helper after its bodies (`x86_64_decode.body_end`).
            "image_end": base_addr + len(code),
            "func_name": first_func_name,
            # The startup stub's own symbol (`emit_startup` only): the system
            # linker enters an executable by SYMBOL, and the entry FUNCTION is
            # not it -- the stub is what passes the example's argument.
            "entry_sym": (M.PROGRAM_ENTRY_SYMBOL if emit_startup else None),
            "external_syms": external_syms,
            "extern_calls": extern_calls,
            # The subset of `extern_calls` this EMITTER made as its own — today
            # only the stack-floor trap, once per guarded prologue.  Published so
            # a consumer can tell a call the PROGRAM makes from one the compiler
            # made and cannot reach; `_run_tests_section` in
            # `formal/x86_64_proof_gen.py` is the consumer, and the reason (with
            # the unreachability argument this is worth) is on
            # `_emit_stack_floor_guard`.
            "compiler_traps": sorted(self._compiler_trap_addrs),
            # The float-repr helper's OWN extern calls (`snprintf`, `strtod`),
            # by address — it is emitted once per image, after every function
            # body, when a float is printed, so the sites are in `extern_calls`
            # at or above the entry
            # and `_program_externs` subtracts them there, the same subtraction
            # `compiler_traps` is for the guard's `exit`.
            "float_repr_calls": sorted(self._float_repr_call_addrs),
            "test_input": self.test_input,
            # EVERY entry argument's value, in order — the proof generator's
            # entry state is built from this list, so a two-parameter entry has
            # its RSI set to the same word the stub above materialized into it.
            "entry_args": list(self.entry_args),
            "cond_branches": sorted(self._cond_branch_pcs),
            # ADDRESSES (not offsets into `code` — `asm.label` records
            # `org + len(text)`, so a label is already the mapped address), in
            # emission order, for the load-time initializer a LIBRARY emits:
            # `.init_array` here and `__TEXT,__init_offsets` on the Mach-O
            # side. Empty for every module with no body, which is every program
            # on this path (a program enters its body through the startup stub).
            # The library's floor initializer, when there is one, is FIRST (see
            # the arm64 twin): the guarded bodies read the floor it fills.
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
            # The EXCEPTION KIND TABLE — the same publisher, the same key and
            # the same reason as arm64's copy: the word an unwinder writes on one
            # side has to mean the same integer on the other, and `info` is how
            # both proof generators are handed one list instead of each
            # recomputing it. Nothing reads it yet
            # (`bugs/FORMAL_a_try_handler_arm_is_still_never_emitted.md` §5, deleted).
            "exception_kinds": M.exception_kinds(),
            # The INTERN TABLE, keyed by DECODED text — the same map, from the
            # same `_intern_string`, for the same reason as on arm64: a string
            # literal's value is the address of its bytes, and the label
            # spelling (`str_<emission counter>`) is not derivable from the
            # text, so the address has to be published rather than recomputed.
            "str_addrs": {
                text: self.asm.labels[label]
                for text, label in self._str_intern.items()
                if label in self.asm.labels},
        }
        return code, info

    def emit_object(self, stmts: list, base_addr: int = 0x100001000,
                    emit_startup: bool = True, structs: list = None,
                    exports: list = None,
                    data: bytes = b"") -> tuple[bytes, dict, bytes]:
        """Compile and emit a Mach-O object file (MH_OBJECT) for the given module.

        This uses the system linker path: emit a .o file with proper relocations
        that can be linked by clang/ld64.

        `exports` is a list of export dicts (from `_formal_exports`) naming the
        mangled symbols this object must export. The dylib path only learns its
        export list from the first compile's `info`, so it rebuilds the object
        with it through `_build_object_file`; a program pass is unchanged.

        Returns (object_file_bytes, info_dict, code_bytes) -- the same three
        values the arm64 codegen answers, because `formal/build.py`'s dylib
        path unpacks all three and rebuilds with `_build_object_file` on BOTH
        backends.
        """
        # Enable object file mode: skip RIP-relative resolution for external calls
        # The x86_64 assembler uses resolve() to backpatch RIP-relative calls
        # We need to preserve the extern_refs for the object file
        self.asm.skip_adrp_resolution = True

        # First, compile to get the code and external symbol info
        code, info = self.compile(stmts, base_addr, emit_startup, structs)

        # Disable object file mode for subsequent compilations
        self.asm.skip_adrp_resolution = False

        # `data` is the unit's `__DATA` image and it reaches the object the
        # same way arm64's does. It used to be DROPPED here, so an x86-64 image
        # had no data section at all and every module-global store went to
        # whatever address the runtime object happened to have mapped there.
        return (self._build_object_file(code, info, base_addr, exports,
                                        data=data), info, code)

    def _build_object_file(self, code: bytes, info: dict, base_addr: int,
                           exports: list = None, data: bytes = b"") -> bytes:
        """Build a Mach-O object file from pre-compiled code and info.

        The assembler state (`extern_refs`, `relocs`, `labels`) comes from a
        previous `compile` with `skip_adrp_resolution=True`; the arm64 codegen
        has the same pair, and `formal/build.py`'s dylib path depends on the
        name.
        """
        from formal.macho_object import MachOObjectBuilder, Symbol, N_SECT, N_UNDF, Relocation, Section
        from formal.macho_object import add_external_call_reloc, macho_symbol_name
        from formal.macho_object import Arm64Reloc, X86_64Reloc
        import struct

        # LOCAL BRANCHES CARRY A RELOCATION TOO — the x86-64 half of the note
        # in `arm64_codegen._build_object_file`. A `call`/`jmp` to a label in
        # THIS object is patched by `resolve()` and then forgotten, so a module
        # dylib's `-dead_strip` (whose only roots are the exports) deletes the
        # internal helper it cannot see a reference to and compacts the
        # section; the baked rel32 then lands 30 KB from where it was aimed.
        # The rel32 addend is the field's own value, so it is ZEROED and the
        # relocation recomputes target - (pc + 4).
        #
        # ONLY `call` (opcode E8), never a `jmp`/`jcc`. A relocation target
        # becomes an ATOM boundary, and atoms are laid out and dead-stripped
        # independently: a `jmp` to a loop head is a label in the MIDDLE of a
        # function, so relocating it splits the function there and the
        # fall-through remainder -- which nothing refers to -- is dropped (the
        # arm64 half of this note has the measurement). A call target is a
        # function entry, which is already a boundary. `j8` needs no case at
        # all: its whole range is shorter than the smallest gap between atoms,
        # so it can only be intra-function.
        code = bytearray(code)
        _local_branch_relocs: list[tuple[str, int]] = []
        for kind, label, pos in self.asm.relocs:
            if kind != "j32" or label not in self.asm.labels:
                continue
            text_offset = pos - base_addr
            if not 0 <= text_offset <= len(code) - 4:
                continue
            if not 0 <= text_offset - 1 < len(code):
                continue
            if code[text_offset - 1] != 0xE8:        # CALL rel32
                continue
            struct.pack_into("<i", code, text_offset, 0)
            _local_branch_relocs.append((label, text_offset))

        # Create object builder
        builder = MachOObjectBuilder(arch="x86_64")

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
            if kind == "call":
                # The address is absolute (base_addr + offset in text section)
                # Convert to offset within __text section
                text_offset = addr - base_addr
                add_external_call_reloc(builder, text_offset, sym)

        # Add relocations for local labels that use RIP-relative addressing
        # The x86_64 assembler uses relocs with kind "call" for external calls
        # and "rip" for local labels
        for kind, label, pos in self.asm.relocs:
            if kind == "rip" and label in self.asm.labels:
                # The instruction is at pos, RIP-relative offset is at pos+1 (for call) or pos+4 (for mov)
                # For Mach-O object files, we need to add a relocation for the RIP-relative reference
                text_offset = pos - base_addr
                label_offset = self.asm.labels[label] - base_addr
                
                # Add the local label as a symbol in __text section
                builder.add_symbol(Symbol(
                    name=label,
                    type=N_SECT,
                    sect=1,  # __text section
                    value=label_offset,
                    extern=False
                ))
                sym_idx = builder.get_symbol_index(label)
                
                # Add relocation for RIP-relative reference
                # X86_64_RELOC_SIGNED (1) for RIP-relative
                builder.add_relocation("__text", Relocation(
                    r_address=text_offset,
                    r_symbolnum=sym_idx,
                    r_pcrel=True,
                    r_length=2,  # 32-bit displacement
                    r_extern=True,
                    r_type=X86_64Reloc.SIGNED
                ))

        # The local-branch relocations prepared above: the target's symbol
        # (shared with the RIP-relative block, which may already have defined
        # it), then a 32-bit BRANCH.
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
                r_type=X86_64Reloc.BRANCH))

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
            _nsym = macho_symbol_name(sym)
            if _nsym in _sym_added:
                continue
            _sym_added.add(_nsym)
            builder.add_symbol(Symbol(
                name=_nsym,
                type=N_UNDF,
                extern=True
            ))

        # Add symbols for exported functions (with mangled names). The dylib
        # path calls this method a second time, after the first compile's
        # `info` told it which entry points the library exposes.
        labels = info.get("labels", {})
        if exports:
            for exp in exports:
                symbol = exp.get("symbol")
                name = exp.get("name")
                if symbol and name and name in labels:
                    _xsym = macho_symbol_name(symbol)
                    if _xsym in _sym_added:
                        continue
                    _sym_added.add(_xsym)
                    addr = labels[name]
                    builder.add_symbol(Symbol(
                        name=_xsym,
                        type=N_SECT,
                        sect=1,  # __text section
                        value=addr - base_addr,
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
        return builder.build()

    @property
    def func_name(self):
        return self._current_function or ""

    # ── functions ────────────────────────────────────────────────────

    def _emit_function(self, f: F.FunctionDef, label: str = None) -> None:
        self._current_function = f.name
        self._cur_fn = f
        # The loop-bound flags of this body, BEFORE any store or load can
        # happen in it: the prologue's own `_store_var` calls (argument homes)
        # run through the flag hook, and a flag table that is set later would
        # miss a store of a flagged name that the prologue makes.
        # `model.loop_bound_flags` is the one reader, shared with arm64's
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
        # The by-reference RECEIVER locals and the statement-call ids, BEFORE the
        # allocation: `_allocation_split` reads `f._address_taken` to decide which
        # names get a register, and `_address_taken_for` asks
        # `model.statement_call_ids` while it walks, so both have to be current
        # for THIS function.  arm64's `_emit_function` does it in this order and
        # for this reason — and the cross-module hand-offs can only be added here,
        # because `_prepare_functions` runs before the imports resolve and has no
        # declaration to ask.
        self._statement_calls = M.statement_call_ids(f)
        self._address_taken_for(f)
        # This function's LOCAL names, which is what decides whether a bare
        # name is served from `__DATA` or from a register — see
        # `model.module_slot_for`. Built from the same shared allocation order
        # registers come from, so the two cannot disagree.
        self._fn_local_names = set(_allocation_order(f))
        # THIS DEFINITION's entry label, from the pre-pass in `compile()` —
        # not `f.name`, which is the name a CALL uses and which a second
        # definition of the same name shares.
        self.asm.label(label if label is not None else f"{f.name}__def1")

        var_names = _allocation_order(f)
        # The RETURNED-FRAME convention, set up before the locals so the hidden
        # word has a home of its own: a function that returns a frame address
        # takes one extra trailing argument — the address of a block in its
        # CALLER's scratch — and `return <frame>` becomes "copy the block to
        # that word, return that word".  The word is an ordinary local so that
        # it goes through `_load_var`/`_store_var` like every other value on
        # this path, which is what keeps a spilled home and a register home
        # from being two different addresses for the same thing.
        self._image_returns_frame = dict(
            getattr(f, "_image_returns_frame", None) or {})
        # The same shape for a CONTAINER this image hands back, published beside
        # it by the same pass (`formal/build.py`'s `check_module_symbols`) and
        # for the same reason: the sizes belong to the CALLEE's body and the
        # emitter asking is the caller's, with no unit in hand.
        self._image_returns_container_bytes = dict(
            getattr(f, "_image_returns_container_bytes", None) or {})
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
            # entry is already known, and with the SHARED message so arm64 says
            # the same thing about the same program.
            raise CodegenError(M.entry_frame_return_refusal(f.name))
        if self._returns_frame is not None and getattr(
                f, "_frame_return_problems", None):
            # The build pass parked a returned-frame refusal for this function
            # and its entry points raise it after the imports resolve. Reaching
            # an emitter with one still parked means this function was compiled
            # outside those entry points, and compiling it would emit a plain
            # address return on the paths that do not return a frame. The SAME
            # text either way, because it is the same parked message.
            raise CodegenError(f._frame_return_problems[0])
        # The BY-REFERENCE RECEIVER, the other hidden convention, read off the
        # function node for arm64's reason: `formal/build.py`'s
        # `_take_the_receiver_by_reference` decided it from the receiver's
        # declared convention and the owner's field count, and this emitter must
        # not answer that question a second time.  `_recv_ref_receiver` names
        # the receiver whose value lives in the CALLER's one-word cell at the
        # address this function receives in argument 0; `_recv_ref_sites` is
        # this function's own table of the hand-offs it MAKES.
        self._recv_ref_receiver = getattr(f, "_recv_ref_receiver", None)
        self._recv_ref_sites: dict = dict(
            getattr(f, "_recv_ref_sites", None) or {})
        if self._returns_frame is not None:
            var_names = list(var_names) + [_SRET_LOCAL]
        if self._recv_ref_receiver is not None:
            var_names = list(var_names) + [_RECV_CELL_LOCAL]
        n_reg = min(register_home_count(f) + len(var_names)
                    - len(_allocation_order(f)), len(CALLEE_SAVED))
        self._var_regs = {name: CALLEE_SAVED[i]
                          for i, name in enumerate(var_names[:n_reg])}
        self._var_spills = {name: i
                            for i, name in enumerate(var_names[n_reg:])}
        self._spill_bytes = 8 * len(self._var_spills)
        # Frame geometry, all as negative offsets from RBP. RBP is 16-byte
        # aligned (RSP is 8 mod 16 at entry and PUSH RBP makes it 16 mod 16),
        # so a 16-aligned total keeps every call site aligned:
        #
        #   -8                        saved RBP
        #   -8*(1+i)                  saved callee-saved registers holding locals
        #   -8*(n_reg+1+i)            spill slots
        #   -top .. -(top+_BLOB)      container blobs, cursor growing UP from
        #                              the frame bottom and capped at -top
        #   -(top+_BLOB) .. -(top+_BLOB+_TEMP_SLACK)   pushed temporaries
        #                              (RSP lives at the bottom, and only ever
        #                              moves below it, so it cannot reach a
        #                              blob or a spill slot)
        self._top_bytes = 8 * (len(self._var_regs) + len(self._var_spills))
        self._blob_bytes = M.frame_scratch(f, _BLOB_BYTES)
        self._blob_base = -(self._top_bytes + self._blob_bytes)
        self._blob_cap = -self._top_bytes
        # Receiver frames occupy the BOTTOM of the blob region and the blob
        # cursor starts above them. arm64's `_emit_function` says why this is
        # the placement; the short version is that a callee's whole frame lies
        # below the caller's RSP, so a callee's frames and blobs are both below
        # every frame the caller owns, and a blob made in the same function
        # cannot land on one.
        self._frame_sites = M.struct_constructor_sites(f, self._structs)
        # The BLOCK size, not the frame size: a site whose struct has a
        # typed-nested field reserves that nested frame too, and the blob cursor
        # has to start above the lot or a blob would land on one.  Reading the
        # block from the shared model rather than summing frame bytes here is
        # what keeps the two backends reserving the same bytes in the same
        # order — and it is `struct_constructor_site_bytes`, not
        # `struct_frame_block_bytes`, because a ONE-FIELD struct whose sole field
        # holds a frame reserves the NESTED block alone (there is no object: the
        # value is the nested frame's address).  arm64's twin, and the same
        # shared reader, so the two cannot reserve different amounts.
        self._frame_recv_bytes = sum(
            M.struct_constructor_site_bytes(st, self._structs)
            for st, _off, _nested in self._frame_sites.values())
        # Blocks for frames this function RECEIVES from a callee that returns
        # one.  The same region as the constructor frames and for the same
        # reason: a returned block has exactly the lifetime a local one has,
        # so it goes at the bottom of the blob region and the blob cursor
        # starts above the lot.  The layout is the shared model's, so the two
        # machines reserve the same bytes at the same offsets.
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
        # actually is.  The x86-64 twin of arm64's, and it is the same table
        # rather than a re-derivation: a copy's soundness rests entirely on
        # recognising the source, and two recognitions could disagree.
        self._frame_candidates = dict(
            getattr(f, "_frame_candidates", None) or {})
        # `{name: [StructDef, …]}` — the ONE-WORD mirror, published for the same
        # reason and read by the same consumer as arm64's: a struct of one field
        # has no block, so the name holds a plain word that IS its only field
        # and no frame table has anything to say about it.
        self._one_word_candidates = dict(
            getattr(f, "_one_word_candidates", None) or {})
        # The x86-64 twin of arm64's, from the same function table: a
        # construction argument has to be told apart from a container returned
        # by a callee, and the declared return type is only the first of the two
        # sources — a callee that declares NO return type is read from its
        # return statements, in the same `CalleeReturnTable` both backends
        # build, so the two cannot disagree about a program.
        self._return_types = M.CalleeReturnTable(
            self._functions.values(), int_names=TYPE_NAMES,
            string_names=STRING_TYPE_NAMES)
        # The x86-64 twin of arm64's, from the same two functions in the same
        # shared model: what an UNANNOTATED parameter holds, agreed over every
        # call site of its function in the image.
        self._param_kinds = M.ParameterKindReader(
            self._functions.values(), self._return_types)
        self._list_cursor = (self._blob_base + self._frame_recv_bytes
                             + self._ret_frame_bytes)
        self._materialised = {}
        # The comprehension-element RELOCATION context: `(res_offset, cap)`
        # pushed by `_emit_compr_gen`'s leaf around an element
        # `model.comprehension_element_is_relocatable` accepts, so the
        # container literals the element builds reserve a `cap`-slot array
        # and recompute their base from the result's count
        # (`_emit_relocated_blob_base`) instead of one shared blob the
        # per-iteration copy would alias. Empty otherwise; arm64's twin.
        self._compr_reloc = []
        # Blocks for CONTAINERS this function RECEIVES from a callee that
        # returns one, and the COPY after each such call that fills them.  The
        # third kind of block in the same region as the constructor frames and
        # the returned-frame blocks, for arm64's reason read above: a block
        # reserved here is in THIS function's frame, so it lives exactly as long
        # as the value bound to it.
        #
        # `_image_returns_container_bytes`, NOT `self._image_returns_frame`:
        # the two tables answer different questions about the same kind of
        # value, and one is BYTES rather than a struct.  arm64's twin, over the
        # same shared model, so the two reserve the same bytes at the same
        # offsets and one source reserves the same blob on both machines.
        self._ret_blob_sites = M.container_returned_blob_sites(
            f, self._image_returns_container_bytes)
        self._ret_blob_base = (self._frame_recv_bytes + self._ret_frame_bytes)
        self._ret_blob_bytes = sum(v[0] for v in self._ret_blob_sites.values())
        self._list_cursor += self._ret_blob_bytes
        # The check arm64 makes against `_blob_cap`, asked here through the two
        # shared accessors because this backend states the budget as a SIZE and
        # the region's top as a negative frame OFFSET (see `_blob_available`).
        if self._blob_used() > self._blob_available():
            raise CodegenError(M.frame_blob_refusal(
                "a container handed back by a call",
                self._blob_used(), self._blob_available()))
        self._frame_bytes = _align16(self._top_bytes + self._blob_bytes
                                     + _TEMP_SLACK)


        self._call_types = {
            g.name: resolve(parse_type_name(g.return_type) or DEFAULT_INT_TYPE)
            for g in self._functions.values()
        }
        self._vtypes = function_var_types(f, self._call_types)
        self._for_depth = 0
        # …and the BLOB-walk depth beside it, which counts only
        # `for x in <container>`.  `_for_depth` above counts a
        # `for … in range(...)` as well, and a `del d[k]` inside a
        # range loop is legal CPython, so the two are different
        # questions — arm64's twin is `_for_list_depth`.
        self._for_blob_depth = 0
        self._compr_depth = 0
        self._compr_scopes = []
        self._container_ctx = 0
        self._string_vars = set()
        self._dict_vars = set()
        self._set_vars = set()
        self._tuple_vars = set()
        self._range_vars = set()
        # …seeded with the module globals this function mentions, because the
        # literal that says what they hold is in the MODULE's statement list and
        # `_note_binding` only ever sees this function's. Seeded BEFORE the body
        # is walked, and not instead of it: a name the function also binds is
        # still module-scoped until the local store, which is the same
        # order-dependent rule the local marks already implement.
        self._note_global_kinds(f)
        self._blob_vars = set()
        self._blob_var_est = {}
        self._blob_loop_stack = []
        self._fd_vars = set()
        self._conversion_vars = set()
        self._template_part_vars = set()
        self._str_lit_vals = M.once_bound_string_literals(f)
        # `comptime NAME = value` bindings in scope, and the list-valued ones
        # kept as their AST. Reset per function, exactly like the tables above:
        # a comptime binding is compile-time state local to the body that
        # declares it, and carrying one across a function boundary would make
        # a name resolve in a function that never wrote it.
        self._comptime_vals: dict = {}
        self._comptime_list_asts: dict = {}
        self._pending_finally = []
        self._emitting_finally = set()
        self._finished_finally = set()
        # What each local holds (see model.ValueKinds) and how much room each
        # list literal needs for `append`. Whole-function properties, so they
        # are computed once here rather than guessed at each use site.
        self._vkinds = self._scan_value_kinds(f)
        # A parameter that call sites pass a set to is a set — but it has no
        # binding in the body, so `_note_binding` never marks it.
        self._seed_set_like_params(f)
        # The same whole-function property as `_vkinds`, for the same reason:
        # `{name: DictExpr}` for the locals whose only binding is a dict
        # literal, so a `**d` spread is un-spread exactly like a literal.
        self._spread_mappings = self._vkinds.dict_inits()
        self._list_caps, self._list_caps_by_name = self._scan_list_caps(
            f, self._vkinds)
        # The `update` room census, once per compile (see `__init__`): what
        # each dict literal of the image must reserve beyond its own census
        # because a call site hands it to a function that updates the
        # parameter it lands in. `dict_store_capacity` adds it to the
        # reservation `_emit_dict` reads, so an insert the store census never
        # saw still has room, and the run-time check in each arm is the net
        # for the executions a site-count cannot bound.
        if self._update_room_tables is None:
            self._update_room_tables = M.dict_update_room(
                self._functions.values())
        self._update_room = self._update_room_tables[1]
        self._dict_caps, self._dict_caps_by_name = M.dict_store_capacity(
            f, M.dict_store_sites(f),
            incoming=self._update_room_tables[0])

        # Prologue: establish the frame pointer, reserve the frame, spill the
        # callee-saved registers this function borrows into the frame's tail
        # (they hold locals, so the CALLER's values have to survive a
        # recursive or nested call), then move each incoming argument home.
        #
        # **The stack-floor guard goes FIRST, before the `sub` below, and that
        # position is load-bearing rather than tidy** — the same fix and the same
        # reasoning as arm64's (`_emit_stack_floor_guard` there, and
        # `model.stack_floor_budget_for_limit` for the measurement). It used to be emitted
        # immediately after `sub rsp, _frame_bytes`, so by the time it compared
        # anything this function's frame had been reserved and the frame pointer
        # pushed: the frame that crossed the real stack limit had already TOUCHED
        # the memory below it, and no arithmetic in the guard could have saved
        # the process. Only visible where the usable stack is a whole number of
        # frames, which is why it survived — the default macOS stack is 8 MiB and
        # this backend's frame is 16 KiB plus spills, so `8192*1024/16640` is not
        # an integer and the extra frame lands in `STACK_FLOOR_MARGIN_BYTES`.
        if self.func_name in self._guarded_names:
            self._emit_stack_floor_guard()
        self.asm.emit(encode_push_r64(Reg.RBP))
        self.asm.emit(encode_mov_r64_r64(Reg.RBP, Reg.RSP))
        self.asm.emit(encode_sub_r64_imm32(Reg.RSP, self._frame_bytes))
        # The module-global initializer, LAZILY — the x86-64 twin of arm64's,
        # emitted at the same point in the prologue for the same reason. See
        # `_emit_global_init` and `model.initialization_is_lazy`.
        if M.function_touches_globals(f):
            self._gi_counter += 1
            self._emit_global_init(skip_label=f"__gi_done_{self._gi_counter}")
        for i, reg in enumerate(self._var_regs.values()):
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, self._saved_reg_off(i),
                                              reg))
        # The INCOMING arguments in ABI order, which is NOT `f.params` for a
        # generic: a `def f[a, b](x, y)` declares comptime parameters first and
        # the call site passes their bracket expressions ahead of the runtime
        # ones, so `a` is argument 0 and `x` is argument 2.
        #
        # This backend read `f.params` here, which is correct for every function
        # without comptime parameters and MISALIGNED by one register for every
        # function with them — and the misalignment was invisible until the call
        # site began passing the bracket expressions too, at which point a bare
        # `f(3, 7)` read `x` as the `a` slot and returned 3 where the source
        # says 307.  `model.incoming_args` is arm64's reader and is the shared
        # one (comptime parameters first, as type None because they arrive as
        # full words with no declared width to normalize to), so this is the same
        # question asked in the same order rather than a second rule.
        params = M.incoming_args(f)

        if len(params) > _MAX_INCOMING_ARGS:
            # The other end of the same refusal. `_emit_call` catches a call
            # SITE with too many arguments, but a function can also be REACHED
            # without one — a dylib export, a reflection-resolved call, an
            # imported module's function — and a callee reached that way read
            # past the register file.  Refusing here means the arity is
            # rejected whichever way the function is entered.
            #
            # The limit is `_MAX_INCOMING_ARGS` and not `len(ARG_REGS)` because
            # the seventh argument onwards is a STACK argument, not an error:
            # SysV AMD64 puts arguments 0..5 in the argument registers and the
            # rest in the caller's frame at ascending offsets from the RSP the
            # callee enters with.  See `_load_home_from_stack` below, the other
            # half of the same convention as `_emit_call`'s `SUB`/`ADD`.
            raise CodegenError(
                f"{f.name}: {len(params)} parameters exceeds the "
                f"{_MAX_INCOMING_ARGS} the formal x86-64 ABI passes "
                f"({len(ARG_REGS)} in registers and "
                f"{_MAX_INCOMING_ARGS - len(ARG_REGS)} on the stack)")
        # Which incoming argument is the BY-REFERENCE RECEIVER, if this is such a
        # function.  Not 0 unconditionally: a generic method's comptime
        # parameters are LEADING arguments (`model.incoming_args`, and
        # `_emit_call` prepends the bracket expressions), so
        # `def bump[T: Int](out self, k: Int)` receives its cell in RSI.
        recv_idx = (len(_comptime_param_names(f))
                    if self._recv_ref_receiver is not None else None)
        for i, (pname, ptype) in enumerate(params):
            ptype_t = parse_type_name(ptype) or DEFAULT_INT_TYPE
            if i < len(ARG_REGS):
                if i == recv_idx:
                    # The receiver arrives as the ADDRESS of a one-word cell the
                    # CALLER owns, not as the receiver.  Park the address in a
                    # home (every exit needs it, and RDI..R9 are caller-saved),
                    # then read the word out of the cell and put THAT in the
                    # receiver's home — so the body's `self._value` still rewrites
                    # to `self` and every lowering below is unchanged, which is
                    # the point of doing it in the prologue rather than rewriting
                    # the body's field accesses.  R11 is the scratch both the
                    # returned-frame hidden word and `_store_var`'s frame-slot
                    # path already use, and `_move_incoming_home` places a value
                    # in a register home or a spill slot from any source
                    # register — which is why this needs no special case for
                    # `i == 0` the way arm64's does.
                    self._store_var(_RECV_CELL_LOCAL, ARG_REGS[i])
                    self.asm.emit(encode_mov_r64_rm64(Reg.R11, ARG_REGS[i], 0))
                    self._move_incoming_home(pname, Reg.R11, ptype_t)
                    continue
                self._move_incoming_home(pname, ARG_REGS[i], ptype_t)
            else:
                self._load_home_from_stack(pname, i, ptype_t)
        # The RETURNED-FRAME hidden word, in the register the caller passed it
        # in.  It is moved home and NOT extended: it is an address, and
        # narrowing it would be a pointer into the low half of a stack.
        if self._returns_frame is not None:
            sret_arg = len(params)
            if sret_arg >= len(ARG_REGS):
                raise CodegenError(
                    M.returned_frame_convention_refusal(f.name, sret_arg)
                    or f"{f.name} needs one hidden word for the caller's block "
                       f"and there is no argument register left for it")
            self.asm.emit(encode_mov_r64_r64(Reg.R11, ARG_REGS[sret_arg]))
            self._store_var(_SRET_LOCAL, Reg.R11)

        # A loop-bound flag starts UNBOUND, the state the function entry has:
        # nothing has stored the name yet, so the read after an empty range
        # must take the error edge. Emitted after the frame is reserved,
        # because a flag in a spill slot is addressed from the frame pointer,
        # and after the argument stores above, which R11 moves through.
        for _lb_name in self._lb_flags.values():
            self._emit_mov_imm(Reg.R11, 0)
            self._store_var(_lb_name, Reg.R11)

        for stmt in f.body:
            self._emit_stmt(stmt)

        # The one place every unbound check branches to: the image has no way
        # to mean "unbound", so the read takes an error exit rather than
        # answering the caller's leftover — the same `TEST`/`JZ` → exit(1)
        # shape the divide-by-zero guard emits, which is what keeps the proof
        # generators' walk from meeting an instruction it has no step for. It
        # sits after the body so the branch is forward everywhere, and before
        # the fall-through epilogue so a body that falls off its end still
        # reaches its own return.
        if self._lb_flags:
            falls = None if _always_returns(f.body) \
                else self._lb_unbound_label + "_not"
            if falls:
                self._emit_jmp(falls)
            self.asm.label(self._lb_unbound_label)
            self._say_unbound(self._lb_flags)
            self._emit_call_exit(1)
            if falls:
                self.asm.label(falls)

        if not _always_returns(f.body):
            if self._recv_ref_receiver is not None:
                # A body that falls off its end is an exit like any other, and it
                # is the one that used to be reached by the appended
                # `return self`.  The `mov rax, 0` is the same word it emitted
                # for every other fall-through, and the caller of a mutator
                # ignores it.
                self._emit_receiver_writeback()
            self._emit_mov_imm(Reg.RAX, 0)
            self._emit_epilogue()

        self._current_function = None

    def _emit_epilogue(self) -> None:
        """Restore the borrowed callee-saved registers, then leave; ret.

        The save/restore of the registers holding locals is the whole reason
        they are callee-saved: a call in this function would otherwise destroy
        the caller's copy. `leave` alone cannot do it — it moves RSP back to
        the frame pointer and pops RBP, abandoning the frame (and the saved
        registers with it) — so each one is reloaded from its frame slot
        first.

        The slots are addressed off RBP, so the restore does not depend on
        where RSP happens to be."""
        for i, reg in enumerate(self._var_regs.values()):
            self.asm.emit(encode_mov_r64_rm64(reg, Reg.RBP,
                                              self._saved_reg_off(i)))
        self.asm.emit(encode_leave())
        self.asm.emit(encode_ret())


    def _push_slot(self, reg: Reg) -> None:
        """Push `reg` as a 16-byte slot (see _SLOT)."""
        self.asm.emit(encode_sub_r64_imm32(Reg.RSP, _SLOT))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, reg))

    def _pop_slot(self, reg: Reg) -> None:
        """Pop a 16-byte slot into `reg` and release it."""
        self.asm.emit(encode_mov_r64_rm64(reg, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT))

    def _move_incoming_home(self, name: str, src: Reg, ptype_t) -> None:
        """Put the incoming word in `src` into parameter `name`'s home.

        One rule for BOTH halves of the SysV argument convention, which is why
        the register path and `_load_home_from_stack` below both end here: a
        seventh argument must be normalized and stored by exactly the code a
        sixth one is, and a second copy of the rule is a second answer.

        A register home MOVs and is then normalized; a spill home is written by
        `_store_var`, which does its own narrowing. Either way the incoming bits
        are normalized to the parameter's declared width: values are supposed to
        arrive already extended (the caller does it), but an extern caller need
        not, and a stale high word would poison every later comparison.
        """
        if name in self._var_regs:
            home = self._var_regs[name]
            if home != src:
                self.asm.emit(encode_mov_r64_r64(home, src))
            self._emit_extend(home, ptype_t)
        else:
            if src != Reg.R11:
                self.asm.emit(encode_mov_r64_r64(Reg.R11, src))
            self._emit_extend(Reg.R11, ptype_t)
            self._store_var(name, Reg.R11)

    def _load_home_from_stack(self, name: str, index: int, ptype_t) -> None:
        """`[RBP + 16 + 8·(index - 6)]` → parameter `name`'s home, the stack
        half of SysV AMD64.

        The counterpart of `_move_incoming_home` for the arguments that have no
        register.  The offset is `[RBP + 16 + 8k]` and not `[RSP + 8k]` because
        the prologue above has already moved RSP past the whole frame, and the
        frame POINTER is what still names where the caller put them: 16 is the
        saved RBP at `[RBP+0]` plus the return address at `[RBP+8]`.  Every one
        of these offsets is ABOVE RBP and every spill slot is below it, so a
        parameter's home can never land on the argument it is being loaded from
        — the same property arm64 gets from `[X29 + 16 + 8k]`.

R11 is the address scratch `_store_var` uses on the spill path, so the
        load goes into R11 and the home assignment follows; it never borrows the
        scratch for the address itself, which would overwrite the value before the
        store.  The displacement grows at 8 bytes per argument and crosses
        127 at the FIFTEENTH stack argument — parameter index 20, measured:
        index 19 encodes `4c 8b 5d 78` and index 20 `4c 8b 9d 80 00 00 00` —
        so `formal/x86_64.py`'s `_rm_disp` emits a disp32 for the last four
        parameters a 24-argument function can have, and needs no change to do
        it.  The disp32 LOAD that produces is `x86_step_mov_rm64_mem_disp32` in
        `lib/X86.lean` (measured applicable at a real encoding by
        `formal/x86_64_model_coverage_test.py`); what the disp32 form is NOT is
        reachable by a generated end-to-end proof yet, because the path through
        a call this wide does not close —
        `bugs/FORMAL_x86_64_endtoend_chain_times_out_past_a_hundred_steps.md (deleted)`.
        """
        self.asm.emit(encode_mov_r64_rm64(
            Reg.R11, Reg.RBP, _STACK_ARG_OFF + 8 * (index - len(ARG_REGS))))
        self._move_incoming_home(name, Reg.R11, ptype_t)


    def _saved_reg_off(self, index: int) -> int:
        """RBP-relative slot holding the `index`-th borrowed callee-saved
        register. The first slot below RBP is the saved RBP itself, so these
        start at -8."""
        return -8 * (1 + index)

    def _spill_off(self, name: str) -> int:
        """RBP-relative slot for `name`'s spill home (negative).

        Spill slots sit below the saved-register area, so a spilled local and
        a borrowed register can never name the same 8 bytes."""
        return -8 * (len(self._var_regs) + 1 + self._var_spills[name])

    def _load_var(self, name: str, dst: Reg) -> None:
        """dst = local `name`. Register homes MOV; spill slots load from
        [RBP + off]. A name in none of those tables is REFUSED, with the name.

        It used to read 0, and arm64's answer to the same name was X19 — the
        two architectures disagreeing about one program, which is the failure
        this project cannot have. The immediate 0 was the more plausible of
        the two and the more dangerous: `G = 5` at module level, read from a
        function, returned 0 here and 10 on arm64 where the source says 5.
        Neither was an answer; both were a register. A global needs storage
        with static duration and this path has none, so the name is placed by
        `formal/model.py`'s module symbol table (a folded literal is
        substituted at the read, in `formal/build.py`) or it is not placed at
        all, and "not placed" is a refusal.

        A FRAME SLOT (`h.x`, `h` holding the address of `x`'s frame) is a
        memory access rather than a local: `mov dst, [h + 8*slot]`. It is
        intercepted here, and not at the read sites, because every read of a
        field on this path already funnels through this one function — the
        same interception, and the same reason for it, as arm64's."""
        # A loop-bound flag gates the read: `name` is a `for` target whose
        # range is a run-time fact, the build-time state says the flag may be
        # ZERO here, so ask at run time — load the flag, test it, branch on
        # zero to the function's one unbound exit. The same `TEST`/`JZ` →
        # `exit(1)` shape the divide-by-zero guard emits, recorded as a
        # cond-branch for it. Every read of a local funnels through here,
        # which is what makes this one branch and the flag SET (in
        # `_store_var`) the whole discipline. A name not flagged in this body
        # skips it; a flag home (`_lb{i}`) is never a key of `_lb_flags`, so
        # the recursion terminates on the first step.
        lb = self._lb_flags.get(name)
        if lb is not None and name in self._mub:
            self._load_var(lb, Reg.R11)
            self.asm.emit(encode_test_r64_r64(Reg.R11, Reg.R11))
            self._record_cond_branch()
            self._emit_jcc(COND_E, self._lb_unbound_label)
        slot = self._frame_slots.get(name)
        if slot is not None:
            self._load_var(name.rsplit(".", 1)[0], Reg.R11)
            self.asm.emit(encode_mov_r64_rm64(dst, Reg.R11, 8 * slot))
            return
        gslot = M.module_slot_for(name, self._fn_local_names)
        if gslot is not None:
            self._emit_global_load(gslot, dst)
            return
        # A NESTED frame slot is TWO loads.  Checked before the one-load table
        # would matter if the key could collide, and before the register and
        # spill homes for the reason that matters: an x86-64 backend with no
        # globals reads an unknown name as 0, so a missing entry here is a
        # silent zero rather than a wrong register.
        nested = self._frame_nested_slots.get(name)
        if nested is not None:
            # One entry per LEVEL, not one entry per chain:
            # `formal/build.py`'s `_fill_chain_levels` publishes `h.a`, `h.a.b`,
            # `h.a.b.c` … and the recursion below is what turns a read of the
            # last of those into the sequence of loads the others describe. R11
            # carries the middle frame's ADDRESS, so the last step reads the
            # VALUE into `dst`. The arm64 twin of this is the same two steps
            # over X17.
            outer, _dot, _rest = name.rpartition(".")
            self._load_var(outer, Reg.R11)
            self.asm.emit(encode_mov_r64_rm64(dst, Reg.R11, 8 * nested))
            return
        if name in self._var_regs:
            r = self._var_regs[name]
            if dst != r:
                self.asm.emit(encode_mov_r64_r64(dst, r))
            return
        if name in self._var_spills:
            self.asm.emit(encode_mov_r64_rm64(dst, Reg.RBP,
                                              self._spill_off(name)))
            return
        # A TYPE name read as a value is the FOURTH place a name's value comes
        # from, after the three above, and it is asked HERE — at the end, where
        # the immediate-0 fall-through used to be — for two reasons. It is the
        # only reader of "does this name have a home" in the file, so putting
        # the tag anywhere earlier would mean a second one: measured, an arm in
        # `_emit_expr` before `_load_var` made `var Int = 7; printf("%d", Int)`
        # print the TAG of the type `Int` instead of the local's 7, silently
        # and on every such program. And a type has no home by definition, so
        # "no home" and "is a type" are not in competition here — they are the
        # same observation read twice.
        #
        # Asked of the shared model reader so this architecture and arm64
        # cannot answer `t == Int32` differently, which for a tag is not a
        # diagnostic that differs but a comparison that comes out one way on one
        # side. `formal/build.py` places the name in a pre-pass, so a type
        # reaching here is a route that pass does not model, and the tag is
        # still the answer rather than the fall-through.
        tag = M.type_tag_for_name(name)
        if tag is not None:
            self._emit_mov_imm(dst, tag)
            return
        # A FUNCTION of THIS image, read as a value, is its CODE ADDRESS.  Last
        # of the homes and not the first, because that is what makes shadowing
        # free: a local or a parameter spelled like a function is found by one
        # of the arms above and never reaches here, which is the case
        # `test_formal_specialization.py`'s shadowing guard pins.
        #
        # It is `LEA r, [rip + d]` and nothing else, and it is the addressing a
        # STRING LITERAL's address already uses two lines of `_emit_comptime_val`
        # away — so the one thing being invented here is that the label is code
        # rather than data.  The `rip` relocation is back-patched by `resolve()`
        # from the label table, and `compile()` binds a function NAME to its
        # entry label after every body is out, so a function read as a value
        # before its own definition is emitted is the same address a direct call
        # to it reaches.
        if name in self._functions:
            self.asm.emit(encode_lea_r64_rip(dst, 0))
            self.asm.emit_label_rip(name, here_offset=-4)
            return
        raise CodegenError(self._no_home(name))

    def _no_home(self, name: str) -> str:
        """The refusal for a name with no register, spill slot or frame slot.

        The same words arm64's `_no_home` gives, from the same model function,
        because the two architectures are one language implementation: this
        read used to be an immediate 0 here and X19 there, for one program."""
        holder = name.split(".", 1)[0] in self._frame_holders
        if "." in name:
            return M.field_access_refusal(name, self.func_name or "<module>",
                                          name.split(".", 1)[0], holder)
        # A FUNCTION of ANOTHER image, read as a value, has no address here.
        # This unit has the DECLARATION (it is how the callee's parameters are
        # bound for an ordinary call into a linked library) and no CODE — the
        # body is in the library, and materializing an address for it needs a
        # GOT slot this assembler does not fill for anything but a C symbol.
        # It used to be asked about `name in self._functions`, which `_load_var`
        # now answers before it comes here: a function of THIS image is a `LEA`
        # away and is lowered, so the arm is the cross-image case and
        # `model.function_value_refusal` is still the sentence for it.
        if name in self._extern_decls:
            return M.function_value_refusal(name,
                                            self.func_name or "<module>")
        return M.unresolved_name_refusal(
            name, self.func_name or "<module>",
            "the register allocator collected no home for it, so the emitter "
            "and the allocation walk disagree about this function's locals")

    def _emit_library_floor_init(self) -> None:
        """The LIBRARY's load-time stack-floor initializer, as a function.

        The x86-64 twin of arm64's `_emit_library_floor_init`, and the reason is
        the same: a library has no startup stub, so its floor word was never
        written and every guarded prologue compared against zero. The floor is
        anchored at LOAD time, the moment a program's is anchored at process
        entry; see the arm64 method for why the lazy store is wrong either way.

        The frame is `push rbp ; mov rbp, rsp`, and it is what keeps the
        `getrlimit` CALL aligned: the loader CALLS this with RSP 8 mod 16 (the
        return address is on the stack), and SysV wants RSP 16-byte aligned AT a
        `call`, so the push takes it to 0. The startup stub is the same shape
        for the same reason — it pushes its frame first and then reads the floor
        — with one extra 8-byte slot on the ELF arm, where the entry was
        JUMPED to and no return address is on the stack (see the call site in
        `compile`). `pop rbp ; ret` returns to the loader.
        """
        self.asm.label(M.LIBRARY_FLOOR_INIT_LABEL)
        self.asm.emit(encode_push_r64(Reg.RBP))
        self.asm.emit(encode_mov_r64_r64(Reg.RBP, Reg.RSP))
        self._emit_stack_floor_init()
        self.asm.emit(encode_pop_r64(Reg.RBP))
        self.asm.emit(encode_ret())

    def _emit_stack_floor_init(self) -> None:
        """Read `RLIMIT_STACK` once and park the floor in `__DATA`.

        Called from the STARTUP STUB (`compile`'s `emit_startup` branch, before
        the entry function is called) and from the LIBRARY's load-time
        initializer (`_emit_library_floor_init`), both outside every function
        body. That placement is the whole reason this is its own method. See the
        note at the call site: a `getrlimit` inside a guarded prologue ends that
        function's path tree at the call, because
        `formal/x86_64_endtoend_test.py::_tree` proves a call that leaves the
        image as a leaf.

        The arithmetic is `model.stack_floor_budget_for_limit`, and it is
        `budget = min(BUDGET, max(limit - MARGIN - frame, MIN))` clamped with
        two taken-or-not branches rather than two `cmov`. The `cmov` is one
        instruction shorter and branchless, and it is what this emitter reached
        for first; `lib/X86.lean` has no `cmov` arm at all, so a `cmov` here
        costs a new model arm, a new theorem and a new `_FORMS` row, and two
        branches cost none of that. This is also where
        `formal/x86_64.py::encode_cmov_r64_r64`'s operand order matters and was
        got wrong: Intel's `CMOVcc r, r/m` puts the DESTINATION in the ModRM
        reg field, the opposite of every `_alu_rr` encoder beside it, so the
        first version clamped the wrong register and every depth exited 139 with
        the guard plainly present in the disassembly.

        RSP is not touched, which is what `stack_scratch_offset` and
        `stack_scratch_offset` is for: the 16-byte `struct rlimit` goes in
        `__DATA` because every stack answer corrupts the program. There is no
        argument to park here at all — this runs before the startup stub
        materialises any, which is the other half of why it runs there.
        """
        if self._globals_base is None:
            return
        scratch = M.stack_scratch_address(self._globals_base)
        limit_word = M.stack_limit_address(self._globals_base)
        floor = M.stack_floor_address(self._globals_base)
        clamp1 = "sfinit_c1"
        clamp2 = "sfinit_c2"
        self._lea_abs(Reg.R11, limit_word)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
        # `mov` does not set flags, so without this `test` the `jne` would read
        # whatever the CALLER last compared.
        self.asm.emit(encode_test_r64_r64(Reg.R10, Reg.R10))
        self.asm.emit(encode_jne_rel32(0))
        self.asm.emit_label_rel32("sfinit_done", here_offset=-4)
        # `getrlimit(RLIMIT_STACK, &rlim)`: RDI is the resource and RSI the
        # `struct rlimit`, whose FIRST word is `rlim_cur` on both targets this
        # emits for (`__rlim_t` on Darwin, `__rlim64_t` on Linux, both
        # `unsigned long`). `rlim_max` is not read.
        self._lea_abs(Reg.RSI, scratch)
        self._emit_mov_imm(Reg.RDI, M.RLIMIT_STACK)
        self._emit_mov_imm(Reg.RAX, 0)      # AL = 0, not varargs
        self._emit_extern_call("getrlimit")
        # **RSI is caller-saved, so it does NOT still point at the struct** after
        # the call — reading `(%rsi)` reads whatever the callee left there. Both
        # addresses are re-derived from their link-time constants for that
        # reason; reading the returned `rlim_cur` through a register the callee
        # was free to destroy is how `def main(): printf("hi")` died with SIGSEGV
        # at every depth with every emitted instruction individually correct.
        self._lea_abs(Reg.RSI, scratch)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))
        self._lea_abs(Reg.R11, limit_word)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        # budget = limit - (MARGIN + frame). The frame is charged here because
        # the floor is an ABSOLUTE SP and every caller after this one is deeper
        # than this one: a floor that ignored its own frame would let one more
        # frame through than the budget allows. That is the same correction
        # `model.stack_floor_budget_for_limit` makes on the arm64 side.
        self._emit_mov_imm(Reg.R9, M.STACK_FLOOR_MARGIN_BYTES + self._frame_bytes)
        self.asm.emit(encode_sub_r64_r64(Reg.R10, Reg.R10, Reg.R9))
        # MAX with MIN: `cmp r10, r9` computes `r10 - r9`, so carry is set
        # exactly when `r10 < r9` and `JAE` is its complement.
        self._emit_mov_imm(Reg.R9, M.STACK_FLOOR_MIN_BUDGET_BYTES)
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R9))
        self.asm.emit(encode_jcc_rel32(COND_AE, 0))
        self.asm.emit_label_rel32(clamp1, here_offset=-4)
        self._emit_mov_imm(Reg.R10, M.STACK_FLOOR_MIN_BUDGET_BYTES)
        self.asm.label(clamp1)
        # MIN with BUDGET: carry set when `r10 < BUDGET`, so `JB` skips the
        # assignment and the fall-through is the clamp.
        self._emit_mov_imm(Reg.R9, M.STACK_FLOOR_BUDGET_BYTES)
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R9))
        self.asm.emit(encode_jcc_rel32(COND_B, 0))
        self.asm.emit_label_rel32(clamp2, here_offset=-4)
        self._emit_mov_imm(Reg.R10, M.STACK_FLOOR_BUDGET_BYTES)
        self.asm.label(clamp2)
        # floor = SP - budget.
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RSP))
        self.asm.emit(encode_sub_r64_r64(Reg.R9, Reg.R9, Reg.R10))
        self._lea_abs(Reg.R11, floor)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R9))
        self.asm.label("sfinit_done")

    def _emit_stack_floor_guard(self) -> None:
        """The x86-64 twin of arm64's `_emit_stack_floor_guard`.

        Four instructions, all of them forms `lib/X86.lean` already has a step
        lemma for, and that constraint is the design rather than a coincidence:
        the WALKED sequence of a guarded function is what the corpus decoder has
        to name, and the floor is a `__DATA` word filled once at load time (by
        the startup stub, or by `_emit_library_floor_init` for a library), so the
        guard only has to LOAD it and compare. Every instruction the first attempt at a runtime-derived
        floor put here — `mov r64, imm64` for the `__DATA` addresses, `pop r64`
        for the parked argument, `alu_ri8:add`/`sub` for the alignment pair,
        `cmov` for the clamp, and the `call getrlimit` itself — was an
        instruction in EVERY prologue of EVERY image, and each one is a form the
        model had no step lemma for, so the whole corpus stopped building trees.
        None of them is here.

        The trap is the same as arm64's: STATUS 2 after a message, never a
        silent SIGSEGV, and the same `STACK_FLOOR_BUDGET_BYTES` cap so the two
        backends refuse at the same depth on the same program.

        So: **the floor is derived from the running process's real stack limit,
        but the derivation is a fact about the emitted text here and not
        something `x86_program` proves.** arm64's half keeps its read in the
        prologue where the walker sees it; this one moved it into the startup
        stub, which is emitted before any function body and is not part of any
        `_plan`'s decode range. That asymmetry is the price, and it is recorded
        rather than hidden.
        """
        if self._globals_base is None:
            return
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        ok_label = f"{fn}_sf{sid}_ok"
        floor = M.stack_floor_address(self._globals_base)
        self._lea_abs(Reg.R11, floor)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
        # RSP into R11 and the same `SP - floor` the arm64 half computes. The
        # stack grows DOWN, so having spent the budget is `SP < floor`, which is
        # the subtraction BORROWING and so carry SET; `JAE` is the complement, and
        # it branches OVER the trap so the trap is the fall-through and the
        # body's first instruction is the branch target — the same shape as
        # arm64's `B.HS` and the same shape as the divide-by-zero arm's.
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RSP))
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R10))
        self.asm.emit(encode_jcc_rel32(COND_AE, 0))
        self.asm.emit_label_rel32(ok_label, here_offset=-4)
        # The MESSAGE, before the exit — `model.stack_trap_message`, the
        # `*_message` member that was missing here, because this trap used to be
        # the only bounded stop on the path that said nothing at all: a status, no
        # output on either stream, and nothing to say which of the program's
        # bounds it hit.
        #
        # `_emit_overflow_diagnostic_call` rather than a hand-rolled sequence
        # because it returns the call site's ADDRESS, which the exit does not need
        # but the proof layer does. **Both calls are recorded as compiler traps**,
        # so `_program_externs` subtracts them and the run tests come back; a
        # `write` left unrecorded reads as a call the PROGRAM makes and suppresses
        # every run test on this backend, which is the failure
        # `test_formal_call_proof_gen.py::TestCompilerTrapIsNotAProgramCall`
        # exists to prevent.
        #
        # RSP is 8 mod 16 here — the guard runs before the prologue's `push rbp` —
        # and SysV wants 16 at a `call`, so the diagnostic aligns it the same way
        # the startup stub does.
        self.asm.emit(encode_sub_r64_imm32(Reg.RSP, 8))
        self._compiler_trap_addrs.append(
            self._emit_overflow_diagnostic_call(M.stack_trap_message()))
        self._compiler_trap_addrs.append(
            self._emit_call_exit(M.STACK_TRAP_STATUS))
        # `label`, not `emit_label_rel32`: this DEFINES where the branch above
        # goes, and it lands on the first instruction of the BODY. Recording a
        # relocation here would be a second branch to a label nothing defines.
        self.asm.label(ok_label)

    def _emit_overflow_diagnostic_call(self, text: str) -> int:
        """`write(2, text, len)`, returning the call site's address.

        `_emit_overflow_diagnostic` is the same sequence and returns nothing,
        because every other caller wants nothing — the trap wants the ADDRESS so
        it can record it in `_compiler_trap_addrs`. Two spellings of one sequence
        would be two implementations to keep equal, so this delegates:

            RDI = fd            RSI = text           RDX = length
            RAX = 0 (not varargs)  call write

        RSP is 16-byte aligned at the call — the guard runs after `push rbp` on
        this backend's current placement, and SysV AMD64 wants RSP 0 mod 16 there.
        The interned label is a `__TEXT` address reached by the RIP-relative LEA
        `_emit_overflow_diagnostic` already emits, so the string needs no
        relocation.
        """
        before = len(self.asm.extern_refs)
        self._emit_stop_diagnostic(text)
        if len(self.asm.extern_refs) == before + 1:
            return self.asm.extern_refs[-1][1]
        # No extern was recorded, which means the call did not go through
        # `_emit_extern_call`; a trap address that is not in `extern_calls`
        # cannot be subtracted by `_program_externs` and would silently read as a
        # program call, so say so here rather than returning a stale address.
        raise CodegenError(
            "internal: the stack trap's write(2) emitted no extern call, so its "
            "address cannot be recorded in info['compiler_traps']. Without it the "
            "x86-64 proof generator treats the compiler's own diagnostic as a call "
            "the PROGRAM makes and suppresses every run test on this backend.")

    def _emit_global_init(self, skip_label: str = None) -> None:
        """Fill every address-valued module-global slot, and set the flag.

        WHY CODE AND NOT A RELOCATION — the same answer, and the same
        measurement, as arm64's `_emit_global_init`: a classic dyld `REBASE`
        stream is parsed and then silently not applied on the macOS this backend
        runs on. A RIP-relative LEA is how a string literal's address already
        reaches a register here, and it is PC-relative, so it is correct under
        whatever slide dyld chose.

        `skip_label` is where control goes once the flag says the globals are
        already filled; see arm64's copy of this function and
        `model.initialization_is_lazy` for why the check exists at all.

        R10 and R11, the two the frame paths use for an address and a parked
        value; the prologue has saved the frame before this runs."""
        table = M.module_slots()
        base = self._globals_base
        if not table or base is None:
            if skip_label:
                self.asm.emit_label_rel32(skip_label, here_offset=-4)
            return
        image = M.build_data_image(table, base)
        flag = base + image.init_flag_offset
        if skip_label:
            self._lea_abs(Reg.R11, flag)
            self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
            # `test` is load-BEARING, not a tidiness instruction, and its
            # absence is the single worst bug this path has had. `mov` does not
            # set flags, so without this the `jne` below reads the ZERO flag
            # left by whatever the CALLER last compared — the prologue's
            # push/mov/sub do not touch it — and the initializer therefore ran
            # or was skipped according to arithmetic from an unrelated
            # function. Measured: address-valued globals kept their link-time
            # pointers and the first subscript died of SIGSEGV on x86-64, while
            # the same source was correct on arm64, where the equivalent CBNZ
            # tests a REGISTER and so never had the option of testing nothing.
            self.asm.emit(encode_test_r64_r64(Reg.R10, Reg.R10))
            # `jne rel32` carries no ModRM byte — the condition code is the low
            # byte of the opcode and there is no register operand; see
            # `encode_jne_rel32` for why that is easy to get wrong.
            self.asm.emit(encode_jne_rel32(0))
            self.asm.emit_label_rel32(skip_label, here_offset=-4)
        for at, target in image.fixups:
            self._lea_abs(Reg.R10, base + target)
            self._store_at_abs(base + at, Reg.R10)
        # A word holding a STRING, which is the same store with the other end
        # computed from a LABEL rather than from the data segment: the interned
        # literal is the one `char *` to these bytes on this path, so the word
        # has to be the address the rest of the program already uses for this
        # text. The LEA + `emit_label_rip` pair is the addressing a string
        # literal in an expression already uses here (see `_emit_comptime_val`),
        # and the equality of the two addresses is the whole point — see
        # `GlobalDataImage.string_cells`.
        for at, text in image.string_cells:
            self.asm.emit(encode_lea_r64_rip(Reg.R10, 0))
            self.asm.emit_label_rip(self._intern_string(text), here_offset=-4)
            self._store_at_abs(base + at, Reg.R10)
        if skip_label:
            # The flag goes LAST, after every store, so a slot is never observed
            # filled while another still holds its link-time address.
            self.asm.emit(encode_mov_r64_imm32(Reg.R10, 1))
            self._store_at_abs(flag, Reg.R10)
            # `label`, not `emit_label_rel32`: this DEFINES where the check
            # above branches to (see arm64's copy of this comment).
            self.asm.label(skip_label)

    def _global_slot_address(self, slot) -> None:
        """R11 = the address of a module-global's `__DATA` slot.

        A RIP-relative LEA, the x86-64 counterpart of arm64's ADRP/ADD pair for
        a string literal, computed from the instruction's own position for the
        same reason: a slot's address is a constant in another segment, not a
        label in the code, so the assembler's label table has nothing to resolve.

        The address is `globals_base() + 8 * slot.index` and all of it comes
        from shared functions — `formal.build.globals_base` for the container's
        mapping base and `model.GLOBAL_SLOT_BYTES` for the stride, the same
        pair the image builder used to LAY the bytes out. Two independent
        computations of an address would be two answers to one question."""
        addr = self._globals_base + M.GLOBAL_SLOT_BYTES * slot.index
        self._lea_abs(Reg.R11, addr)

    def _lea_abs(self, reg: Reg, addr: int) -> None:
        """LEA reg, [rip + disp32] for an absolute `addr`.

        `encode_lea_r64_rip` takes a displacement and the assembler's `rip`
        reloc back-patches it against a LABEL; a slot's address is a constant in
        another segment, so there is no label to resolve and the displacement is
        computed here — measured from the end of the instruction, which is where
        RIP-relative addressing counts from.

        RIP-relative, not `movabs` of the absolute value, and the loader is what
        settles it: the image is mapped with a slide (measured, 0x2105000) which
        dyld applies to EVERY segment including this fixed-address one, so a
        PC-relative reference tracks the segment and an absolute one does not.
        `encode_movabs_r64` is the form to reach for if that ever stops being
        true; measured the other way round, an absolute reference misses the
        segment and every program with a module global dies at launch."""
        pos = self.asm._org + len(self.asm.sections["text"])
        self.asm.emit(encode_lea_r64_rip(reg, addr - (pos + 7)))

    def _store_at_abs(self, addr: int, src: Reg) -> None:
        """[addr] = src, with `addr` absolute.

        A register-held address rather than a RIP-relative displacement, because
        this site's source register is also the register the RIP-relative store
        would have to keep live: R11 carries the address and R10 the value, so a
        store whose source is already R11 parks it in R10 first — the same
        scratch pair `_emit_global_store` uses."""
        if src == Reg.R11:
            self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
            src = Reg.R10
        self._lea_abs(Reg.R11, addr)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, src))

    def _emit_global_load(self, slot, dst: Reg) -> None:
        """dst = a module-global's value — one load from its `__DATA` slot."""
        self._global_slot_address(slot)
        self.asm.emit(encode_mov_r64_rm64(dst, Reg.R11, 0))

    def _emit_global_store(self, slot, src: Reg) -> None:
        """A module-global's value = src — one store to its `__DATA` slot.

        R11 holds the address, so a value already in R11 is parked in R10
        first — the same two-scratch dance `_emit_frame_store` does, and for the
        same reason: R10/R11 hold no local on this path."""
        if src == Reg.R11:
            self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
            src = Reg.R10
        self._global_slot_address(slot)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, src))

    def _module_global(self, name: str):
        """The `__DATA` slot that holds `name` in the function being EMITTED.

        The decision and the words are `model.module_slot_for`'s, shared with
        the arm64 emitter: two spellings of CPython's scoping rule in two
        backends is two places for one language implementation to disagree about
        where a word lives."""
        return M.module_slot_for(name, self._fn_local_names)


    def _lb_note_store(self, name: str) -> None:
        """The loop-bound flag of `name` goes 0 → 1 the moment `name` is
        STORED, and only from here, so that a read can never take its `JZ`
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
        the state at the NEXT read is what decides whether that read asks. A
        register home is one materializer in place; a spill home parks 1 in
        R11 and stores it, R11 being the address scratch this backend
        reserves for exactly such writes. `lb` is never a key of
        `_lb_flags`, so the recursive store does not re-enter the hook."""
        lb = self._lb_flags.get(name)
        if lb is None:
            return
        self._mub.discard(name)
        if lb in self._var_regs:
            self._emit_mov_imm(self._var_regs[lb], 1)
        else:
            self._emit_mov_imm(Reg.R11, 1)
            self._store_var(lb, Reg.R11)

    def _store_var(self, name: str, src: Reg) -> None:
        """local `name` = src. Register homes MOV; spill slots store to
        [RBP + off]. A frame slot is a store into the receiver's frame, and
        that store is the whole reason a method's effect reaches its caller:
        the caller's local holds the same address. A module global is a store
        into the image's `__DATA` — the name was kept out of this function's
        registers, so this is the only place the store can land."""
        slot = self._frame_slots.get(name)
        if slot is not None:
            if src == Reg.R11:
                # R11 is about to hold the address; park the value in the other
                # caller-saved scratch (R10/R11 hold no local — see x86_64.py).
                self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
                src = Reg.R10
            self._load_var(name.rsplit(".", 1)[0], Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * slot, src))
            return
        # A NESTED frame slot: the outer load gives the nested frame's base and
        # the store lands in its own slot.  The R11 parking is the same dance as
        # the one-load case above, for the same reason.
        nested = self._frame_nested_slots.get(name)
        if nested is not None:
            # The `_load_var` twin: the OUTER load is itself a lookup in the same
            # table, and the R11 parking is the same dance as the one-load case
            # above, for the same reason.
            if src == Reg.R11:
                self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
                src = Reg.R10
            self._load_var(name.rsplit(".", 1)[0], Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * nested, src))
            return
        gslot = M.module_slot_for(name, self._fn_local_names)
        if gslot is not None:
            self._emit_global_store(gslot, src)
            return
        if name in self._var_regs:
            r = self._var_regs[name]
            if src != r:
                self.asm.emit(encode_mov_r64_r64(r, src))
            self._lb_note_store(name)
            return
        if name in self._var_spills:
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, self._spill_off(name),
                                              src))
            self._lb_note_store(name)
            return
        raise CodegenError(self._no_home(name))

    def _emit_receiver_writeback(self) -> None:
        """`*cell = self` — the one-field mutator's whole caller-visible effect.

        The callee half of `model.receiver_writeback_name`, and it replaces the
        `return self` this file used to append to every exit: the receiver's new
        value went back in RAX, which is (a) why a mutator that also returned a
        value had nowhere to put one — `BinaryHeap.pop` — and (b) why the store
        only existed for a call in STATEMENT position, so `sink(c.bump(5))` and a
        call into another module both dropped it.

        RAX is untouched, so a `return <value>` has already put its answer there
        and this does not disturb it — which is the property that makes "mutate
        AND return" one lowering rather than two.  R10/R11 are the two
        caller-saved scratch registers this backend already reserves for exactly
        this (`x86_64.py` says so where it saves the callee-saved set).
        """
        self._load_var(self._recv_ref_receiver, Reg.R11)
        self._load_var(_RECV_CELL_LOCAL, Reg.R10)
        self.asm.emit(encode_mov_rm64_r64(Reg.R10, 0, Reg.R11))

    # ── statements ─────────────────────────────────────────────────

    def _emit_stmt(self, stmt) -> None:
        if isinstance(stmt, F.ReturnStmt):
            if stmt.value is None:
                if self._recv_ref_receiver is not None:
                    self._emit_receiver_writeback()
                self._emit_mov_imm(Reg.RAX, 0)
            else:
                callee = self._vkinds.no_value_callee_of(stmt.value)
                if callee is not None:
                    raise CodegenError(M.returnless_value_refusal(callee))
                # A double returned under an INTEGER annotation. Asked before
                # the value is emitted, because the answer is about the
                # FUNCTION's declaration rather than about the return
                # instruction — and `func_kind` reads that declaration first, so
                # a caller asking what this produces is right to believe it is
                # an integer and wrong about what it is holding.
                # `model.return_annotation_kind_refusal`, shared with arm64.
                self._refuse_return_annotation_kind_mismatch(stmt.value)
                if self._returns_frame is not None:
                    self._emit_frame_return(stmt.value)
                elif self._returns_heap:
                    # Heap-allocated container return: the value is already a pointer
                    # to a heap-allocated blob, so just emit the expression and
                    # return the pointer directly. No caller-side copy needed.
                    self._emit_expr(stmt.value)
                else:
                    self._emit_expr(stmt.value)
                if self._recv_ref_receiver is not None:
                    self._emit_receiver_writeback()
            if not self._flush_pending_finally():
                self._emit_epilogue()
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
            # `global NAME` is a binding declaration only. formal's locals are
            # callee-saved registers or stack slots; there is no separate
            # module-global storage to redirect subsequent stores into, so the
            # declaration is a no-op and the AssignStmt still targets the
            # local. Same reading as the arm64 backend.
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
            # link. Matches build.py's top-level filter — imports are accepted
            # and ignored; later uses of the bound names lower as ordinary
            # idents (uninitialized, or extern where a call names them).
            return

        if isinstance(stmt, F.StructDef):
            # Type-only; methods are lifted by build._flatten_closures. Nothing
            # to emit.
            return

        if isinstance(stmt, F.AssertStmt):
            self._emit_truthy_word(stmt.value)
            self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
            self._if_counter += 1
            aid = self._if_counter
            fail_label = f"{self.func_name}_assert{aid}_fail"
            ok_label = f"{self.func_name}_assert{aid}_ok"
            self._record_cond_branch()
            self._emit_jcc(COND_E, fail_label)
            self._emit_jmp(ok_label)
            self.asm.label(fail_label)
            msg = getattr(stmt, "msg", None)
            said = self._assert_line(msg)
            if isinstance(said, LW.Words):

                def leave():
                    self._emit_expr(msg)
                    self._emit_diverge()
                self._emit_leaving(said, leave)
                self.asm.label(ok_label)
                return
            if msg is not None:
                self._emit_expr(msg)
            if getattr(self, '_pending_try_handlers', None):
                kinds = M.exception_kinds()
                exc_kind = M.exception_kind_for("AssertionError", kinds)
                if exc_kind is None:
                    exc_kind = 1
                self._emit_mov_imm(Reg.RAX, exc_kind)
                try:
                    handler_info = self._pending_try_handlers[-1]
                    handlers = handler_info.get('handlers', [])
                    for handler in handlers:
                        exc_type = getattr(handler, 'exc_type', None)
                        handler_name = getattr(handler, 'name', None)
                        if handler_name:
                            continue
                        try:
                            if exc_type is None:
                                self._flush_pending_finally()
                                for hs in (getattr(handler, 'body', None) or []):
                                    self._emit_stmt(hs)
                                self.asm.label(ok_label)
                                return
                            if M.handler_arm_matches(exc_type if isinstance(exc_type, str) else (exc_type[0] if isinstance(exc_type, (list,tuple)) and exc_type else "AssertionError"), "AssertionError", kinds, self._structs):
                                self._flush_pending_finally()
                                for hs in (getattr(handler, 'body', None) or []):
                                    self._emit_stmt(hs)
                                self.asm.label(ok_label)
                                return
                            elif isinstance(exc_type, (list,tuple)):
                                for et in exc_type:
                                    if M.handler_arm_matches(et, "AssertionError", kinds, self._structs):
                                        self._flush_pending_finally()
                                        for hs in (getattr(handler, 'body', None) or []):
                                            self._emit_stmt(hs)
                                        self.asm.label(ok_label)
                                        return
                        except Exception:
                            continue
                except Exception:
                    pass
            self._flush_pending_finally()
            self._say(said)
            self._emit_call_exit(1)
            self.asm.label(ok_label)
            return

        if isinstance(stmt, F.RaiseStmt):
            # No EH runtime: run whatever the raised expression does for its
            # side effects, then leave. Handlers stay unreachable — there is
            # no unwinder to route to.
            self._emit_raise(stmt)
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
                f"reached the emitter unrewritten, which is a bug in "
                f"formal/build.py's `_rewrite_with_statements` and not a "
                f"construct in this file: every `with` is lowered to "
                f"`__enter__`/`__exit__` before codegen")

        if isinstance(stmt, F.IfStmt):
            self._emit_if(stmt)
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
            rargs = _range_args(stmt.iterable)
            if rargs is None:
                self._blob_loop_push(
                    self._blob_iter_trip_bound(stmt.iterable), stmt.body)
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
            self._emit_jmp(self._loops[-1]["break"])
            return

        if isinstance(stmt, F.ContinueStmt):
            if not self._loops:
                raise CodegenError("continue outside of a loop")
            self._flush_pending_finally(self._loops[-1]["fin_depth"])
            self._emit_jmp(self._loops[-1]["step"])
            return

        if isinstance(stmt, F.AugAssignStmt):
            if isinstance(stmt.target, F.IdentExpr):
                self._check_comptime_target(stmt.target.name,
                                            "augmented assignment")
            self._emit_aug_assign(stmt)
            return

        if isinstance(stmt, F.AssignStmt):
            if isinstance(stmt.target, F.SubscriptExpr):
                self._emit_subscript_store(stmt.target, stmt.value)
                return
            if isinstance(stmt.target, F.SliceExpr):
                self._emit_slice_store(stmt.target, stmt.value)
                return
            # A STORE through a pointer's pointee, `p.value() = v`, and the
            # plain-name branch below refuses a `CallExpr` target. The receiver
            # question is asked first for arm64's reason: a `.value()` whose
            # receiver this path knows to hold a string is not a pointer at all,
            # and storing through the text section is a SIGBUS rather than a
            # value.
            store_obj = M.pointer_store_receiver(stmt.target)
            if store_obj is not None:
                if M.string_operand_is_string(self._expr_str_kind(store_obj)):
                    raise CodegenError(M.read_only_text_store_refusal(
                        _dotted(stmt.target.func), store_obj))
                self._emit_pointer_store(stmt.target, stmt.value)
                return
            if isinstance(stmt.target, F.TupleExpr):
                self._emit_tuple_assign(stmt)
                return
            if not isinstance(stmt.target, F.IdentExpr):
                # A receiver FIELD of a by-reference struct is a real store
                # (`mov [holder + 8*slot], value`), and it is the whole reason
                # a method's effect is visible to its caller. Any other
                # MemberExpr target is a field of an object formal has no model
                # for, and it is refused rather than dropped — see
                # `_frame_member_slot` and `_refuse_member_target`, which is
                # where both halves of that are written down.
                if isinstance(stmt.target, F.MemberExpr):
                    key = self._frame_member_slot(stmt.target)
                    if key is not None:
                        self._emit_expr(stmt.value)
                        self._store_var(key, Reg.RAX)
                        # …and the slot's VALUE KIND has to be recorded, the
                        # same way a local's is. Without this a slot assigned a
                        # string literal is not known to hold a `char *`, so a
                        # later `self.name.startswith(p)` is refused here as
                        # "the source does not say what its receiver holds" —
                        # while arm64, which does record it, builds the same
                        # program and runs it. That is the two-backends
                        # disagreeing about one source file, which is the one
                        # thing this pair is not allowed to do.
                        self._note_binding(key, stmt.value)
                        return
                    # A store into a frame a POINTER names: the store half
                    # of the member-read arm's `p.value().field`, and refused a
                    # few lines below with a sentence about the BASE that the
                    # read arm makes false.
                    # `model.pointer_frame_expression` is the same decision the
                    # read made, so the two cannot disagree about what the base
                    # holds.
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
                    # REFUSED, not dropped, and the refusal is the shared one.
                    # This used to evaluate both sides and return, which was a
                    # SILENTLY DISCARDED STORE: the program built, ran, and the
                    # write was simply not there. arm64's `_store_var` had no
                    # slot either and fell through to `mov x19, src`, so the two
                    # architectures disagreed about the same source — one
                    # dropped it, one put it in a register the next function
                    # reads as its first parameter. Wave 5's rule exactly: on
                    # x86-64 a missing branch is a dropped store, not a wrong
                    # value.
                    self._refuse_member_target(stmt.target)
                raise CodegenError(
                    f"assignment to {type(stmt.target).__name__} is not "
                    f"lowered on the formal x86-64 path; only a plain name "
                    f"has a home")
            # type_ann is metadata, not a storage decision: types.
            # function_var_types already resolves ann-or-infer for the type
            # lattice, so a non-int annotation must not stop the VALUE from
            # lowering.
            self._check_comptime_target(stmt.target.name, "assignment")
            self._emit_expr(stmt.value)
            self._store_var(stmt.target.name, Reg.RAX)
            self._note_binding(stmt.target.name, stmt.value)
            return

        if isinstance(stmt, F.MultiAssignStmt):
            # Chained `a = b = expr`: evaluate the RHS once, then MOV it into
            # each target — a MOV does not clobber RAX.
            self._emit_expr(stmt.value)
            for t in stmt.targets:
                if not isinstance(t, F.IdentExpr):
                    raise CodegenError(
                        "chained assignment target must be a plain name "
                        f"(got {type(t).__name__})")
                self._store_var(t.name, Reg.RAX)
                self._note_binding(t.name, stmt.value)
            return

        if isinstance(stmt, F.VarDecl):
            # The home is allocated by _collect_var_names; only an
            # initializer emits anything. Zero-initialize when no explicit
            # initializer is given to avoid reading uninitialized memory.
            if stmt.value is not None:
                self._emit_expr(stmt.value)
                self._store_var(stmt.name, Reg.RAX)
                self._note_binding(stmt.name, stmt.value)
            else:
                # Zero-initialize: mov rax, 0; store_var
                self._emit_mov_imm(Reg.RAX, 0)
                self._store_var(stmt.name, Reg.RAX)
                self._note_binding(stmt.name, None)
            return

        if isinstance(stmt, F.FunctionDef):
            raise CodegenError("nested function definitions are not "
                               "supported on the formal x86-64 path")

        if isinstance(stmt, F.ComptimeVarStmt):
            # `comptime NAME = <const>`: fold and record, emit nothing. Same
            # rule as the gimple path's _gen_stmt_ComptimeVarStmt — a comptime
            # binding is compile-time state, so it produces no instructions and
            # no storage. The DECISION is shared (comptime_eval.resolve_var),
            # which is the whole point of that module living in mojo/middle/.
            self._bind_comptime(stmt)
            return

        if isinstance(stmt, F.ComptimeIfStmt):
            # Which branch is taken is a language decision, shared
            # (comptime_eval.resolve_if); 'runtime' here just means the
            # condition did not fold, and this backend then emits the ordinary
            # runtime branch — the same degradation the gimple path makes, so
            # all three agree on the observable behaviour.
            which = comptime_eval.resolve_if(
                stmt, self._comptime_vals, call_hook=self._comptime_hook)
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

        if isinstance(stmt, F.DelStmt):
            self._emit_del(stmt)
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
            _saved_vals = self._comptime_vals.get(stmt.target, None)
            _saved_lists = self._comptime_list_asts.get(stmt.target, None)
            _had_val = stmt.target in self._comptime_vals
            _had_list = stmt.target in self._comptime_list_asts
            try:
                for v in vals:
                    self._emit_comptime_target(stmt.target, v)
                    for s in stmt.body:
                        self._emit_stmt(s)
            finally:
                if _had_val:
                    self._comptime_vals[stmt.target] = _saved_vals
                else:
                    self._comptime_vals.pop(stmt.target, None)
                if _had_list:
                    self._comptime_list_asts[stmt.target] = _saved_lists
                else:
                    self._comptime_list_asts.pop(stmt.target, None)
            return

        raise CodegenError(
            f"unsupported statement {type(stmt).__name__} on the formal "
            f"x86-64 path")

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
        name is not assignable.

        Not optional to the comptime support above, and this is why: x86-64 used
        to refuse every `comptime` binding outright, so it could not reach the
        state this guards. Adding the bindings without this would have introduced
        a miscompile rather than removed one. arm64's copy of the rule is the
        same function for the same reason."""
        if name in self._comptime_vals or name in self._comptime_list_asts:
            raise CodegenError(
                f"{what} to comptime binding {name!r} (a `comptime` name is a "
                "compile-time constant and cannot be assigned)")

    def _bind_comptime(self, stmt) -> None:
        """Record a `comptime NAME = value` binding, or fail honestly.

        The decision itself is shared — `comptime_eval.resolve_var` — and is the
        same function the arm64 backend and the gimple path call, so all three
        agree on what a `comptime` binding means and on exactly which
        initializers do not fold. What is left to the backend is only the
        failure: a binding that does not fold to a constant is an ERROR here
        rather than a runtime local, because a runtime local would give the
        program different behaviour than the source declares.

        This is the refusal `bugs/FORMAL_known_limits.md` §3 records as ARCH
        DRIFT. x86-64 used to refuse every `comptime` binding one layer up, at
        the statement dispatch, with "unsupported statement ComptimeVarStmt" —
        a different limit for the same construct on the two architectures, and
        one that named a shape the author never wrote. Sharing the resolver
        removes the drift by construction rather than by keeping the two
        wordings in step by hand.

        **The `call_hook` is part of sharing it, and omitting it was the same
        drift one argument in.** arm64 passed `self._comptime_hook`; x86-64 did
        not, so `comptime var a = square(6)` folded on arm64 and was refused here
        — and the same omission was in `resolve_if` and `_comptime_iterable`.
        All three now pass it. `test_formal_x86_64_parity.py`'s
        `comptime_binding_initialized_by_a_call` is the row.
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
        """RAX = the value of the `comptime` binding `name`.

        A string binding is not a machine word here: this path has no interned
        comptime strings, so it materializes the interned literal for the text —
        which is what the value *is* everywhere else a string is on this
        backend (see the `StringLiteral` case in `_emit_expr`, a LEA of the
        same interned data).

        A FLOAT binding is the folded double's IEEE bit pattern, which is
        exactly what the `FloatLiteral` arm of `_emit_expr` materializes (and
        `_emit_mov_imm` picks the ten-byte `MOVABS` form a pattern with the high
        bit set needs).  It used to reach the `int(val)` word path below, so
        `comptime c = 1.5` read back the integer 1 — truncation toward zero,
        which is what a C cast does and what the folder's value is not.
        `isinstance(val, float)` is asked before the word path and not instead
        of it: an int or a bool (which is not a `float`) is still a word.
        """
        val = self._comptime_vals[name]
        if isinstance(val, str):
            self.asm.emit(encode_lea_r64_rip(Reg.RAX, 0))
            self.asm.emit_label_rip(self._intern_string(val), here_offset=-4)
            return
        if isinstance(val, float):
            self._emit_mov_imm(Reg.RAX, M.float_literal_bits(val))
            return
        self._emit_mov_imm(Reg.RAX, int(val))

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
        """Bind a `comptime for` target for one iteration, as an ordinary local
        assignment (the counter is a real runtime local — only the trip count
        was compile-time here), so a folded and an unfolded `comptime for`
        produce the same shape of code. The target ALSO enters the comptime
        tables for this iteration (step-22-c round 8, tile overload 3),
        mirroring arm64: the value is a compile-time-known literal, and a
        nested `comptime sec = sec_list[i]` folds only if the fold bindings
        carry it. The unroll loop saves and restores both tables."""
        self._comptime_vals.pop(target, None)
        self._comptime_list_asts.pop(target, None)
        self._emit_stmt(F.AssignStmt(target=F.IdentExpr(name=target),
                                     value=value, line=0, col=0))
        if isinstance(value, (F.ListExpr, F.TupleExpr)):
            self._comptime_list_asts[target] = value
            return
        _v = comptime_eval.eval_const(value, self._comptime_vals)
        if _v is not None and not isinstance(_v, (list, dict)):
            self._comptime_vals[target] = _v

    def _intern_string(self, s) -> str:
        """Return a stable data label for `s`, emitting the bytes on first use.

        The bytes live after all the code (see `compile`), so a string is
        read-only data in the image's text — the same place the arm64 backend
        puts them.

        `s` is a `StringLiteral` node or a plain string, and the reason is the
        same as on arm64: the node carries `is_raw`, which is what tells
        `r"a\\nb"` (four characters, a literal backslash and an `n`) from
        `"a\\nb"` (three, a newline) once `_strip_string_prefix_and_quotes` has
        stripped the prefix and the quotes. A plain string is already-decoded
        text and is taken at face value.

        THE decode point for a string literal on this backend, and it is here
        rather than at the call sites because every byte of every string on this
        path goes through this one function — and because this path is the one
        engine in the repository that does NOT hand the literal's text to a C
        compiler, which is where `fire_compiler.py` leaves escapes decoded-by-
        proxy. `fire_compiler.decoded_literal` is the tree's one reader of that
        question (the interpreter and the arm64 backend delegate to the same
        one); without it `len("a\\nb")` was 4 on a formal image and the printed
        bytes carried a literal backslash, on both architectures, while
        `fire.py run` and `fire.py build` both printed a real newline.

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
        self._strings.append((label, s.encode() + b"\0"))
        self._str_intern[s] = label
        return label

    def _flush_pending_finally(self, depth: int = 0) -> bool:
        if not self._emitting_finally:
            self._finished_finally = set()
        fins = [f for f in self._pending_finally[depth:]
                if id(f) not in self._emitting_finally
                and id(f) not in self._finished_finally]
        if not fins:
            return False
        run = []
        terminated = False
        for fin in reversed(fins):
            run.append(fin)
            if _always_returns(fin):
                terminated = True
                break
        saved = not terminated
        if saved:
            self._push_slot(Reg.RAX)
        for fin in run:
            self._emitting_finally.add(id(fin))
            exc_flight = getattr(self, '_exception_in_flight', False)
            suppressible_exit = False
            if exc_flight:
                for s in fin:
                    if getattr(s, '_with_exit_suppress', False):
                        suppressible_exit = True
                        break
                    v = getattr(s, 'value', None)
                    if v is not None and getattr(v, '_with_exit_suppress', False):
                        suppressible_exit = True
                        break
            try:
                if exc_flight and suppressible_exit and getattr(self, '_with_suppress_resume_labels', None):
                    for s in fin:
                        self._emit_stmt(s)
                    self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
                    skip = f"{self.func_name}_with_nosuppress_{id(fin)}"
                    self._emit_jcc(COND_E, skip)
                    self._exception_in_flight = False
                    if saved:
                        self._pop_slot(Reg.RAX)
                    resume = self._with_suppress_resume_labels[-1]
                    self._suppress_to_resume = True
                    self._emit_jmp(resume)
                    self.asm.label(skip)
                    break
                else:
                    for s in fin:
                        self._emit_stmt(s)
            finally:
                self._emitting_finally.discard(id(fin))
            if exc_flight:
                self._finished_finally.add(id(fin))
            if exc_flight and suppressible_exit and not getattr(self, '_exception_in_flight', True):
                break
        if saved:
            if getattr(self, '_exception_in_flight', False):
                self._pop_slot(Reg.RAX)
            else:
                self._pop_slot(Reg.RAX)
        return terminated

    def _emit_try(self, stmt: F.TryStmt) -> None:
        """try/except/else/finally with exception handling."""
        suppressible = getattr(stmt, '_with_suppressible', False) or getattr(stmt, '_suppressible', False)
        resume_label = None
        if suppressible:
            resume_label = f"{self.func_name}_with_suppress_resume_{id(stmt)}"
            if not hasattr(self, '_with_suppress_resume_labels'):
                self._with_suppress_resume_labels = []
            self._with_suppress_resume_labels.append(resume_label)
        fin = stmt.finally_body or []
        handlers = getattr(stmt, 'handlers', None) or []
        handlers = [h for h in handlers if not getattr(h, 'name', None)]
        if fin:
            self._pending_finally.append(fin)
        if handlers and not suppressible:
            if not hasattr(self, '_pending_try_handlers'):
                self._pending_try_handlers = []
            self._pending_try_handlers.append({'handlers': handlers})
        try:
            for s in stmt.body:
                self._emit_stmt(s)
            for s in (stmt.else_body or []):
                self._emit_stmt(s)
        finally:
            if fin and self._pending_finally \
                    and self._pending_finally[-1] is fin:
                self._pending_finally.pop()
            if handlers and not suppressible and hasattr(self, '_pending_try_handlers') and self._pending_try_handlers:
                top = self._pending_try_handlers[-1]
                if top.get('handlers') is handlers:
                    self._pending_try_handlers.pop()
        finished = getattr(self, '_finished_finally', None)
        if fin and finished and id(fin) in finished:
            pass
        else:
            for s in fin:
                self._emit_stmt(s)
        if suppressible and resume_label is not None:
            self.asm.label(resume_label)
            if hasattr(self, '_with_suppress_resume_labels') and self._with_suppress_resume_labels:
                self._with_suppress_resume_labels.pop()


    def _emit_extern_call(self, name: str) -> int:
        """Call an unbound symbol, in whichever of the two extern forms the
        target binary format uses (see __init__'s `extern_style`).

        Returns the call site's absolute address — the same word `compile()`
        publishes in `info["extern_calls"]`, so a caller that knows the call it
        just emitted is the compiler's own (the stack-floor trap) can record
        that address instead of leaving the proof generator to guess."""
        if self.extern_style == "got":
            self.asm.emit_extern_call_got(name)
        else:
            self.asm.emit_extern_call(name)
        return self.asm.extern_refs[-1][1]

    def _emit_elf_exit_tail(self) -> None:
        """End an ELF process with the entry function's result, in RAX.

        Reached only from the startup stub, immediately after the `pop rbp`
        that follows the call to the entry function, so RAX still holds
        that call's return value and RSP is back at its entry alignment
        (16-byte aligned, which is what the `call fflush` below needs).

        The sequence, and why each step is there:

        * `and rax, 0xff` — the exit status is a byte. This is the same
          mask `_emit_call_exit(computed=True)` applies before `mov rdi,
          rax`, for the same measured reason: `exit(3)` truncates, so a
          computed `-1` must leave 255 on either spelling.
        * `mov rbx, rax` — park the status in a callee-saved register
          across the flush. RBX is free here: the stub saved nothing of
          its own in it (the entry function's prologue pushes and pops
          its own callee-saved set), the process is about to end, and
          `fflush` preserves RBX by the ABI it is called under.
        * `fflush(NULL)` — a raw `exit_group` syscall does not touch
          stdio, and stdout is block-buffered whenever it is not a
          terminal, so without this a program that printed and returned
          would leave its output in the buffer. This is the arm64
          `_emit_exit` flush for the same reason, and the call is recorded
          in `_compiler_trap_addrs` exactly as the stack-floor trap's is,
          so the proof generator subtracts a call the program never made
          (the stub is below `func_offset` in any case, but the record is
          the same shape either way).
        * `mov rdi, rbx ; mov eax, LINUX_SYS_EXIT_GROUP ; syscall` — the
          Linux exit_group syscall, first integer argument RDI carrying
          the entry's byte-masked result. Nothing is emitted after the
          `syscall`: it does not return.
        """
        self.asm.emit(encode_and_r64_imm32(Reg.RAX, 0xFF))
        self.asm.emit(encode_mov_r64_r64(Reg.RBX, Reg.RAX))
        self._emit_mov_imm(Reg.RDI, 0)
        self._emit_mov_imm(Reg.RAX, 0)   # AL = 0 vector registers (varargs)
        self._compiler_trap_addrs.append(self._emit_extern_call("fflush"))
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RBX))
        self._emit_mov_imm(Reg.RAX, LINUX_SYS_EXIT_GROUP)
        self.asm.emit(encode_syscall())

    def _emit_call_exit(self, status: int, computed: bool = False) -> int:
        """Call the C library's `exit(status)`.

        The extern path (a stub the loader binds) rather than a raw syscall,
        because the syscall number for exit differs between Darwin and Linux
        and the formal x86-64 path emits the same code for both — the binary
        format, not the instruction stream, is what differs per platform.

        Returns the call site address; see `_emit_extern_call`.  Every caller
        must decide for ITSELF whether that call is reachable — the difference
        is the whole of `info["compiler_traps"]`, and `_emit_diverge` (a
        `raise`, which the program really does reach) must never claim one.

        **`computed` says the status is ALREADY in RAX** rather than being an
        immediate, and it is a flag on this method rather than a second exit so
        that the `mov rax, 0` this needs for the varargs convention cannot drift
        away from the `mov rdi` beside it. No stack is needed here, which is why this
        backend's half of the computed-`SystemExit` fix is shorter than arm64's:
        the only thing between the value and the argument
        register is the mask, and SysV's first integer argument is written LAST
        — so `raise SystemExit(code())` is `mov rax, <code()>`; `and rax, 0xff`;
        `mov rdi, rax`; `mov rax, 0`; `call exit`.

        The mask is HERE for the reason it is on arm64's `_emit_exit`: a
        computed value does not exist until the point of delivery, and
        `exit(3)` truncates to a byte, so a `code()` returning -1 must leave 255
        and not 2^64-1. Measured both ways on this backend; the row is
        `systemexit_with_a_computed_status` in `test_formal_exceptions.py`.
        """
        if computed:
            self.asm.emit(encode_and_r64_imm32(Reg.RAX, 0xFF))
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        else:
            self._emit_mov_imm(Reg.RDI, status)
        self._emit_mov_imm(Reg.RAX, 0)   # AL = 0 vector registers (varargs)
        return self._emit_extern_call("exit")

    def _emit_diverge(self, status: int | None = 1) -> None:
        """Leave the machine: run every enclosing finally, then exit or dispatch."""
        prev = getattr(self, '_exception_in_flight', False)
        self._exception_in_flight = True
        try:
            self._flush_pending_finally()
            if getattr(self, '_exception_in_flight', False):
                self._exception_in_flight = False
                self._say_leaving()
                self._emit_call_exit(status)
                return
            else:
                self._exception_in_flight = False
                return
        finally:
            self._exception_in_flight = prev

    def _emit_diverge_computed(self, value) -> None:
        """`raise SystemExit(<computed>)`: evaluate it, then leave with it.

        The status is `M.raise_exit_status`'s `None`, and this is the only place
        that answer reaches code. The argument is evaluated into RAX — this
        backend's value register, the one `_flush_pending_finally` itself names
        as "the return value being built" — PUSHED before the remaining
        arguments and the finally flush can overwrite it, and popped by
        `_emit_call_exit` straight into RDI. CPython evaluates the arguments
        left to right, so the arguments after the status run after it — and
        `raise SystemExit(a, b())` is a `TypeError` at run time rather than
        something this path reproduces, so `b()` is evaluated for its effects and
        its word discarded.
        """
        args = M.raise_arg_exprs(value)
        if not args:
            self._emit_diverge(0)
            return
        self._emit_expr(args[0])
        self._push_slot(Reg.RAX)
        for arg in args[1:]:
            self._emit_expr(arg)
        self._emit_diverge(None)

    def _emit_raise_as_it_is(self, stmt: F.RaiseStmt) -> None:
        """`raise <expr>` — run the expression's effects, then leave the process.

        The mirror of `formal/arm64_codegen.py`'s method of the same name, and
        the reason the CLASSIFICATION lives in `formal/model.py` rather than
        here: the two spellings that used to be refused (`raise ValueError("x")`
        reaching the link audit as an unbound `BL ValueError`, and a bare
        `raise ValueError` refused as "'ValueError' has no home") are two
        copies of the same missing piece, and two copies are how two
        architectures come to disagree about it.

        What CPython's contract is for an uncaught exception is short enough to
        state exactly: the ARGUMENT EXPRESSIONS run for their side effects, the
        enclosing `finally` clauses run, and the process leaves with status 1
        and everything it printed already flushed. No instance is needed for
        any of that, because there is no handler in the image to bind one to.

        `SystemExit` is the one class whose status is not 1, and
        `model.raise_exit_status` decides it — `raise SystemExit(3)` is how a
        program says "exit 3" and CPython honours it.
        """
        value = getattr(stmt, "value", None)
        exc_name = M.raise_class_name(value, self._structs)
        if exc_name is None:
            declared = M.raise_declared_class_name(value, self._structs)
            prev = getattr(self, '_exception_in_flight', False)
            self._exception_in_flight = True
            if declared is not None:
                self._emit_expr(M.raise_zero_arg_construction(
                    declared, getattr(stmt, "line", 0) or 0))
                if getattr(self, '_pending_try_handlers', None):
                    kinds = M.exception_kinds()
                    exc_kind = M.exception_kind_for(declared, kinds)
                    if exc_kind is None:
                        exc_kind = 1
                    self._emit_mov_imm(Reg.RAX, exc_kind)
                    try:
                        handler_info = self._pending_try_handlers[-1]
                        handlers = handler_info.get('handlers', [])
                        for handler in handlers:
                            exc_type = getattr(handler, 'exc_type', None)
                            handler_name = getattr(handler, 'name', None)
                            if handler_name:
                                continue
                            try:
                                if exc_type is None:
                                    try:
                                        self._flush_pending_finally()
                                    except Exception:
                                        pass
                                    for hs in (getattr(handler, 'body', None) or []):
                                        self._emit_stmt(hs)
                                    self._exception_in_flight = prev
                                    return
                                if M.handler_arm_matches(exc_type if isinstance(exc_type, str) else (exc_type[0] if isinstance(exc_type, (list,tuple)) and exc_type else declared), declared, kinds, self._structs):
                                    try:
                                        self._flush_pending_finally()
                                    except Exception:
                                        pass
                                    for hs in (getattr(handler, 'body', None) or []):
                                        self._emit_stmt(hs)
                                    self._exception_in_flight = prev
                                    return
                                elif isinstance(exc_type, (list,tuple)):
                                    for et in exc_type:
                                        if M.handler_arm_matches(et, declared, kinds, self._structs):
                                            try:
                                                self._flush_pending_finally()
                                            except Exception:
                                                pass
                                            for hs in (getattr(handler, 'body', None) or []):
                                                self._emit_stmt(hs)
                                            self._exception_in_flight = prev
                                            return
                            except Exception:
                                continue
                    except Exception:
                        pass
                    try:
                        self._flush_pending_finally()
                    except Exception:
                        self._exception_in_flight = prev
                        raise
                    if getattr(self, '_suppress_to_resume', False):
                        self._suppress_to_resume = False
                        self._exception_in_flight = prev
                        return
                    if getattr(self, '_exception_in_flight', False):
                        self._exception_in_flight = prev
                        self._say_leaving()
                        self._emit_call_exit(1)
                        return
                    self._exception_in_flight = prev
                    return
                try:
                    self._flush_pending_finally()
                except Exception:
                    self._exception_in_flight = prev
                    raise
                if getattr(self, '_suppress_to_resume', False):
                    self._suppress_to_resume = False
                    self._exception_in_flight = prev
                    return
                if getattr(self, '_exception_in_flight', False):
                    self._exception_in_flight = prev
                    self._say_leaving()
                    self._emit_call_exit(1)
                    return
                self._exception_in_flight = prev
                return
            if value is not None:
                self._emit_expr(value)
            if getattr(self, '_pending_try_handlers', None):
                self._emit_mov_imm(Reg.RAX, 1)
                try:
                    handler_info = self._pending_try_handlers[-1]
                    handlers = handler_info.get('handlers', [])
                    for handler in handlers:
                        exc_type = getattr(handler, 'exc_type', None)
                        handler_name = getattr(handler, 'name', None)
                        if handler_name:
                            continue
                        try:
                            if exc_type is None:
                                try:
                                    self._flush_pending_finally()
                                except Exception:
                                    pass
                                for hs in (getattr(handler, 'body', None) or []):
                                    self._emit_stmt(hs)
                                self._exception_in_flight = prev
                                return
                        except Exception:
                            continue
                except Exception:
                    pass
                try:
                    self._flush_pending_finally()
                except Exception:
                    self._exception_in_flight = prev
                    raise
                if getattr(self, '_suppress_to_resume', False):
                    self._suppress_to_resume = False
                    self._exception_in_flight = prev
                    return
                if getattr(self, '_exception_in_flight', False):
                    self._exception_in_flight = prev
                    self._say_leaving()
                    self._emit_call_exit(1)
                    return
                self._exception_in_flight = prev
                return
            try:
                self._flush_pending_finally()
            except Exception:
                self._exception_in_flight = prev
                raise
            if getattr(self, '_suppress_to_resume', False):
                self._suppress_to_resume = False
                self._exception_in_flight = prev
                return
            if getattr(self, '_exception_in_flight', False):
                self._exception_in_flight = prev
                self._say_leaving()
                self._emit_call_exit(1)
                return
            self._exception_in_flight = prev
            return
        prev = getattr(self, '_exception_in_flight', False)
        self._exception_in_flight = True
        try:
            status = M.raise_exit_status(exc_name, value,
                                         argument_is_int=self._sys_exit_status_is_int(
                                             value))
            if status is None:
                if getattr(self, '_pending_try_handlers', None) and exc_name not in ("SystemExit",):
                    kinds = M.exception_kinds()
                    exc_kind = M.exception_kind_for(exc_name, kinds)
                    if exc_kind is None:
                        exc_kind = 1
                    self._emit_mov_imm(Reg.RAX, exc_kind)
                args = M.raise_arg_exprs(value)
                if status is None and not (getattr(self, '_pending_try_handlers', None) and exc_name not in ("SystemExit",)):
                    self._emit_expr(args[0])
                    for arg in args[1:]:
                        self._emit_expr(arg)
                    try:
                        self._flush_pending_finally()
                    except Exception:
                        self._exception_in_flight = prev
                        raise
                    if getattr(self, '_suppress_to_resume', False):
                        self._suppress_to_resume = False
                        self._exception_in_flight = prev
                        return
                    if getattr(self, '_exception_in_flight', False):
                        self._exception_in_flight = prev
                        self._say_leaving()
                        self._emit_call_exit(None, computed=True)
                        return
                    self._exception_in_flight = prev
                    return
                else:
                    # For exceptions in try blocks
                    if getattr(self, '_pending_try_handlers', None) and exc_name not in ("SystemExit",):
                        self._emit_expr(args[0]) if args else None
                        for arg in args[1:]:
                            self._emit_expr(arg)
                    try:
                        self._flush_pending_finally()
                    except Exception:
                        self._exception_in_flight = prev
                        raise
                    if getattr(self, '_suppress_to_resume', False):
                        self._suppress_to_resume = False
                        self._exception_in_flight = prev
                        return
                    if getattr(self, '_exception_in_flight', False):
                        self._exception_in_flight = prev
                        if getattr(self, '_pending_try_handlers', None) and exc_name not in ("SystemExit",):
                            self._say_leaving()
                            self._emit_call_exit(1)
                            return
                        self._say_leaving()
                        self._emit_call_exit(None, computed=True)
                        return
                    self._exception_in_flight = prev
                    return
            if getattr(self, '_pending_try_handlers', None) and exc_name not in ("SystemExit",):
                kinds = M.exception_kinds()
                exc_kind = M.exception_kind_for(exc_name, kinds)
                if exc_kind is None:
                    exc_kind = 1
                self._emit_mov_imm(Reg.RAX, exc_kind)
                for arg in M.raise_arg_exprs(value):
                    self._emit_expr(arg)
                try:
                    handler_info = self._pending_try_handlers[-1]
                    handlers = handler_info.get('handlers', [])
                    for handler in handlers:
                        exc_type = getattr(handler, 'exc_type', None)
                        handler_name = getattr(handler, 'name', None)
                        if handler_name:
                            continue
                        try:
                            if exc_type is None:
                                try:
                                    self._flush_pending_finally()
                                except Exception:
                                    pass
                                for hs in (getattr(handler, 'body', None) or []):
                                    self._emit_stmt(hs)
                                self._exception_in_flight = prev
                                return
                            if M.handler_arm_matches(exc_type if isinstance(exc_type, str) else (exc_type[0] if isinstance(exc_type, (list,tuple)) and exc_type else exc_name), exc_name, kinds, self._structs):
                                try:
                                    self._flush_pending_finally()
                                except Exception:
                                    pass
                                for hs in (getattr(handler, 'body', None) or []):
                                    self._emit_stmt(hs)
                                self._exception_in_flight = prev
                                return
                            elif isinstance(exc_type, (list,tuple)):
                                for et in exc_type:
                                    if M.handler_arm_matches(et, exc_name, kinds, self._structs):
                                        try:
                                            self._flush_pending_finally()
                                        except Exception:
                                            pass
                                        for hs in (getattr(handler, 'body', None) or []):
                                            self._emit_stmt(hs)
                                        self._exception_in_flight = prev
                                        return
                        except Exception:
                            continue
                except Exception:
                    pass
                try:
                    self._flush_pending_finally()
                except Exception:
                    self._exception_in_flight = prev
                    raise
                if getattr(self, '_suppress_to_resume', False):
                    self._suppress_to_resume = False
                    self._exception_in_flight = prev
                    return
                if getattr(self, '_exception_in_flight', False):
                    self._exception_in_flight = prev
                    self._say_leaving()
                    self._emit_call_exit(1)
                    return
                self._exception_in_flight = prev
                return
            for arg in M.raise_arg_exprs(value):
                self._emit_expr(arg)
            try:
                self._flush_pending_finally()
            except Exception:
                self._exception_in_flight = prev
                raise
            if getattr(self, '_suppress_to_resume', False):
                self._suppress_to_resume = False
                self._exception_in_flight = prev
                return
            if getattr(self, '_exception_in_flight', False):
                self._exception_in_flight = prev
                self._say_leaving()
                self._emit_call_exit(status)
                return
            self._exception_in_flight = prev
            return
        finally:
            pass

    def _sys_exit_status_is_int(self, value) -> bool:
        """Is `raise SystemExit(value)`'s argument an INTEGER this build can
        compute — `model.raise_exit_status`'s gate, asked with this function in
        hand.

        The one reader of it in this backend, and the mirror of
        `formal/arm64_codegen.py`'s method of the same name: it needs
        `self._vkinds` because a callee's result kind is this backend's
        question, and the RULE is `model.py`'s — two copies of a gate is a gate
        that can disagree about what it means.
        """
        args = M.raise_arg_exprs(value) if value is not None else []
        if not args:
            return False
        return bool(M.raise_status_argument_is_an_integer(
            args[0], getattr(self, "_vkinds", None)))

    def _frame_member_slot(self, node):
        """The frame slot `node` names, or None having refused the access.

        THE question this backend asks about a member TARGET, asked in one
        place, because three sites ask it — the store side of an assignment,
        the read-modify-write of an augmented assignment, and a tuple
        assignment's target — and the third site used to ask it differently and
        say something false.

        A member target has exactly two answers here. It is a field of a frame
        this function holds — a by-reference struct's slot, at depth one in
        `_frame_slots` or deeper in `_frame_nested_slots` — and then the load
        and the store are a memory access on the slot's name. Or it is a field
        of something this path has no model for, and that is the shared model's
        `member_access_refusal`: the refusal names the BASE and says the path
        cannot say what the base holds, which is the real premise.

        The depth arm is not optional: a nested key is not in `_frame_slots`, so
        without it `o.inner.a = 1` fell into the second answer and the store was
        DROPPED — the program built, ran, and returned a number the source never
        wrote. That was this backend; arm64 routes every name through
        `_store_var` and would have stored it, so it was also a divergence.

        Returning None rather than refusing here is what lets the store sites
        keep their own control flow (the assignment site emits the value
        first), and it is `_refuse_member_target` below that raises — with the
        base emitted first, which is what a base that is ITSELF unanswerable
        needs so it says so rather than being reported as an unclassifiable
        field.
        """
        key = _member_slot_key(node)
        if key is not None and (key in self._frame_slots
                                or key in self._frame_nested_slots):
            return key
        return None

    def _refuse_member_target(self, node) -> None:
        """The ONE refusal for a member target this function cannot store to.

        The words are the shared model's, so both architectures print the same
        line — and both spell the BASE (`a[0]`, not `…`), because the base is
        what the sentence is about.
        """
        # The base is EMITTED first, which is what a base that is itself
        # unanswerable needs to say so rather than being reported as an
        # unclassifiable field.
        self._emit_expr(M.member_base_node(node))
        raise CodegenError(M.member_access_refusal(
            node, self.func_name, self._frame_holders))

    def _emit_aug_assign(self, stmt) -> None:
        op = stmt.op[:-1] if stmt.op.endswith("=") and stmt.op != "==" \
            else stmt.op
        # A SUBSCRIPT target is a read-modify-write through a computed address,
        # and it needs the address computed ONCE: the index expression can
        # contain calls, so evaluating it for the read and again for the write
        # would read and write two different elements of a list that a call in
        # between grew. That is the whole of the shape, and arm64 has had it
        # (`_emit_subscript_aug`) while this backend refused it — a two-backend
        # disagreement about whether `q[0] += 5` is a program
        # (FORMAL_x86_64_augmented_assignment_through_a_subscript_is_refused).
        # It delegates rather than growing a second copy of the operator table:
        # `_emit_subscript_aug` reuses this backend's own `_ALU_RR` and
        # `_emit_shift_reg`, so which operators a read-modify-write supports is
        # decided in one place per architecture, exactly as `_emit_binop`
        # decides it for the binary form.
        if isinstance(stmt.target, F.SubscriptExpr):
            self._emit_subscript_aug(stmt, op)
            return
        if isinstance(stmt.target, F.IdentExpr):
            name = stmt.target.name
        elif isinstance(stmt.target, F.MemberExpr):
            # `self.count += 1` on a by-reference receiver, and it is the SAME
            # question the assignment site asks — `_frame_member_slot`, the one
            # place this backend decides it — so there is no second answer to
            # keep in step. No new code below: the load and the store go through
            # `_load_var`/`_store_var`, which already turn a frame slot into a
            # memory access, so the whole accumulator dance is unchanged.
            #
            # This site used to have its own narrower test (`key in
            # _frame_slots or key in _frame_nested_slots`, the same pair) and a
            # node-type refusal for everything else, so the two architectures
            # disagreed about one source file for a reason that was about the
            # SPELLING rather than the program. Measured, with
            # `gen.temp_counter += 1` — which is what
            # `mojo/backend_gimple/emit_infra.py:2983` writes:
            #
            #   arm64   'gen.temp_counter' is a field access through 'gen', and
            #           this path has no way to say what 'gen' holds. …
            #   x86_64  augmented assignment target must be a plain name on the
            #           formal x86-64 path (got MemberExpr)
            #
            # The second sentence is FALSE about the file — a MemberExpr target
            # is lowered here, when the member is a frame slot, and the real
            # premise is the BINDING OF THE BASE — and the same program written
            # `gen.temp_counter = 1` or `gen.temp_counter, x = 1, 2` already
            # produced arm64's sentence on BOTH machines. Filed as
            # `bugs/FORMAL_the_two_backends_refuse_different_constructs_in_the_
            # same_function.md`.
            key = self._frame_member_slot(stmt.target)
            if key is None:
                if self._try_member_frame_aug(stmt, op):
                    return
                self._refuse_member_target(stmt.target)
            name = key
        else:
            raise CodegenError(M.aug_assign_target_refusal(
                type(stmt.target).__name__))
        # The same refusal `_emit_binop` makes, asked HERE because an augmented
        # assignment is a separate emitter that never went through it. That is
        # not a hypothetical: `s += t` built, ran, and printed `[]` on arm64
        # and segfaulted on x86-64 — the same non-answer as `s = s + t`, which
        # BOTH backends refused, from the same line of source. `stmt.op` is
        # the spelling to quote, so the diagnostic names the `+=` the reader
        # is looking at rather than the `+` the table is keyed on.
        #
        # A SET ALGEBRA on a SET target (`s &= t`) is a blob-on-either-side
        # shape, so it is handled by the delegation below rather than here:
        # `_emit_binop` reaches this backend's `_emit_set_op` for the two-set
        # case (arm64's emitter is reached the same way), and the shared gate's
        # `set_algebra_refusal` names a not-two-sets pair.  Growing a second
        # copy at this site would let the two spellings of one operator drift.
        reason = M.string_binary_refusal(
            op, self._expr_str_kind(stmt.target),
            self._expr_str_kind(stmt.value), spelled_op=stmt.op,
            left_is_set=self._expr_is_set_like(stmt.target),
            right_is_set=self._expr_is_set_like(stmt.value))
        if reason is not None:
            raise CodegenError(reason)
        # `/` `//` `%` and `**` are neither an ALU table entry nor a shift:
        # the divide is a ONE-operand instruction whose zero arm is a trap, and
        # `**` is an unroller or a loop. Both are already lowered by THIS
        # backend for the binary form — `_emit_binop` routes them to
        # `_emit_div_mod` and `_emit_pow` — so the augmented form DELEGATES
        # rather than growing a second copy of either. Delegating is also what
        # makes `c //= 2` and `c = c // 2` answer the same: the two spellings
        # were one construct on arm64 (`formal/arm64_codegen.py`'s
        # `_emit_aug_assign` routes them to `_emit_div_shift_pow` the same way)
        # and here they were two, so `x /= 2`, `x //= 2`, `x %= 2` and `x **= 2`
        # were refused by name on this backend and built on that one — a
        # two-architecture disagreement about ordinary Python, invisible to
        # every case in the suite that runs one architecture.
        if op in M.AUG_DIV_OPS or op == "**":
            node = F.BinaryOp(op=op, left=F.IdentExpr(name=name),
                              right=stmt.value)
            if op == "**":
                self._emit_pow(node)
            else:
                self._emit_div_mod(node, op)
            # Both lowerings truncate to the promoted type themselves, so this
            # is the store and nothing else — the two steps `_emit_binop` leaves
            # to its caller.
            self._store_var(name, Reg.RAX)
            return
        ttype = self._ttype(stmt.target)
        # `a += [3]` IS `a = a + [3]`, and the binary form is already lowered on
        # this backend, so this desugars onto it rather than growing a second
        # copy of the concat.  Asked after the divide-ops delegation above has
        # returned, so what reaches it is the pure-ALU set, and the operators
        # with no container lowering have already been refused by the shared
        # gate.  `model.aug_assign_operands_are_blobs` is the one question and
        # both backends ask it; the measurements that make it necessary — `a +=
        # [3]` was 0 on arm64 and a SIGSEGV here, `a *= 3` a SIGSEGV on both —
        # are in that function's docstring.
        if op == "+" and self._expr_str_kind(stmt.target) == M.TEMPLATE_KIND \
                and self._expr_str_kind(stmt.value) == M.TEMPLATE_KIND:
            self._emit_binop(F.BinaryOp(op=op, left=stmt.target,
                                        right=stmt.value))
            self._store_var(name, Reg.RAX)
            return
        if M.aug_assign_operands_are_blobs(
                self._expr_str_kind(stmt.target),
                self._expr_str_kind(stmt.value)):
            self._emit_binop(F.BinaryOp(op=op, left=stmt.target,
                                        right=stmt.value))
            self._store_var(name, Reg.RAX)
            return
        # The accumulator is R11, not RAX: for `-` and `>>` the variable's
        # OLD value is the left operand and the assigned expression the right
        # one, and RAX is holding the right one. R11 is written as the left
        # operand so the operation reads in source order.
        self._load_var(name, Reg.RAX)
        self._push_slot(Reg.RAX)
        self._emit_expr(stmt.value)
        self._pop_slot(Reg.R11)
        if op in _ALU_RR:
            self.asm.emit(_ALU_RR[op](Reg.R11, Reg.RAX))   # R11 = old op rhs
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
        elif op in ("<<", ">>"):
            # The count has to be in CL and the value in RAX, which is what
            # `_emit_shift_reg` takes. The signedness is the NAME's own, not
            # the promotion's — `model.shift_signedness`, the same rule
            # `_emit_shift` uses for the binary form, so `y >>= n` and
            # `y = y >> n` cannot disagree about whether the result is
            # signed.
            self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
            self._emit_shift_reg(op, cmp_signed(
                M.shift_signedness(self._ttype(F.IdentExpr(name)))))
        else:
            # The one spelling left is `@=` (matmul), which has no lowering
            # here or on arm64. The list is `model.AUG_OPS` rather than a
            # literal so this message and arm64's cannot drift from the table
            # the two dispatch on — it is the same shared constant arm64 names.
            raise CodegenError(
                f"unsupported augmented operator {stmt.op!r} on the formal "
                f"x86-64 path (supports {' '.join(M.AUG_OPS)})")
        self._emit_trunc(common_type(ttype, self._ttype(stmt.value)))
        self._store_var(name, Reg.RAX)


    # ── control flow ─────────────────────────────────────────────────

    def _emit_jcc_bool(self, reg: Reg, cc: int, label: str) -> None:
        """Branch on a 0/1 boolean already sitting in `reg`.

        SETcc does NOT set flags, so a Jcc placed straight after it reads the
        flags left by whatever CMP produced the boolean — i.e. it tests the
        original comparison a second time instead of the result. That is not
        a subtle difference: for `i >= count` the CMP's ZF is only set when
        i EQUALS count, so a bare `jne` after the SETcc leaves the loop on
        the first iteration. The TEST re-establishes flags from the value.
        """
        self.asm.emit(encode_test_r64_r64(reg, reg))
        self._emit_jcc(cc, label)

    def _emit_jcc(self, cc: int, label: str) -> None:
        """Branch to `label` when condition `cc` holds.

        ALWAYS the 6-byte rel32 form, never the 2-byte rel8 one. A rel8
        branch reaches 127 bytes and a real function body runs to thousands,
        so a short branch is not merely slower — it is a build failure
        ("j8 offset out of range") for any function with a loop or a
        comprehension in it, and picking the width per branch would mean the
        width could not be known until every label is placed. The arm64
        backend does not have to think about this: its branches are ±128 MiB.
        """
        self.asm.emit(encode_jcc_rel32(cc, 0))
        self.asm.emit_label_rel32(label, here_offset=-4)

    def _emit_jmp(self, label: str) -> None:
        """Unconditional jump. Always the 5-byte rel32 form: x86-64 has no
        short jmp the assembler will pick, and a fixed-width form means the
        emitted size never depends on how far the target turns out to be."""
        self.asm.emit(encode_jmp_rel32(0))
        self.asm.emit_label_rel32(label, here_offset=-4)

    def _record_cond_branch(self) -> None:
        """Note that the next emitted instruction is an `if`'s own branch.

        Call immediately before the Jcc. The cursor is the address the branch
        itself will land at, which is what a later proof generator's pc → word
        map is keyed on. A short-circuit `and`/`or` in a condition emits a
        Jcc of its own that closes a block identically, so the consumer cannot
        tell them apart without this list."""
        self._cond_branch_pcs.append(
            self.asm._org + len(self.asm.sections["text"]))

    def _emit_truthy_word(self, expr, reg: Reg = Reg.RAX) -> None:
        """Evaluate `expr` into `reg` so that its ZERONESS is its truthiness.

        THE truthiness conversion, and every site that tests a condition for
        truth rather than for equality goes through it. What it produces is a
        WORD whose zero/nonzero is the answer — not a 0/1 — so a branch site
        can keep the `test reg,reg` / `jcc` pair it already had and a value
        site (`s and k`) can use the word directly, which is what Python's
        `and`/`or` want anyway (they return an operand, not a bool).

        Three lowerings, chosen by `model.truthy_lowering` on the operand's
        kind, and the ZERONESS is the same for all of them:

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
                                its count.

        The row names are arm64's, x86-64's and the model's at once because
        they are the MODEL's — `model.truthy_lowering` returns one of the two
        `len_operand_lowering` rows or `nonzero` — and a second private copy of
        this decision per backend is how `~s` came to mean `s` on one
        architecture and be refused on the other. The empty string is the case
        that separates a correct lowering from a null test, so it is the case
        to check any change here against.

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
            self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
            # or: nonzero → the left's word is already the answer; and: zero →
            # the left's word is already the answer. Only the right operand is
            # ever evaluated, which is the whole of short-circuiting.
            self._emit_jcc(COND_NE if expr.op == "or" else COND_E, join)
            self._emit_truthy_word(expr.right)
            self.asm.label(join)
            return
        self._refuse_untestable(expr)
        self._emit_expr(expr)
        self._emit_truthiness_of_value(expr, reg)

    def _refuse_untestable(self, expr) -> None:
        """Refuse a value whose truth its word does not hold."""
        # A Template `.conversion`'s TEXT has no truthiness to test: the
        # no-conversion case is falsy in CPython (`None`) and its spelling
        # `"None"` is a four-character string, so the strlen lowering below
        # would call it truthy. Asked here, where every condition — `if`,
        # `while`, a ternary, `not`, an `and`/`or` operand — arrives, and
        # refused by name (`template_conversion_refusal`) rather than
        # answered from the spelling. The `and`/`or` recursion above asks
        # this per operand, so a chain holding a conversion refuses there.
        # arm64's twin carries the same guard.
        if self._is_template_conversion_value(expr):
            raise CodegenError(M.template_conversion_refusal(
                expr, "tested for truthiness"))

    def _emit_truthiness_of_value(self, expr, reg: Reg = Reg.RAX) -> None:
        """Turn `expr`'s value, in RAX, into the word `_emit_truthy_word` wants."""
        # An `Optional` is the FOURTH lowering, asked before the kind table
        # because the kind cannot carry it: an `Optional[Bool]` is INT_KIND and
        # `TRUTHY_NONZERO` would call `Some(False)` falsy and a `None` whose
        # niche is not 0 truthy. Mojo's own `Optional.__bool__` is "does this
        # Optional HAVE a value" (`std/collections/optional.mojo:449`), so the
        # test is `word != niche` — a 0/1, not a word, because the payload
        # cannot be left in place. arm64's `_emit_truthy_word` carries the same
        # note and must keep the same answer.
        ann = self._optional_receiver_annotation(expr)
        payload = M.optional_payload_annotation(ann)
        if payload is not None:
            niche, why = M.optional_empty_word(payload, self._structs)
            if niche is None:
                raise CodegenError(why)
            self._emit_mov_imm(Reg.R11, niche)
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
            self._emit_setcc_bool(reg, "setne")
            return
        how = M.truthy_lowering(self._expr_str_kind(expr), expr)
        if how == M.TRUTHY_FLOAT:
            # `if x:` on a double is `x != +0.0`, asked of the FP unit rather
            # than tested as a word, and the one input the two disagree on is
            # `-0.0`: its bit pattern is 0x8000000000000000, which a
            # `test reg,reg` calls non-zero, and CPython calls `-0.0` false.
            # Every other double — nonzero finite, both infinities, every NaN —
            # has nonzero bits AND is truthy, so only a negation can see the
            # difference.  The zero is `XORPD %xmm0, %xmm0`, which is zero for
            # EVERY incoming pattern rather than a load.
            self.asm.emit(encode_movq_xmm_rm64(0, Reg.RAX))
            # The ZERO goes in XMM1 and the VALUE stays in XMM0.  Zeroing
            # XMM0 instead — which is the shorter-looking line — destroys the
            # operand, and the compare then reads XMM0 against ITSELF and every
            # double looks equal to zero: measured, all five truthiness probes
            # answered 0 on this backend while arm64 answered CPython's four.
            self.asm.emit(encode_xorpd_xmm(1, 1))
            self.asm.emit(encode_ucomisd_xmm(0, 1))
            # CPython's `!=` on doubles: SETNE gives "not ZF", which is false
            # for an UNORDERED compare (where ZF is set), and SETP adds the
            # unordered case back — so a NaN is truthy, which is what CPython
            # says. The two-byte OR of them is `_emit_setcc_bool`'s shape and
            # not a special case of it.
            self.asm.emit(encode_setne(Reg.RAX))
            self.asm.emit(encode_setp(Reg.RCX))
            self.asm.emit(encode_or_r8_r8(Reg.RAX, Reg.RCX))
            self.asm.emit(encode_movzx_r64_r8(Reg.RAX, Reg.RAX))
            if reg is not Reg.RAX:
                self.asm.emit(encode_mov_r64_r64(reg, Reg.RAX))
            return
        if reg is not Reg.RAX:
            self.asm.emit(encode_mov_r64_r64(reg, Reg.RAX))
        if how == M.TRUTHY_FROM_STRLEN:
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, reg))
            self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        elif how == M.TRUTHY_FROM_BLOB_FIELD:
            self.asm.emit(encode_mov_r64_rm64(reg, reg, 0))
        elif how == M.TRUTHY_FROM_TEMPLATE_LIST_FIELD:
            # A Template FIELD TUPLE's truthiness IS its length — the
            # `MojoList`'s `len` field at offset 8, not the blob's offset 0
            # (which is the element array's address). An empty
            # `interpolations`/`values` tuple is falsy where the word itself
            # — a heap address — is always truthy. arm64's twin makes the
            # same load.
            self.asm.emit(encode_mov_r64_rm64(reg, reg, 8))

    def _is_its_own_truthiness(self, expr) -> bool:
        """Whether testing `expr` for truth leaves its VALUE in the register.

        False for a string (tested by `strlen`), a blob (by its count), a
        double and an `Optional`. A chain is its leaves, because one of them is
        what it evaluates to."""
        if isinstance(expr, F.BinaryOp) and expr.op in ("and", "or"):
            return (self._is_its_own_truthiness(expr.left)
                    and self._is_its_own_truthiness(expr.right))
        return (M.optional_payload_annotation(
                    self._optional_receiver_annotation(expr)) is None
                and M.truthy_lowering(self._expr_str_kind(expr), expr)
                == M.TRUTHY_NONZERO)

    def _emit_deciding_operand(self, expr, stop: bool, done: str) -> None:
        """Leave `expr`'s value in RAX and go to `done` when its truth is `stop`.

        Falls through otherwise, with the value no longer needed. `and`/`or`
        yield an OPERAND, and for a string the word that says whether it is
        empty is its length: `s or "dflt"` left that length as the result, and
        printing it as text read address 2. So the operand is kept across its
        own test, and each leaf of a chain is tested by its own kind."""
        if isinstance(expr, F.BinaryOp) and expr.op in ("and", "or"):
            decides = expr.op == "or"
            if decides == stop:
                self._emit_deciding_operand(expr.left, stop, done)
                self._emit_deciding_operand(expr.right, stop, done)
                return
            self._if_counter += 1
            go_on = f"{self.func_name}_do{self._if_counter}_n"
            self._emit_deciding_operand(expr.left, decides, go_on)
            self._emit_deciding_operand(expr.right, stop, done)
            self.asm.label(go_on)
            return
        self._refuse_untestable(expr)
        self._emit_expr(expr)
        tested = Reg.RAX
        if not self._is_its_own_truthiness(expr):
            tested = Reg.R11
            self._push_slot(Reg.RAX)
            self._emit_truthiness_of_value(expr)
            self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
            self._pop_slot(Reg.RAX)
        self.asm.emit(encode_test_r64_r64(tested, tested))
        self._record_cond_branch()
        self._emit_jcc(COND_NE if stop else COND_E, done)

    def _emit_branch_if_false(self, label: str) -> None:
        """Jump to `label` when RAX is zero (the condition is falsy)."""
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._record_cond_branch()
        self._emit_jcc(COND_E, label)

    def _emit_if(self, stmt: F.IfStmt) -> None:
        """if / elif / else — the elif chain lowers to sequential tests, each
        failing branch jumping to the next test (or to else/end).

            L_i:  <test i>  --falsy--> L_{i+1}
                  <body i>  --jmp--> end
            L_else: <else body>
            end:"""
        self._if_counter += 1
        if_id = self._if_counter
        fn = self.func_name
        end_label = f"{fn}_endif_{if_id}"

        tests = [(stmt.condition, stmt.then_body)]
        for cond, body in (stmt.elifs or []):
            tests.append((cond, body))
        has_else = stmt.else_body is not None or bool(stmt.elifs)
        else_label = f"{fn}_else_{if_id}"

        # The flagged names that may be unbound BEFORE this if: every arm
        # forks from that state, so each arm — condition first, because an
        # elif's condition runs in the pre-if state, not in the previous
        # arm's body state — is walked on a copy of it, and the join after the
        # if unions the arms' end states. With no else, the fall-through is a
        # third arm that ends where it started. A store one arm made is not a
        # store the other arm made, which is the whole reason the sets fork.
        # The x86-64 twin of arm64's, over the same `self._mub` state.
        if_base = set(self._mub) if self._lb_flags else None
        arm_ends = []
        for i, (cond, body) in enumerate(tests):
            self.asm.label(f"{fn}_if{if_id}_alt_{i}")
            if if_base is not None:
                self._mub = set(if_base)
            self._emit_truthy_word(cond)
            fail = f"{fn}_if{if_id}_alt_{i + 1}" if i + 1 < len(tests) else (
                else_label if has_else else end_label)
            self._emit_branch_if_false(fail)
            for s in body:
                self._emit_stmt(s)
            if if_base is not None:
                arm_ends.append(set(self._mub))
            if i < len(tests) - 1 or stmt.else_body is not None:
                self._emit_jmp(end_label)

        if has_else:
            self.asm.label(else_label)
            if if_base is not None:
                self._mub = set(if_base)
            for s in (stmt.else_body or []):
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

    def _emit_loop(self, cond, body, else_body, for_info) -> None:
        """while, or for over range(), with an optional else clause.

        A `while` is the obvious layout:

            start:  <test>          --done--> false:
                    <body>
            step:   jmp start
            false:  [<else body>]
            end:

        A `for … in range(…)` is NOT the same shape, and the whole difference is
        one rule: **CPython binds the loop variable to each value the iteration
        produces, so after the loop it holds the LAST one** — while this layout
        tests the counter before it is advanced, so its exit path arrives one
        past. Measured on a five-line program: `for i in range(0, 3): …` then
        `print(i)` is 2 under CPython and was 3 here.

            start:  <test>          --done--> false:
                    fallthrough to init:
            init:   i = start_val
            body:   <body>
            step:   [for: i += step]
                    <test>          --again--> body:
                    [for: i -= step]
                    jmp false
            false:  [<else body>]
            end:

        The `i -= step` is on the exit path and not on the way into the body,
        which is what makes `break` right as well: `break` leaves the counter at
        the value the body last had — the last value CPython bound — and jumps
        past it. Restoring on EVERY exit, including an empty range, would be one
        instruction shorter and would be wrong: `i = 0` before an
        `for i in range(0, 0)` is `0` under CPython and would print `-step`.
        Hence the head test being separate from the test at the bottom.

        **And the head test reads `start_val`, not the counter** — the same rule
        from the other end. CPython's `for` binds the target only when the
        iteration produces a value, so a range that yields nothing must leave a
        name that already held one alone; storing `start_val` into the counter
        before the test cannot express that, and measured on both architectures
        `i = 7; for i in range(0, 0): …` left `i == 0` where CPython leaves 7.
        So the store moved to `init:`, between the test and the body, and the
        test's left operand became the `start_val` EXPRESSION (`_emit_for_test`
        takes one, so the head and the loop back edge stay one comparison).
        That evaluates `start_val` twice, which is only sound when
        `model.expr_is_repeatable` says so; `for i in range(f(), 0)` keeps the
        store-then-test order. Nothing else about the loop moved, and no
        instruction the model has no step for was added.

        `break` jumps to end (skipping the else); `continue` jumps to step, so
        a for-loop still advances its counter."""
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        start_label = f"{fn}_loop{wid}_start"
        init_label = f"{fn}_loop{wid}_init"
        body_label = f"{fn}_loop{wid}_body"
        step_label = f"{fn}_loop{wid}_step"
        false_label = f"{fn}_loop{wid}_false"
        end_label = f"{fn}_loop{wid}_end"

        for_range = for_info is not None
        depth = self._for_depth
        end_tmp = f"_fe{depth}"
        step_tmp = f"_fs{depth}"
        descending = False
        # Whether the head test may read `start_val` and leave the store for
        # `init:`. `model.expr_is_repeatable` is the shared answer and arm64's
        # `_emit_loop` asks it for the same reason.
        bind_after_test = False
        if for_range:
            target, rargs = for_info
            start_val, end_val, step_val = _range_info(rargs)
            lit_step = self._static_int(step_val)
            if lit_step is not None and lit_step < 0:
                descending = True
            # The bound and step are evaluated ONCE, before the loop, into
            # temps: re-evaluating them per iteration would re-run any calls
            # in the range() arguments.
            self._emit_expr(end_val)
            self._store_var(end_tmp, Reg.RAX)
            if lit_step is None:
                self._emit_expr(step_val)
                self._store_var(step_tmp, Reg.RAX)
                if self.python_source:
                    self._emit_no_zero_step(Reg.RAX)
            self._emit_expr(start_val)
            if M.expr_is_repeatable(start_val):
                bind_after_test = True
            else:
                self._store_var(target, Reg.RAX)
            self._for_depth += 1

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
        # is a name the flag SETS, through the same hook. The x86-64 twin of
        # arm64's, over the same `self._mub` state.
        saved_mub = set(self._mub) if self._lb_flags else None

        self._loops.append({"start": start_label, "step": step_label,
                            "break": end_label,
                            "fin_depth": len(self._pending_finally)})
        try:
            self.asm.label(start_label)
            leave_cc = None
            if for_range:
                leave_cc = COND_LE if descending else COND_GE
                self._emit_for_test(
                    start_val if bind_after_test else F.IdentExpr(target),
                    end_tmp, leave_cc, false_label,
                    step_tmp if lit_step is None else None)
                if bind_after_test:
                    self.asm.label(init_label)
                    self._emit_expr(start_val)
                    self._store_var(target, Reg.RAX)
            else:
                self._emit_truthy_word(cond)
                self._emit_branch_if_false(false_label)

            self.asm.label(body_label)
            for s in body:
                self._emit_stmt(s)

            self.asm.label(step_label)
            if for_range:
                self._emit_for_inc(target, step_val, step_tmp, lit_step)
                # The loop-back test is the same comparison as the head test
                # with the opposite polarity, emitted by the same helper, so the
                # two cannot drift into disagreeing about when the loop ends.
                self._emit_for_test(F.IdentExpr(target), end_tmp,
                                    cond_negated(leave_cc), body_label,
                                    step_tmp if lit_step is None else None)
                self._emit_for_restore(target, step_val, step_tmp, lit_step)
                self._emit_jmp(false_label)
            else:
                self._emit_jmp(start_label)

            self.asm.label(false_label)
            if saved_mub is not None:
                self._mub = saved_mub
            for s in (else_body or []):
                self._emit_stmt(s)
            self.asm.label(end_label)
        finally:
            if for_range:
                self._for_depth -= 1
            self._loops.pop()

    def _emit_no_zero_step(self, reg) -> None:
        """Stop, as CPython does, if the step of a `range` in `reg` is 0."""
        self._if_counter += 1
        ok = f"{self.func_name}_step{self._if_counter}_ok"
        self.asm.emit(encode_test_r64_r64(reg, reg))
        self._emit_jcc(COND_NE, ok)
        self._say(LW.NO_RANGE_STEP)
        self._emit_call_exit(1)
        self.asm.label(ok)

    def _emit_for_test(self, left, end_tmp: str, cc: int,
                       label: str, step_tmp=None) -> None:
        """CMP the loop's left operand against the bound and jump to `label`
        on `cc`.

        `left` is an EXPRESSION, because the loop head tests `range()`'s own
        `start` while the loop back edge tests the counter — and both go through
        here so the two cannot drift into disagreeing about when the loop ends.

        `cc` is a CONDITION CODE, and the caller supplies both polarities of the
        same comparison: the loop head jumps on the one that leaves the loop and
        the loop back edge on its negation.

        The branch LEAVES the loop when its condition is the negation of the
        loop's own: an ascending range runs while i < end and leaves on
        i >= end, a descending one runs while i > end and leaves on i <= end.
        (The `while` form cannot get this wrong, because it branches on the
        negation of a value the condition expression already produced.) Signed,
        since the counter and the bound are int64 values.

        `step_tmp` holds a step that only the run knows. The caller's condition
        is an ascending loop's then, and a negative step trades the two sides.
        """
        self._emit_expr(left)
        self._load_var(end_tmp, Reg.R11)
        if step_tmp is not None:
            self._if_counter += 1
            up = f"{self.func_name}_step{self._if_counter}_up"
            self._load_var(step_tmp, Reg.R10)
            self.asm.emit(encode_test_r64_r64(Reg.R10, Reg.R10))
            self._emit_jcc(COND_GE, up)
            self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RAX))
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
            self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.R10))
            self.asm.label(up)
        self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
        self._record_cond_branch()
        self._emit_jcc(cc, label)

    def _emit_for_inc(self, target: str, step, step_tmp: str, lit_step) -> None:
        """Advance a for-range counter by `step`."""
        self._emit_for_step(target, step, step_tmp, lit_step, subtract=False)

    def _emit_for_restore(self, target: str, step, step_tmp: str,
                          lit_step) -> None:
        """Walk the counter BACK by `step`, on the loop-exit path.

        Shares `_emit_for_inc`'s body with the direction flipped, because a step
        the advance can lower and the restore cannot would leave the value the
        loop exits with undefined for exactly the spellings a program is most
        likely to use. `_emit_loop`'s docstring is why the restore is here."""
        self._emit_for_step(target, step, step_tmp, lit_step, subtract=True)

    def _emit_for_step(self, target: str, step, step_tmp: str, lit_step,
                       subtract: bool) -> None:
        self._load_var(target, Reg.RAX)
        if lit_step is not None:
            if lit_step == 0:
                raise CodegenError("range() step must not be zero")
            # `imm` is the amount to move BY, and `enc` is how to move it: a
            # negative literal means SUB, and an ADD of the negated immediate is
            # the only other spelling (x86-64's imm32 is signed, so ADD takes the
            # negation directly).
            amount = -lit_step if subtract else lit_step
            enc_add = encode_sub_r64_imm32 if amount < 0 else encode_add_r64_imm32
            if abs(amount) <= 0x7FFFFFFF:
                self.asm.emit(enc_add(Reg.RAX, abs(amount)))
            else:
                self.asm.emit(encode_mov_r64_imm32(Reg.R11, amount))
                self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R11))
        else:
            # A negative literal arrives as UnaryOp('-', IntLiteral(n)), so
            # both spellings have to reduce to a static step.
            self._load_var(step_tmp, Reg.R11)
            self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.R11) if subtract
                          else encode_add_r64_r64(Reg.RAX, Reg.R11))
        self._store_var(target, Reg.RAX)

    # ── containers ───────────────────────────────────────────────────
    #
    # A list, tuple, set or dict is a BLOB in the frame, not a heap object:
    #     list/tuple/set:  [count:i64][element 0]…[element n-1]
    #     dict:            [count:i64][key 0][value 0]…      (pairs, 16 bytes)
    #     slice view:      [count:i64][element …]            (a materialized copy)
    # and its VALUE is the blob's address. The layout is the arm64 backend's
    # byte for byte, so a value produced by either backend describes the same
    # thing and a future proof model only has to learn it once.

    def _blob_available(self) -> int:
        """Bytes of container area this function has, as a SIZE.

        The region is fixed at compile time — `_BLOB_BYTES` below the saved
        registers — and the receiver frames a constructor call reserves sit at
        its BOTTOM (see where `_list_cursor` is initialized), so what a literal
        can use is the region minus them. Stated as a size because that is what
        a reader needs: `self._blob_cap` is the region's top as a negative
        frame OFFSET, and printing that next to a byte count is how the old
        message came to say "16368 > -16 bytes"."""
        return self._blob_bytes - self._frame_recv_bytes

    def _blob_used(self) -> int:
        """Bytes of container area already reserved, as a SIZE.

        The cursor is an offset that starts at the bottom of the region and
        grows up, so the bytes spent are its distance from where it started."""
        return self._list_cursor - (self._blob_base + self._frame_recv_bytes)

    def _reserve_blob(self, nbytes: int, what: str) -> int:
        """Reserve `nbytes` of blob area, returning its RBP-relative offset.

        The whole blob is reserved BEFORE any element is evaluated, so a
        nested container lands above its parent rather than inside the region
        the parent is still filling."""
        if nbytes > self._blob_available() - self._blob_used():
            raise CodegenError(M.frame_blob_refusal(
                what, nbytes, self._blob_available() - self._blob_used()))
        offset = self._list_cursor
        self._list_cursor += nbytes
        return offset

    def _refuse_an_element_blob(self, element, cap: int, bytes_: int) -> None:
        """Refuse a comprehension whose ELEMENT allocated a frame blob.

        Asked with the delta the caller measured across the element's own
        emission, and raised only when it is non-zero — so the question is
        "did this element allocate", which the ledger answers, rather than a
        predicate over node types that would be a second list of `_reserve_blob`'s
        callers to keep in step. The arm64 backend asks the same question of its
        own ledger in its own leaf; the MESSAGE is `model`'s, so the two
        architectures cannot refuse this differently.
        """
        if not bytes_ or cap <= 1:
            return
        raise CodegenError(M.comprehension_element_blob_refusal(
            f"a comprehension in {self.func_name or '<module>'}", element,
            cap, bytes_))

    def _emit_relocated_blob_base(self, res_offset: int, array_off: int,
                                  slot_size: int) -> None:
        """R11 = slot i of the element array, where i is the result's count.

        The x86-64 twin of arm64's `_emit_relocated_list_base` over the same
        arithmetic: the slot is `array_off + i * slot_size` and i is the
        result blob's count word — the number of elements appended so far —
        read into R10 from `res_offset`, because the element is built before
        the append that increments it. The size goes through RDI and the
        caller's count store overwrites R10 next, so the sequence touches
        only R10, R11 and RDI besides computing R11.
        """
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
        self._emit_blob_base(array_off, Reg.R11)
        self._emit_mov_imm(Reg.RDI, slot_size)
        self.asm.emit(encode_imul_r64_r64(Reg.R10, Reg.RDI))
        self.asm.emit(encode_add_r64_r64(Reg.R11, Reg.R10))

    def _materialize_compr_element(self, element, res_offset: int, cap: int,
                                   before: int) -> None:
        """Give the element its OWN container per iteration, or refuse.

        The x86-64 twin of arm64's method over the same shared predicate
        (`M.comprehension_element_is_flat_container`, which also accepts a
        nested comprehension whose produced values are words) and the same
        message, so the two architectures cannot materialise — or refuse — an
        element differently. RAX on entry holds the element's blob and on exit
        the per-iteration copy `_compr_append_elem` appends.

        The blob size is the ledger delta for a literal (its own reservation), the
        nested comprehension's recorded RESULT size
        (`_last_compr_result_size`) for a comprehension, because the delta also
        carries the nested iterables, the concat's OWN result size for a `+`,
        because the delta also carries its two operands, and the delta PLUS a
        returned block's size for a call — because `container_returned_blob_sites`
        parks those blocks ABOVE the blob region precisely so they cannot collide
        with the ledger, so one block is rewritten per iteration exactly as a
        display is while the ledger does not move at all. `i` is the result blob's
        count word (elements appended so far), the destination is
        `array_base + i * blob_size`, and the copy is `memcpy`, which returns the
        destination in RAX for free. `before` is the ledger position as the
        element's emission began, measured BEFORE the array below steps the same
        ledger.
        """
        bytes_ = self._list_cursor - before
        ret = self._ret_blob_sites.get(id(element))
        if ret is not None:
            bytes_ += ret[0]
        if not bytes_ or cap <= 1:
            return
        if M.comprehension_element_is_flat_container(element):
            blob_size = (self._last_concat_result_bytes
                         if isinstance(element, F.BinaryOp) else bytes_)
        elif M.comprehension_result_is_flat(element) \
                and self._last_compr_result_size > 0:
            blob_size = self._last_compr_result_size
        elif M.comprehension_element_is_relocatable(element):
            # A container literal that holds containers of its own (a list of
            # lists among them): each such container reserved its OWN
            # per-iteration array at the element's own site (see
            # `_emit_relocated_blob_base`), and the element's emission left
            # RAX on the slot this iteration owns, so the append appends it
            # as-is and nothing here moves.
            return
        else:
            raise CodegenError(M.comprehension_element_blob_refusal(
                f"a comprehension in {self.func_name or '<module>'}", element,
                cap, bytes_))
        array_off = self._reserve_blob(cap * blob_size,
                                       "comprehension element array")
        # count = result element count so far (= this iteration's ordinal).
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
        # dest = array_base + count * blob_size
        self._emit_blob_base(array_off, Reg.R11)
        self._emit_mov_imm(Reg.RDI, blob_size)
        self.asm.emit(encode_imul_r64_r64(Reg.R10, Reg.RDI))
        self.asm.emit(encode_add_r64_r64(Reg.R11, Reg.R10))
        # memcpy(dest, src, blob_size): rdi=dest, rsi=src, rdx=n.
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.R11))
        self._emit_mov_imm(Reg.RDX, blob_size)
        self._emit_extern_call("memcpy")            # returns dest in RAX

    # ── how many times the code being emitted runs ────────────────────
    #
    # A blob's reservation is made ONCE per site, so a site inside a loop has
    # to reserve for the LAST iteration rather than the first. Four questions,
    # and `model.blob_loop_growth` is the arithmetic that turns their answers
    # into a number; arm64's four are the same four, reading the same model
    # functions, so the two machines cannot size a loop-carried container
    # differently.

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
        start, stop, step = _range_info(rargs)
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

    def _emit_elem_addr(self, base_reg: Reg, index_reg: Reg, dst_reg: Reg,
                        header: int = 8, scale: int = 3) -> None:
        """dst = base + header + (index << scale) — one blob element.

        The blob's elements start `header` bytes in (past the count, or past
        count+key for a dict pair) and are `1 << scale` bytes apart. Written
        as a shift and two adds rather than a multiply of a partly-built
        address, because `(base + header) * index` is a different — and
        silently plausible — address."""
        self.asm.emit(encode_mov_r64_r64(dst_reg, index_reg))
        self.asm.emit(encode_shift_r64_imm8("<<", dst_reg, scale))
        self.asm.emit(encode_add_r64_imm32(dst_reg, header))
        self.asm.emit(encode_add_r64_r64(dst_reg, base_reg))

    def _emit_blob_base(self, offset: int, reg: Reg) -> None:
        """reg = RBP + offset — the blob's address.

        RBP-relative rather than RSP-relative because RSP moves while
        expressions are evaluated (pushed temporaries) but a blob lives until
        the function returns."""
        self.asm.emit(encode_lea_r64_rm64(reg, Reg.RBP, offset))

    def _emit_ctor_receiver(self, node) -> None:
        """RAX = the block the inlined `__init__` is constructing, or its slot.

        The x86-64 twin of arm64's `_emit_ctor_receiver`, over the same two
        shared nodes: `model.struct_constructor_sites` gives the same site and
        `_emit_blob_base` the same `RBP + offset` address, so the address the
        method receives is the block the store loop is writing into on both
        architectures rather than one address computed here and another there.

        RAX rather than another register because this is reached through
        `_emit_expr`, which leaves a value in RAX, and a field read is the same
        `[RBP + base + 8k]` load `_emit_block_store` performs.
        """
        site = self._frame_sites.get(id(node.call))
        if site is None:
            raise CodegenError(
                f"a read of the receiver of a constructor at a site this "
                f"function did not reserve a receiver frame for — the frame "
                f"layout and the body disagree, which is a compiler bug, not a "
                f"program error")
        base = self._blob_base + site[1]
        self._emit_blob_base(base, Reg.RAX)
        if isinstance(node, M.CtorField):
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX, 8 * node.slot))

    def _emit_empty_blob(self, count: int = 0, stride: int = M.ELEM_STRIDE,
                         what: str = "empty containers", node=None) -> None:
        """A blob of `count` zeroed elements, base in RAX.

        `List()`, `List[Int]()`, `bytearray(3)` and the rest of
        `model.EMPTY_BLOB_CTORS`, and it is `_emit_list` with its elements
        deleted — the same `[count][elements]` layout and the same reservation
        arithmetic, because a container built by a CONSTRUCTOR has exactly the
        shape a literal of `count` zeros has. The shared parts
        (`_reserve_blob`, `_emit_blob_base`, `_emit_mov_imm`, the store) are the
        same calls in the same order, so the two layouts and the two
        architectures cannot drift.

        Its own method rather than a call into `_emit_list` with a synthesised
        `ListExpr`, for the reason arm64's `_emit_empty_blob` gives at length:
        `_emit_list` also handles a star-unpack and reserves CAPACITY slots
        when the function appends to the literal, and neither applies to a
        constructor's result — appending to an empty container built by
        `List()` is a different question that `_scan_list_caps` does not answer.

        **`count` and `stride` are what make a BYTE blob**, and both come from
        the model (`blob_constructor_lowering` for the number,
        `blob_ctor_elem_stride` for the width) so the reservation cannot
        disagree with the kind the value model gave the name. The elements are
        explicitly zeroed rather than assumed: the blob region is not zeroed on
        entry, so an unwritten byte would be whatever the previous blob left
        there — a right count over arbitrary bytes.
        """
        # The APPEND capacity the scan found for this node (`_scan_list_caps`),
        # asked for by NODE ID the same way `_emit_list` asks: it is what makes
        # a constructor-built blob grow, so `var b = bytearray(); b.append(1)`
        # reserves the way `xs = []; xs.append(1)` does.
        extra = self._list_caps.get(id(node), 0) if node is not None \
            else 0
        nbytes = M.BLOB_HEADER_BYTES + (count + extra) * stride
        offset = self._reserve_blob(nbytes, what)
        if node is not None:
            self._materialised[id(node)] = (offset, nbytes)
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, count)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        for i in range(count):
            self._emit_blob_base(offset, Reg.R11)
            self._emit_mov_imm(Reg.R10, 0)
            if stride == 1:
                self.asm.emit(encode_mov_rm8_r8(
                    Reg.R11, M.BLOB_HEADER_BYTES + i, Reg.R10))
            else:
                self.asm.emit(encode_mov_rm64_r64(
                    Reg.R11, M.BLOB_HEADER_BYTES + stride * i))
        self._emit_blob_base(offset, Reg.RAX)

    def _emit_str_concat_stack(self) -> None:
        """Concat left=[RSP+16], right=[RSP+0] (pushed slots) -> RAX.

        Consumes both slots. Same malloc+strcpy+strcat as `_emit_str_concat`.
        """
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 0))  # right
        self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        self._push_slot(Reg.RAX)  # len_right
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 2 * _SLOT))  # left
        self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        self._pop_slot(Reg.RDI)  # len_right
        self.asm.emit(encode_add_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_add_r64_imm32(Reg.RDI, 1))
        self._emit_extern_call("malloc")
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))  # dest
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, _SLOT))  # left
        self._emit_extern_call("strcpy")
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))  # dest
        self._pop_slot(Reg.RSI)  # right
        self._emit_extern_call("strcat")
        self._pop_slot(Reg.R11)  # left

    def _emit_tstring_stringify(self, node) -> None:
        """Render one t-string interpolation value as a C string in RAX."""
        kind = self._expr_str_kind(node)
        if kind == M.STR_KIND:
            self._emit_expr(node)
            return
        if kind == M.FLOAT_KIND:
            self._emit_expr(node)
            # double bit pattern in RAX; SysV passes double args in XMM0.
            self.asm.emit(encode_movq_xmm_rm64(0, Reg.RAX))
            self._emit_extern_call(M.TSTRING_RENDER_DOUBLE_HELPER)
            return
        self._emit_expr(node)
        if isinstance(node, F.BoolLiteral):
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_extern_call(M.TSTRING_RENDER_BOOL_HELPER)
        else:
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_extern_call(M.TSTRING_RENDER_INT_HELPER)

    def _emit_tstring_rendered(self, expr) -> None:
        """A Mojo-source t-string rendered as its TString text (a string).

        Mojo's `t"..."` renders to the interpolated string text (not a PEP 750
        Template object — that is the Python-source case). Concatenate the
        literal parts with the rendered form of each interpolation value.
        """
        strings, interpolations = M.tstring_template_parts(expr)
        expr_nodes = M.tstring_expr_nodes(expr)
        # Accumulator string in RAX.
        self.asm.emit(encode_lea_r64_rip(Reg.RAX, 0))
        self.asm.emit_label_rip(self._intern_string(strings[0] if strings else ""),
                                here_offset=-4)
        for i, (_expr_text, _spec, _conv) in enumerate(interpolations):
            # acc = concat(acc, rendered(value))
            self._push_slot(Reg.RAX)  # left = acc
            self._emit_tstring_stringify(expr_nodes[i])
            self._push_slot(Reg.RAX)  # right = rendered
            self._emit_str_concat_stack()
            # acc = concat(acc, next literal)
            self._push_slot(Reg.RAX)  # left = acc
            next_lit = strings[i + 1] if i + 1 < len(strings) else ""
            self.asm.emit(encode_lea_r64_rip(Reg.RAX, 0))
            self.asm.emit_label_rip(self._intern_string(next_lit), here_offset=-4)
            self._push_slot(Reg.RAX)  # right = literal
            self._emit_str_concat_stack()

    def _emit_tstring(self, expr) -> None:
        """A t-string literal → a real Template, built by the runtime.

        The x86-64 twin of arm64's `_emit_tstring`, over the same shared
        parts (`model.tstring_template_parts` normalises them, so the
        two architectures cannot build different Templates from one
        literal) and the same runtime constructors: evaluate each field,
        `mojo_interpolation_new` per field, `mojo_template_new` over the
        two arrays, result in RAX. The arm this replaces interned the
        placeholder text as a `char *` — the miscompile the pipeline
        refusal then existed to hide.

        The arrays live in the frame blob area (`_reserve_blob`, before
        any field is evaluated — the `_emit_list` discipline), because
        the extern calls clobber every caller-saved register but write
        nothing into this function's frame. Argument registers follow
        SysV: value/expression/conversion/spec in RDI/RSI/RDX/RCX for
        the interpolation constructor, strings/interpolations/count in
        RDI/RSI/RDX for the template's.
        """
        refusal = M.tstring_build_refusal(expr)
        if refusal is not None:
            raise CodegenError(refusal)
        strings, interpolations = M.tstring_template_parts(expr)
        expr_nodes = M.tstring_expr_nodes(expr)
        spec_nodes = M.tstring_spec_nodes(expr)
        count = len(interpolations)
        strs_off = self._reserve_blob(8 * (len(strings) + count),
                                      "the arrays of a t-string literal")
        interps_off = strs_off + 8 * len(strings)

        def _lea_text(reg, text):
            # The StringLiteral arm's RIP-relative LEA, into `reg`:
            # 7-byte encoding, displacement field 4 bytes from the end.
            self.asm.emit(encode_lea_r64_rip(reg, 0))
            self.asm.emit_label_rip(self._intern_string(text),
                                    here_offset=-4)

        for i, text in enumerate(strings):
            _lea_text(Reg.R10, text)
            self._emit_blob_base(strs_off, Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * i, Reg.R10))
        for i, (expr_text, spec, conv) in enumerate(interpolations):
            self._emit_expr(expr_nodes[i])
            spec_node = spec_nodes[i]
            if spec_node is None:
                self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
                _lea_text(Reg.RSI, expr_text)
                self._emit_mov_imm(Reg.RDX, ord(conv) if conv else 0)
                _lea_text(Reg.RCX, spec)
            else:
                # A spec with nested fields is a runtime expression (`">" +
                # str(w)`); evaluating it clobbers RAX, which holds the field
                # VALUE. Keep it in a 16-byte stack slot across the spec's
                # emission (the _SLOT rule keeps RSP 16-byte aligned at CALLs),
                # then place value/expression/conversion/spec in
                # RDI/RSI/RDX/RCX for the constructor.
                self._push_slot(Reg.RAX)
                self._emit_expr(spec_node)
                self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
                _lea_text(Reg.RSI, expr_text)
                self._emit_mov_imm(Reg.RDX, ord(conv) if conv else 0)
                self._pop_slot(Reg.RDI)
            self._emit_extern_call("mojo_interpolation_new")
            self._emit_blob_base(interps_off, Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * i, Reg.RAX))
        self._emit_blob_base(strs_off, Reg.RDI)
        self._emit_blob_base(interps_off, Reg.RSI)
        self._emit_mov_imm(Reg.RDX, count)
        self._emit_extern_call("mojo_template_new")

    # The `MojoTStrTemplate` and `MojoTStrInterpolation` word offsets, as
    # `runtime/fire_runtime.h` declares them: the Template's `strings` pointer
    # at 0, `interpolations` at 8, `count` at 16; an interpolation's `value` at
    # 0, `expression` at 8 and `format_spec` at 24 (offset 16 is the one-byte
    # conversion, whose `char *` spelling is the runtime helper's, not a
    # load). `lib/Extern.lean` states the same layout (`TemplateAt`,
    # `InterpolationAt`), and the two are the same numbers. arm64's copy of
    # these (`ARM64Codegen._TSTR_*`) reads the same runtime header and must
    # not drift from it. `_TSTR_ICONV` is named for the layout and read by
    # NOBODY here: a word load at 16 would take the byte plus seven
    # padding bytes, and the `char *` the read answers is the helper's
    # spelling of that byte (see `_emit_template_field`).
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
        some other value with a `.strings` field of its own is not taken.
        arm64's copy (`ARM64Codegen._template_field_parts`) asks the same
        question of the same nodes, so the two accept the same shapes."""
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
            # A Mojo-source t-string renders as a string, not a Template.
            return bool(self.python_source)
        if self._expr_str_kind(expr) == M.TEMPLATE_KIND:
            return True
        return self._template_base_by_construction(expr)

    def _template_base_by_construction(self, expr) -> bool:
        """Construction-evidence Template bases the kind map cannot see.

        arm64's twin, word for word in substance: a rewritten bare
        one-field base (exactly one construction binding storing a
        Template-kind value) and a frame-slot field whose EVERY
        construction in the image stores one (the method-receiver
        shape).  Both model helpers answer only from construction
        evidence; an annotation alone classifies nothing here.
        """
        try:
            cur = self._cur_fn

            def _kind_of(fn_, node):
                return self._vkinds_for(fn_.name, fn_, frozenset()).kind_of(node)

            if isinstance(expr, F.IdentExpr):
                if M.one_word_local_template_base(
                        cur, expr.name, self._structs, _kind_of):
                    return True
                if M.one_word_local_template_store_base(
                        cur, expr.name, expr, self._structs, _kind_of):
                    # arm64's twin arm: the store-established door for a
                    # rewritten bare one-field base.
                    return True
                if M.call_bound_template_base(
                        cur, expr.name, self._structs,
                        self._functions, _kind_of):
                    # arm64's twin arm: bound once from a call whose
                    # callee unanimously returns a Template.
                    return True
                if M.param_template_base(cur, expr.name, self._structs):
                    # arm64's twin arm (round 27, locus 5):
                    # param-arrived one-field holder.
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
            if isinstance(expr, F.CallExpr):
                # arm64's twin arm: a direct call base.
                return M.call_expr_template_base(
                    expr, self._structs, self._functions, _kind_of)
            if isinstance(expr, F.SubscriptExpr):
                # arm64's twin arm: a call-arrived list element base.
                return M.list_element_template_base(
                    cur, expr, self._structs, self._functions, _kind_of)
            if isinstance(expr, F.MemberExpr) \
                    and isinstance(expr.obj, F.IdentExpr):
                if self._template_store_established(expr, _kind_of):
                    return True
                if M.param_field_template_base(
                        cur, expr.obj.name, expr.member, self._structs):
                    # arm64's twin arm (round 27, locus 5):
                    # param-arrived holder field, incl. param-as-entry.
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
        """Store-site evidence for a `<root>.<field>` Template base:
        arm64's twin — the nearest PRECEDING store to that field in
        the current function stores a Template-kind value (encounter
        order), an augmented store or a non-Template nearest store
        answers False.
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
        `.format_spec` and `.conversion` are `char *` words, so they are
        `str`, which is what `printf("%s")` and the string-comparison arms
        ask — `.conversion` is its helper-spelled text (`None` or the one
        character), which renders and compares exactly as CPython renders
        that value, and the None-sensitive questions are refused for it by
        `_is_template_conversion_value`'s readers rather than by the kind.
        `.value` is the interpolation's value WORD, and it carries
        `TEMPLATE_VALUE_KIND` — the kind the values tuple's elements carry,
        because it IS the same word (`t.values[i]` is
        `t.interpolations[i].value` per element): `print` of it is the
        runtime's word spelling, CPython's `print` of the value, where the
        old None answer reached `print` as the cannot-tell refusal rather
        than as a number. A record member read (`ys[0].value`, off an
        interpolations tuple) answers the same kind as the direct shape,
        because it is the same load. arm64's copy answers the same shapes
        for the same reason.

        The BARE fields (`<T>.strings`, `<T>.interpolations`, `<T>.values`)
        answer the runtime's tuple views, so they carry the field-tuple kind
        (`M.template_list_kind`, the same string the ValueKinds arm answers
        for the same shape — one spelling, two channels, because this one is
        asked of the shapes the name tables do not hold). The gate is the
        kind map's TEMPLATE_KIND answer for the base, the SAME gate the
        ValueKinds arm asks, so a read is never lowered onto a helper whose
        tuple no kind-table consumer can see (the printf evidence reads
        `ValueKinds`): a base the construction doors establish but no
        declaration or binding names keeps today's bare-read behaviour, which
        is not this arm's to change."""
        if isinstance(expr, F.MemberExpr) \
                and expr.member in M.TEMPLATE_LIST_FIELDS \
                and self._expr_str_kind(expr.obj) == M.TEMPLATE_KIND:
            return M.template_list_kind(expr.member)
        # An Interpolation RECORD's member reads — `ys[0].value`,
        # `ys[0].expression`, … off an interpolations tuple — answer the
        # SAME kinds the direct `<T>.interpolations[i].<member>` shape
        # answers below, because they are the same loads and the same
        # words (the record member arm in the MemberExpr emission path
        # lowers them at the record's own offsets). The gate is the base's
        # kind, so a `.value` on any other word is untouched.
        if isinstance(expr, F.MemberExpr) \
                and self._expr_str_kind(expr.obj) == M.TEMPLATE_INTERP_KIND:
            if expr.member == "value":
                return M.TEMPLATE_VALUE_KIND
            if expr.member in ("expression", "format_spec", "conversion"):
                return M.STR_KIND
            return None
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
        if field == "interpolations" and member == "value":
            # The value word — the same word `t.values[i]` holds (the
            # values tuple IS `interpolations[i].value` per element), so it
            # carries the same kind: `print` of it is the runtime's word
            # spelling, which is CPython's `print` of the value for the
            # kinds a t-string field commonly holds. It was answered as
            # None ("the ordinary integer read decides") while the bare
            # reads it now joins were refused, and None reaches `print` as
            # the cannot-tell refusal, not as a number.
            return M.TEMPLATE_VALUE_KIND
        return None

    def _is_template_conversion_read(self, expr) -> bool:
        """True when `expr` IS a `.conversion` read, directly spelled.

        Structural only (the `_template_field_parts` shape with the
        `conversion` member): asked by `_note_binding`, where the
        question is what a name was just bound FROM, and by
        `_is_template_conversion_value` for the direct spelling.
        arm64's twin answers the same shape the same way."""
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
        arm64's twin carries the same predicate and the same boundary.
        """
        if self._is_template_conversion_read(expr):
            return True
        if isinstance(expr, F.WalrusExpr):
            # `(c := t.interpolations[0].conversion)` binds AND reads in
            # one spelling: the walrus's value is the read, whatever it
            # was bound to moments earlier. arm64's twin unwraps the same.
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
        `_emit_compare_chain`: the chain is a separate emitter that never
        reaches `_emit_binop` (its links are word compares off the
        stack), so asked only there a chained `conv == "None"` would
        answer from the text while the plain comparison refuses.
        arm64's twin carries the same helper, asked in its branch
        shortcut too.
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

    def _emit_tstr_word_load(self, base_reg: Reg, byte_off: int,
                             dst: Reg) -> None:
        """`dst = [base_reg + byte_off]` — one word out of a Template struct,
        and the twin of arm64's `_emit_blob_load` in its TWO forms.

        The displacement form for anything a disp32 holds — every index a
        real Template's count bounds, which is every index that survives the
        bound check in `_emit_template_field` — and the register form past
        that: the offset materialized into R11 and added to the base, which
        is arm64's switch to the register-offset form at its own immediate
        limit. An index a corrupt count word lets through reads the same word
        here as it would read there, instead of crashing this encoder with a
        displacement too wide to spell."""
        if -0x80000000 <= byte_off <= 0x7FFFFFFF:
            self.asm.emit(encode_mov_r64_rm64(dst, base_reg, byte_off))
            return
        self._emit_mov_imm(Reg.R11, byte_off)
        self.asm.emit(encode_add_r64_r64(base_reg, Reg.R11))
        self.asm.emit(encode_mov_r64_rm64(dst, base_reg, 0))

    def _emit_template_field(self, expr) -> bool:
        """Lower `<T>.strings[i]`, `<T>.interpolations[i].value`, `.expression`,
        `.format_spec` and `.conversion`, and the BARE fields
        `<T>.strings`/`<T>.interpolations`/`<T>.values`.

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

        The BARE fields are the runtime's tuple views, and they are the
        first arm here: the base goes into RAX (moved to RDI, the one
        argument the helper takes) and the call's `MojoList *` answer in
        RAX IS the read's word — `mojo_template_strings_list` /
        `mojo_template_interpolations_list` / `mojo_template_values_list`
        (`M.template_list_helper`), the same helpers the compiled path calls
        for the same three reads, each building a freshly tuple-marked list.
        The tuple is NOT the frame blob: its count is the `len` field at
        offset 8 and its elements hang off the `data` pointer at offset 0,
        which is what the field-tuple kinds (`M.TEMPLATE_LIST_KIND` and its
        element suffixes) tell every reader — `len` off offset 8, the
        element walk off the `data` pointer — and what the container walks
        refuse to guess at. The gate is the kind map's TEMPLATE_KIND answer
        for the base, the SAME gate `_template_field_kind` and the
        ValueKinds arm each ask, so a read is never lowered onto a helper
        whose tuple no kind-table consumer can see.

        The load: the Template pointer (the base, emitted into RAX), then the
        array word at its offset, then the element at `8*i`, then the field.
        Each step is a load out of the struct the constructor wrote, so the
        offsets are the ones `_TSTR_*` names and nothing else is read. This
        is arm64's `_emit_template_field` with X0's RAX spelling: the same
        shape matcher, the same two bound checks, the same refusals over the
        same shared texts, so one architecture accepting and the other
        refusing is not a state this pair can reach.

        A literal base (`(t"...").strings[i]`) has its parts in the source, so
        an index past its count is refused at compile time
        (`template_index_refusal`). A base bound to a name does not: the name
        may be rebound on another branch, so the literal index is checked at
        RUN TIME against the struct's own count word, and an out-of-range read
        says what it hit and exits 1 (the shape every out-of-range subscript
        has here), rather than reading the next word of the array."""
        # The BARE field reads — the first arm, because they are the shape
        # the struct-array loads below cannot serve: there is no index, and
        # the answer is the runtime's tuple, not a word of the struct. The
        # helper allocates and registers the list, so the readers above read
        # it exactly as a heap list. SysV: RDI = the one argument, RAX = the
        # answer. arm64's twin makes the same call over the same base.
        if isinstance(expr, F.MemberExpr) \
                and expr.member in M.TEMPLATE_LIST_FIELDS \
                and self._expr_str_kind(expr.obj) == M.TEMPLATE_KIND:
            self._emit_expr(expr.obj)                 # RAX = the Template
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_extern_call(                   # RAX = the MojoList *
                M.template_list_helper(expr.member))
            return True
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
        self._emit_expr(base)                    # RAX = the Template pointer
        if not isinstance(base, F.TstringLiteral):
            # Run-time bound against the struct's `count` word. The strings
            # array holds count + 1 entries (index <= count) and the
            # interpolations array holds count (index < count). The compare
            # is arm64's and not re-derived: `cmp` of the count against the
            # index, unsigned, with `hs`/`hi` to the ok label — the C field
            # is `int64_t` and lib/Extern.lean's `template_at_count_agrees`
            # states the same assumption, and JAE/JA are the x86 spellings
            # of the same unsigned >= / >.
            self._if_counter += 1
            sid = self._if_counter
            ok_label = f"{self.func_name}_tstr{sid}_ok"
            self._emit_tstr_word_load(Reg.RAX, self._TSTR_COUNT,
                                      Reg.R10)              # R10 = count
            self._emit_mov_imm(Reg.R11, i)
            self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R11))  # count - index
            self._emit_jcc(COND_AE if field == "strings" else COND_A,
                           ok_label)
            self._emit_stop_diagnostic(M.subscript_out_of_range_message(
                M.spelled(expr), f"Template {field} array"))
            self._emit_call_exit(1)
            self.asm.label(ok_label)
        if field == "strings":
            self._emit_tstr_word_load(Reg.RAX, self._TSTR_STRINGS,
                                      Reg.R10)              # R10 = strings
            self._emit_tstr_word_load(Reg.R10, 8 * i, Reg.RAX)  # strings[i]
            return True
        self._emit_tstr_word_load(Reg.RAX, self._TSTR_INTERPOLATIONS,
                                  Reg.R10)                  # R10 = records
        self._emit_tstr_word_load(Reg.R10, 8 * i, Reg.R11)  # R11 = record i
        if member == "conversion":
            # R11 holds the record, and RDI is where the helper takes its
            # argument; its `char *` answer comes back in RAX. No word is
            # loaded at `_TSTR_ICONV`: that byte plus its padding is not a
            # value anything may read as one.
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.R11))
            self._emit_extern_call(M.TSTRING_CONVERSION_HELPER)
            return True
        self._emit_tstr_word_load(Reg.R11, member_off, Reg.RAX)  # the field
        return True

    def _emit_list(self, expr) -> None:
        """A list/tuple/set literal → its blob address in RAX.

        Elements are int64s, string addresses or inner-blob addresses. A `*`
        operand is expanded statically when it is a literal and spliced at run
        time when it is not — the second shape routes to `_emit_list_star`,
        which is arm64's answer to the same construct reached the same way
        rather than a second implementation of it.

        The blob is allocated with CAPACITY slots, not `n` of them, when the
        function appends to this literal (see `_scan_list_caps`): the count
        field still starts at `n`, so every reader of the blob is unchanged,
        and the slots past the count are the room `append` writes into."""
        if any(isinstance(el, F.UnaryOp) and el.op == "*"
               for el in (expr.elements or [])):
            self._emit_list_star(expr)
            return
        elements = list(expr.elements)
        flat = []
        for el in elements:
            if isinstance(el, F.UnaryOp) and el.op == "*":
                flat.extend(el.operand.elements)
                continue
            flat.append(el)
        n = len(flat)
        cap = max(n, self._list_caps.get(id(expr), n))
        if self._compr_reloc:
            # The per-iteration base in place of a fixed blob: the same slot
            # arithmetic arm64's `_emit_list` emits, recomputed after every
            # element emission the way the fixed path recomputes after one.
            res_offset, slots = self._compr_reloc[-1]
            size = 8 * (1 + cap)
            array_off = self._reserve_blob(slots * size,
                                           "comprehension element array")
            self._materialised[id(expr)] = (array_off, size)
            self._emit_relocated_blob_base(res_offset, array_off, size)
            self._emit_mov_imm(Reg.R10, n)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
            for i, el in enumerate(flat):
                self._emit_expr(el)
                self._emit_relocated_blob_base(res_offset, array_off, size)
                self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * (i + 1), Reg.RAX))
            self._emit_relocated_blob_base(res_offset, array_off, size)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
            return
        offset = self._reserve_blob(8 * (1 + cap), "a list literal")
        self._materialised[id(expr)] = (offset, 8 * (1 + cap))
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, n)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        for i, el in enumerate(flat):
            self._emit_expr(el)
            # Recompute the base: element emission (a call, a string LEA)
            # clobbers R11.
            self._emit_blob_base(offset, Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 * (i + 1), Reg.RAX))
        self._emit_blob_base(offset, Reg.RAX)

    def _emit_list_star(self, expr) -> None:
        """List literal containing `*iterable` splats — reserve, then append.

        The x86-64 twin of arm64's `_emit_list_star`, over the same
        `M.dynamic_splat_capacity` and the same three-way element walk (a
        literal operand expands, a dynamic one is spliced, anything else is
        one element), so one source reserves the same blob and produces the
        same list on both machines.

        The result blob is built by APPENDING rather than by storing into
        pre-counted slots, which is what a run-time length forces: `*xs` has
        no compile-time count, so the count field starts at 0 and
        `_compr_append_elem` increments it once per element. That is the
        comprehension's own construction (`_emit_comprehension`), and it is why
        the capacity is a reservation rather than a length.

        `_list_caps` is honoured here as it is on the non-splat path: `xs =
        [*a]` followed by `xs.append(v)` needs room the splice cap does not
        promise, and `_scan_list_caps`'s number of append SITES is the bound.
        """
        cap = M.dynamic_splat_capacity(expr.elements,
                                       M.literal_splat_operand_is_static)
        cap = max(cap, self._list_caps.get(id(expr), 0))
        offset = self._reserve_blob(8 * (1 + cap), "list unpack")
        self._materialised[id(expr)] = (offset, 8 * (1 + cap))
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, 0)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))

        for el in (expr.elements or []):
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

        self._emit_blob_base(offset, Reg.RAX)

    def _emit_star_splice(self, res_offset: int, cap: int,
                          is_dict: bool = False) -> None:
        """RAX = source blob; append every element into the result.

        `is_dict` is `M.walk_stride`'s question about the SOURCE and it decides
        the element address below, for the reason `_emit_compr_gen` asks the same
        question about a comprehension's iterable: a splice binds ONE thing per
        COUNT, and a dict's COUNT is a PAIR, so `[*d]` at the element stride read
        `k0, v0, k1` and built a list of keys and values — `[10, 1, 20]` where
        CPython builds `[10, 20, 30]`, exit 0. The default is `False` so a caller
        with no opinion gets the list stride, which is what every non-dict
        source wants.

        The x86-64 twin of arm64's `_emit_star_splice`, and the register
        choice is the whole difficulty. The loop has to carry a source base,
        the source's count and an index across `_compr_append_elem`, and that
        append speaks for R11 (the result blob), R10 (its count), RDI (the
        element address), R8 (its capacity flag) and RAX (the element). Every
        caller-saved register is therefore spoken for, and the callee-saved
        ones hold this function's own locals — arm64 has X10-X13 free because
        its local file stops at X9, and x86-64's has no such gap.

        So the state goes on the STACK, as pushed slots, which is what
        `_compr_append_elem` itself does with the element it is appending.
        Two slots, pushed once around the whole loop and released after it, so
        nesting (`[*a, *[*b]]`, and a comprehension inside a spliced operand)
        costs a deeper push rather than a colliding name — the alternative,
        a named frame slot per nesting depth, is what `_emit_compr_gen` needs
        because its loop body emits ARBITRARY expressions, and a push/pair
        here is strictly simpler where it does not.

        The exit test is `setae` + `jne`, and the reason it is that pair and
        not a `je` on the inverted flag is arm64's own bug: this loop branched
        to `done` when the flag was CLEAR, which is exactly when it should
        have run, so `[*xs]` built an EMPTY list, exited 0, and `len` of the
        result was 0. `_emit_compr_gen`'s test is the one to copy, down to the
        `_emit_jcc_bool` that re-establishes flags from the SETcc result.
        """
        self._push_slot(Reg.RAX)              # the source blob base
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # its count
        self._push_slot(Reg.R10)               # count
        self._emit_mov_imm(Reg.R10, 0)        # i = 0
        self._push_slot(Reg.R10)               # index

        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop = f"{fn}_spl{wid}"
        done = f"{fn}_spd{wid}"
        self.asm.label(loop)
        # Three live slots: [rsp+0] the index, [rsp+16] the count, [rsp+32]
        # the base. Re-loaded every iteration rather than held in registers,
        # because the append below overwrites every register there is.
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))       # i
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 16))      # count
        self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R10))
        # R8, not R11: R11 holds the blob base and the element address below
        # is relative to it.
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, done)
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 32))      # base
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))       # i
        self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                             header=M.BLOB_HEADER_BYTES,
                             scale=M.walk_shift(is_dict))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))
        self._compr_append_elem(res_offset, cap)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.R10))
        self._emit_jmp(loop)
        self.asm.label(done)
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, 3 * _SLOT))

    def _emit_len(self, e) -> None:
        """`len(x)` — a blob's count field, or a string's `strlen`.

        A builtin, intercepted here for the same reason `range` is. Left to the
        extern path it became a call to a symbol `len` that libSystem does not
        define, so the image built and then aborted in the loader with
        "Symbol not found: _len" — the same defect the arm64 backend had.

        TWO lowerings, chosen by `model.len_operand_lowering` on the operand's
        kind, and the choice is the model's so the two architectures cannot
        make it differently:

          BLOB   a list is `[count][elements]` and a list value IS its blob
                 address in RAX, so this is one load from offset 0 (the same
                 read the comprehension generator already does for its own
                 count).

          STRING a string is a bare `char *` to NUL-terminated bytes, so its
                 length is not a field but a COMPUTATION: `strlen` is the
                 length of a NUL-terminated `char *` by definition. Same libc
                 call `endswith`, `count` and `f.write(s)` already make here.

        The string half used to be a refusal, and the refusal was narrower than
        the bug: it fired on a SYNTACTIC `StringLiteral` and on an identity
        type-constructor, and for every other shape it fell through to the
        count-field load — which for a `char *` reads the first eight
        CHARACTERS. Measured on this backend and on arm64, `len(m)` where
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
        backend and on arm64, all of it building and running with exit 0:
        `len("héllo")` answered 6 where CPython says 5, `len("日本")` answered
        6 where CPython says 2, and `len("a\U0001F600b")` answered 6 where
        CPython says 3.  Two answers and neither is a machine operation: a
        literal's text is known HERE, so the character count is a folded
        immediate, and an operand whose bytes the build cannot see is refused
        by name rather than given the byte count — the whole of the TEXT
        ENCODING block in `model.py`, asked from both backends so the two
        cannot answer differently about one source file.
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
        # by name, ahead of both. arm64's twin carries the same guard.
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
                # `movabs` rather than `mov imm32`: the fold is a character
                # count and this is the emitter that spells large immediates
                # the long way (`encode_mov_r64_imm32` sign-extends its 32
                # bits), and a length that can be four billion is not one to
                # truncate on the way to an immediate.
                self.asm.emit(encode_movabs_r64(
                    Reg.RAX, int(folded) & 0xFFFFFFFFFFFFFFFF))
                return
            self._emit_expr(operand)          # RAX = the char *
            # RDI, not RAX: an expression leaves its value in RAX and the first
            # ARGUMENT register is RDI. The same note as in `_emit_str_affix`,
            # and the same consequence — strlen dereferences whatever RDI held,
            # so omitting the move is a fault inside libc rather than a wrong
            # answer. Measured: with it omitted, `len(m)` for `m = "hello"`
            # segfaulted on x86-64 while arm64 returned 5, and
            # `len("  hi".lstrip())` returned 4 instead of 2.
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
            return
        if how == M.LEN_FROM_TEMPLATE_LIST_FIELD:
            # A Template FIELD TUPLE counts off the runtime `MojoList`'s own
            # `len` field — offset 8, not the blob's offset 0: offset 0 is
            # the element array's ADDRESS, and reading it as a count would
            # answer with a heap address. arm64's twin makes the same load.
            self._emit_expr(operand)          # RAX = the MojoList *
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX, 8))
            return
        self._emit_expr(operand)
        # RAX holds the blob address; the count is its first 8 bytes.
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX, 0))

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
                self._emit_mov_imm(Reg.RAX, fold)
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
            self._emit_mov_imm(Reg.RAX, fold)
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

        Three sources, and `_string_vars` WINS where they disagree: it is
        flow-sensitive and tracks what the emission of this very function has
        bound so far, so it is strictly better informed than the
        whole-function `ValueKinds`, which is what covers the shapes
        `_note_binding` does not see (a parameter's annotation, a function's
        return type, a subscript's element kind). A `comptime` binding is the
        third source: `ValueKinds` never scans a `comptime NAME = …` statement,
        so a folded binding reached this as an unclassified read — and a STRING
        one, which `_emit_comptime_read` materializes as the interned literal,
        was then emitted as an INTEGER, differently on each architecture. The
        binding is a compile-time constant the emission already holds, so what
        it holds is known rather than guessed; `model.comptime_val_kind` is the
        one reader of it.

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
        # A Mojo-source t-string is the language's rendered TString TEXT (a
        # string), not a PEP 750 Template. The source decides; a Python-source
        # t-string keeps TEMPLATE_KIND (from the model / template field reads).
        if isinstance(expr, F.TstringLiteral) and not self.python_source:
            return M.STR_KIND
        # A Template's `strings[i]` and `.expression` are `char *` words; asked
        # first, because the shapes are Template-rooted and no name table holds
        # them (`_template_field_kind`), exactly as arm64's twin does.
        tkind = self._template_field_kind(expr)
        if tkind is not None:
            return tkind
        if M.key_is_text(expr):
            return M.STR_KIND
        if isinstance(expr, F.CallExpr) \
                and isinstance(expr.func, F.IdentExpr) \
                and expr.func.name in ("str", "repr", "String") \
                and len(expr.args) == 1 and not expr.kwargs \
                and self._expr_str_kind(expr.args[0]) in (
                    M.TEMPLATE_KIND, M.FLOAT_KIND):
            # arm64's twin arm: `String(t)` over a Template and `str(x)` over
            # a float yield the repr helper's `char *`, so their flow kind is
            # text; without it the operand's TEMPLATE_KIND / FLOAT_KIND
            # reaches printf's `%s` scrutiny and
            # the call is refused before the intercept can lower it.
            return M.STR_KIND
        # A name bound to a `.conversion` read holds that read's text:
        # it classifies as a string (so `%s`, `print` and a string `==`
        # take it), and `_is_template_conversion_value` is what still
        # refuses the None-sensitive questions for it. Asked here, ahead
        # of every other name table, because `_note_binding` clears the
        # string mark for a MemberExpr RHS — without this arm `c` bound
        # from a conversion would classify as an integer and `%s` of it
        # would be refused as a number wrapping an address. arm64's twin
        # carries the same arm.
        if isinstance(expr, F.IdentExpr) \
                and expr.name in self._conversion_vars:
            return M.STR_KIND
        # A name bound by `for <name> in <Template>` holds one of the
        # Template's PARTS per iteration — a literal chunk or an
        # Interpolation, told apart only by the runtime's registries — so
        # it classifies as `TEMPLATE_PART_KIND`, and `print` routes it
        # through the runtime's word spelling. Asked beside the conversion
        # mark and ahead of every other name table, for the same reason:
        # the mark is the only evidence the word came from a Template's
        # iteration, and without this arm the name would fall to the
        # "a word is an integer" default and print its address. arm64's
        # twin carries the same arm.
        if isinstance(expr, F.IdentExpr) \
                and expr.name in self._template_part_vars:
            return M.TEMPLATE_PART_KIND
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

        The same rule as the arm64 backend's, so the two architectures cannot
        disagree about which receivers are descriptors: `_fd_vars`, a name bound
        from `open` in an earlier statement of this function and its aliases.

        A frame slot is not covered (proving a field holds a descriptor is
        cross-field flow).

        **A CALL RESULT is covered, and the note that said it was not was
        WRONG about the consequence.** It read "`open(p, "w").write(s)` refuses,
        because a method on a call result is not a value receiver on this path at
        all" — it did not refuse. `_is_value_receiver` answered False, the method
        arm was never taken, and the chain reached the extern path as a call to
        the C library's `write(2)` on whatever the argument registers held:
        measured on both architectures the program built, exited 0, printed its
        next line and **wrote nothing**. `_is_value_receiver` now answers True
        for a `CallExpr` (its own docstring has the measurement), so the method
        call reaches here at all, and `model.is_open_call` is what makes this arm
        fire rather than refuse. arm64's copy carries the same arm."""
        if isinstance(expr, F.CallExpr):
            return M.is_open_call(expr)
        if isinstance(expr, F.IdentExpr):
            return expr.name in self._fd_vars
        if isinstance(expr, F.MemberExpr):
            key = _member_slot_key(expr)
            return key is not None and key in self._fd_vars
        return False

    def _print_call(self, args: list):
        """The PARTS of a `print` of `args` — the model's shared loop.

        TWO LINES OF DELEGATION, and `model.print_arg_parts` is where the
        decision and every reason for it live: which operand is a fragment
        and which is a value, that a `bool` is `True`/`False` rather than
        the word's own `1`/`0`, that `None` is the four characters rather
        than a `0`, that a `bytes` literal is CPython's `repr()` of it,
        and that a container is a LOOP — its plan made there, once, by
        `model.container_print_plan`, with the refusals for the shapes it
        does not render. The part the loop answers is a
        `model.ContainerPrintOperand`, and `_emit_print` renders it.

        The four facts only an emitter has are passed as hooks: this
        backend's flow-sensitive `_expr_str_kind`, its own signedness for
        `_ttype`, and the two container facts `ValueKinds` does not carry —
        the SHAPE (a list, a tuple, a set and a dict are one kind; the
        brackets are the tables' fact) and a dict name's initializer
        literal (the pairs the binding wrote). `dict_key_kind` is the
        for-walk's own reader, asked of the same name so the two cannot
        disagree about a key. arm64's copy is the same call with the
        arm64 word, so the two machines cannot refuse one `print`
        differently."""
        return M.print_arg_parts(
            args,
            no_value_callee=self._vkinds.no_value_callee_of,
            kind_of=self._expr_str_kind,
            is_signed=lambda a: cmp_signed(self._ttype(a)),
            is_bool=self._print_operand_is_bool,
            is_none=self._vkinds.is_none_value,
            maybe_none=self._print_operand_may_be_none,
            is_bytes=self._vkinds.is_bytes_value,
            container_shape=self._print_container_shape,
            dict_init_of=self._print_dict_init,
            dict_key_kind=lambda e: self._vkinds.dict_key_kind(e),
            backend="x86-64")

    def _print_container_shape(self, e):
        """The container's bracket SHAPE — the one fact its kind does not
        carry.

        A list, a tuple, a set and a dict all classify as a `LIST_PREFIX`
        blob (`model.container_shape_refusal`'s opening), and CPython writes
        different brackets for each, so the shape is read from the SOURCE:
        the literal's own AST for the four inline spellings, the name tables
        for a name — mutually exclusive marks, in the precedence a name is
        one shape (`_dict_vars` then `_set_vars` then `_tuple_vars` then
        `_blob_vars`, the last holding every list a binding named) — and the
        module slot's initializer for a global this function does not bind.
        None is the plan's shape refusal: a call result and a blob `+` spell
        none of the four, and guessing is the mistake the refusal exists for.
        arm64's copy is the same method over the same tables."""
        if isinstance(e, F.ListExpr):
            return "list"
        if isinstance(e, F.TupleExpr):
            return "tuple"
        if isinstance(e, F.SetExpr):
            return "set"
        if isinstance(e, F.DictExpr):
            return "dict"
        if isinstance(e, F.Comprehension):
            # A list comprehension is a list; a dict comprehension's pairs
            # are built at run time, and the plan refuses it on the kind
            # evidence (`model.dict_comprehension_print_refusal`) — the
            # shape is answered honestly either way.
            return "dict" if getattr(e, "kind", "list") == "dict" else "list"
        if isinstance(e, F.IdentExpr):
            name = e.name
            if name in self._dict_vars:
                return "dict"
            if name in self._set_vars:
                return "set"
            if name in self._tuple_vars:
                return "tuple"
            if name in self._blob_vars:
                return "list"
            got = M.global_slot_container_init(name)
            if got is not None:
                return got[0]
        return None

    def _print_dict_init(self, e):
        """The dict LITERAL a `print` operand bound, or None.

        The initializer the pairs were WRITTEN from — the evidence the plan
        reads its keys and values from (`model.container_print_plan`'s
        dict arm). A literal is its own initializer; a name answers from
        `ValueKinds.dict_inits`, which the tombstone rule keeps to a name
        every binding of whose binding is that one literal, and from the
        module slot's initializer for a global the function does not bind.
        None is the plan's kind-chain fallback for a name (keys off
        `dict_key_kind`, values off the kind), and the refusal when even
        those do not state a scalar."""
        if isinstance(e, F.DictExpr):
            return e
        if isinstance(e, F.IdentExpr):
            node = self._vkinds.dict_inits().get(e.name)
            if node is not None:
                return node
            got = M.global_slot_container_init(e.name)
            if got is not None and got[0] == "dict":
                return got[1]
        return None

    def _print_operand_may_be_none(self, e) -> bool:
        """Whether `e` calls a function that may return None, where the print
        can tell: another unit's only if it answers text otherwise."""
        name = (M._flat_callee(e) or "") if isinstance(e, F.CallExpr) else ""
        fn = self._functions.get(name)
        if fn is None:
            return bool(name) and self._imported_answers(name)[2]
        return M.function_may_return_none(fn)

    def _print_operand_is_bool(self, e) -> bool:
        """Whether `print` must render `e` as `True`/`False`.

        `model.bool_valued_shape` covers the three shapes that are bools
        whatever any declaration says (a literal, a comparison, a `not`), and
        `ValueKinds.is_bool_value` covers a NAME a signature or a statement of
        this function declared `Bool`. Two shapes are left, and both need the
        EMITTER's tables rather than the model's — which is why they are here
        and not in `is_bool_value`: a CALL's declared return type
        (`self._functions`, which holds the flat names `formal/build.py` lifted
        methods to) and a FIELD's declared type (`self._frame_candidates` and
        `self._structs`, the same tables `_declared_kind_for` reads).

        The two backends' copies of this are the same method with the same three
        lines, which is the point: they read the same shared readers with the
        same vocabularies, so a `Bool` this path renders as `True` on arm64 is a
        `Bool` it renders as `True` on x86-64."""
        if M.bool_valued_shape(e):
            return True
        arms = M.selected_operands(e)
        if arms is not None:
            return all(self._print_operand_is_bool(a) for a in arms)
        if isinstance(e, F.IdentExpr):
            return bool(self._vkinds.is_bool_value(e))
        if isinstance(e, F.CallExpr):
            return bool(self._callee_is_bool(M._flat_callee(e) or "",
                                             frozenset()))
        if isinstance(e, F.MemberExpr):
            cands = M.member_base_structs(e, None, self._frame_candidates,
                                          self._image_returns_frame)
            if not cands:
                return False
            return M.frame_slot_field_is_bool(cands, e.member,
                                             BOOL_TYPE_NAMES)
        return False

    def _refuse_frame_order_operand(self, op: str, operand) -> None:
        """Raise if `operand` is a bare name this function holds as a FRAME.

        The ORDERING sibling of `_refuse_frame_container_operand`, asked from
        the same table for the same reason: `x < y` on two multi-field structs
        reached the flag-setting compare of two ADDRESSES, so which way it
        branched was decided by where the allocator put the two objects —
        measured on both architectures, `lt=1 gt=0 le=1 ge=0` for two objects
        holding EQUAL field values. `model.frame_order_operand_refusal` is the
        shared text; x86-64 needs it at ONE site where arm64 needs two, because
        a comparison in a CONDITION goes through `_emit_truthy_word` and so
        through `_emit_binop` on this backend while arm64 has a flags fast path
        that bypasses it. The two ask the same question either way.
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

    def _printf_arg_is_text(self, arg):
        """True / evidence / None: does this `printf` vararg hold text.

        Delegation, like `_refuse_printf_text_conversion` below:
        `model.printf_arg_text_evidence` is the decision and arm64's copy of
        this method is the same three lines, so the two architectures cannot
        disagree about which arguments a `%s` conversion may be handed.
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
        disagree with which operand is the model's, so arm64's copy of this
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

    def _refuse_word_position_kind_mismatch(self, name, e) -> None:
        """Raise when an argument's kind contradicts the callee's OWN annotation.

        Delegation, and nothing else: the callee's declared parameters, the
        receiver that is dropped rather than counted (`method_function_name`
        lifts `Box.put` to one flat name and its `params` still carry `self`),
        the evidence and the words are all
        `model.call_argument_kind_refusal`, shared with arm64. The RECEIVER is
        the reason it is not a bare copy of the arm64 body: a method call's
        `args` do not include the receiver while the lifted method's `params`
        do, and a misalignment there would compare an argument against the
        wrong parameter — which can refuse a correct program. A no-op for a
        callee this image does not declare, and for every argument position the
        callee's parameter list cannot be lined up with.
        """
        callee = M.callee_declaration(
            self._functions, self._dylib_by_name, self._dylib_by_module,
            self._dylib_forwarded, self._import_aliases, self._extern_decls,
            name)
        if callee is None:
            return
        params = list(getattr(callee, "params", None) or [])
        if params and params[0][0] == "self" \
                and isinstance(e.func, F.MemberExpr):
            params = params[1:]
        if not params:
            return
        reason = M.call_argument_kind_refusal(
            name, list(e.args or ()), [p[1] for p in params],
            self._printf_arg_conversion_class, TYPE_NAMES,
            float_names=FLOAT_TYPE_NAMES)
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_foreign_bytes_into_text_parameter(self, name, e) -> None:
        """Raise when KERNEL BYTES are passed into a parameter the callee `len`s.

        Delegation, and the same words arm64 reads:
        `model.foreign_bytes_into_text_parameter_refusal` is the whole of the
        rule, and the input it needs is the callee's BODY rather than its
        declaration — a `String` parameter is the honest type, so only what the
        body does with it says whether a byte count would be a wrong answer.
        The parameters it is measured at are the TRANSITIVE set
        (`model.text_measured_parameters`), so `def f(s): return g(s)` is the
        same call one hop out. A no-op for a callee this image does not declare.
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

        Delegation, and the same words arm64 reads: `func_kind` reads a
        callee's DECLARED return type first, so `def f() -> Int: return h()`
        looks like an integer producer to every consumer of the call and is
        holding a bit pattern — measured on both architectures as 3.9 printed
        as a decimal. **The annotation is the only evidence**, so an
        unannotated `return h()` claims nothing, and
        `model.return_annotation_kind_refusal` is where the rule is written.
        """
        fn = self._cur_fn
        ann = getattr(fn, "return_type", None)
        if not ann:
            return
        reason = M.return_annotation_kind_refusal(
            fn.name, ann, value, self._printf_arg_conversion_class, TYPE_NAMES,
            float_names=FLOAT_TYPE_NAMES)
        if reason is not None:
            raise CodegenError(reason)

    def _refuse_unusable_printf_format(self, name, e) -> None:
        """Raise when `e`'s FORMAT cannot be used, for any of its reasons.

        Delegation, and nothing else: the callee sets, the format-argument
        index, the conversion scan, the three-way narrowing and the messages are
        all `model.printf_format_refusal`, so this method cannot come to disagree
        with arm64's about what a format string means. The DECODED format is
        what is handed over, because that is what `_intern_string` builds and
        therefore what the call will see — a `%` can arrive from an escape.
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

    def _print_kwargs(self, e):
        """`print`'s `sep=` / `end=` / `file=` / `flush=`, as (sep, end, flush).

        **Two lines of delegation**, and `M.print_kwargs`'s docstring is where
        the decision and its reasons are — including why it is ONE function and
        not one per architecture: this method was a private copy in both
        emitters until 2026-10-03, differing only in the backend word three
        messages quote. `flush=` is answered there too."""
        return M.print_kwargs(e, "x86_64")

    def _emit_print(self, e) -> None:
        """`print(...)` — a real call to the C library's `printf`.

        Not a stub and not a dropped call: the format string is built here out
        of what each operand statically is and the operands are passed as
        printf's varargs, so what lands on stdout is what the source says. Left
        to the extern path this was a call to a symbol `print`, which no C
        library defines: the image built and then aborted in the loader.

        `print()` with no arguments still prints a blank line, and the call's
        value is `None` — the format has no conversions, so printf reads no
        varargs and the register state afterwards is irrelevant.

        **`flush=True` IS A REAL `fflush` AND NOT A DROPPED KEYWORD**, after the
        `printf` — arm64's twin, from the same `M.print_kwargs`, so the two
        machines cannot disagree about whether a keyword is honoured.

        **A container argument takes the STREAM instead**, on the same
        branch as arm64: the test is the model's PARTS (which already
        carry the plan and every refusal), not a second reading of the
        source. The old path is byte-identical below — the parts
        projected onto one format string through the same
        `M.print_format`, the same call and the same float
        reservation."""
        sep, end, flush = self._print_kwargs(e)
        parts = self._print_call(list(e.args))
        if any(p[0] == "container" for p in parts):
            self._emit_print_stream(parts, sep, end, flush)
            return
        frags, operands = [], []
        for part in parts:
            tag = part[0]
            if tag == "text":
                frags.append(part[1])
            elif tag == "value":
                frags.append(part[1])
                operands.append(part[2])
            else:  # "float" — a container part took the stream above
                frags.append("%s")
                operands.append(part[1])
        fmt = M.print_format(frags, sep, end)
        n_floats = sum(1 for o in operands if isinstance(o, M.FloatPrintOperand))
        if n_floats:
            self.asm.emit(encode_sub_r64_imm32(Reg.RSP, 64 * n_floats))
        self._emit_call(_call("printf", [F.StringLiteral(fmt)] + operands))
        if flush:
            self._emit_call(_call("fflush", [F.IntLiteral(0)]))
        if n_floats:
            self.asm.emit(encode_add_r64_imm32(Reg.RSP, 64 * n_floats))

    # ── `print` of a container: the stream (the x86-64 half) ───────────
    #
    # The model made the DECISION — `print_arg_parts`'s container arm, the
    # plan tree and every refusal in `container_print_plan` — and this
    # section is the SysV machine half: one loop per container nesting,
    # one `printf` per element, the brackets and separators the plan's
    # leaf says the walk must write. R11 is the blob base, R10 the count,
    # RAX the index and R8 the loop flag, the `_emit_for_list` register
    # pattern; the state lives in the frame (`_ppb{d}`/`_ppi{d}`) and is
    # reloaded after every call, because `printf` is a call.

    def _emit_print_stream(self, parts, sep, end, flush) -> None:
        """A `print` with at least one container part, rendered part by
        part — arm64's stream on SysV registers.

        Text folds: a fragment and a separator are format TEXT, and
        pending text rides along in the next `printf`'s format rather
        than getting a call of its own — flushed as a text-only `printf`
        the moment a value, a float or a container needs the stream, and
        again at the line's end with the `end` text. (The brackets are the
        loop's own: `_emit_print_container` writes them, at every depth.) The `sep`/`end`
        rule is `M.print_format`'s, asked the same way and escaped by the
        same `M.print_literal` the old path runs on them.

        The float-repr block is reserved ONCE for the whole stream,
        before it: everything the stream does in between pushes and pops
        strictly below this RSP and returns to it, so a buffer's address
        is a fixed `64 * index` offset from it at every float. There is
        no `16 * (1 + position)` term: that is `_emit_call`'s argument
        spill, and this path calls `printf` by hand rather than through
        it.
        """
        a = self.asm
        sep_esc = M.print_literal(sep) if sep else ""
        end_esc = M.print_literal(end) if end else ""
        n_floats = sum(1 for p in parts if p[0] == "float")
        if n_floats:
            a.emit(encode_sub_r64_imm32(Reg.RSP, 64 * n_floats))
        pending = ""
        for i, part in enumerate(parts):
            if i and sep:
                pending += sep_esc
            tag = part[0]
            if tag == "text":
                pending += part[1]
            elif tag == "value":
                if pending:
                    self._emit_print_printf(pending)
                    pending = ""
                self._emit_expr(part[2])
                self._emit_print_printf_value(part[1])
            elif tag == "float":
                if pending:
                    self._emit_print_printf(pending)
                    pending = ""
                op = part[1]
                self._emit_expr(op.expr)
                a.emit(encode_lea_r64_rm64(Reg.RSI, Reg.RSP, 64 * op.index))
                a.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
                self._float_repr_used = True
                a.emit(encode_call_rel32(0))
                a.emit_label_rel32(M.FLOAT_REPR_SYMBOL, here_offset=-4)
                # The helper answers with the buffer's address in RAX; that
                # address is the `%s`'s vararg, moved to RSI before the
                # format takes RDI.
                a.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))
                self._emit_print_printf_value("%s", value_reg=Reg.RSI)
            else:  # "container"
                if pending:
                    self._emit_print_printf(pending)
                    pending = ""
                op = part[1]
                # Container ctx for the operand alone, the `_emit_for_list`
                # way: a `+` in it means list concat rather than pointer add.
                self._container_ctx += 1
                try:
                    self._emit_expr(op.expr)
                finally:
                    self._container_ctx -= 1
                self._store_var("_ppb0", Reg.RAX)
                self._emit_mov_imm(Reg.RAX, 0)
                self._store_var("_ppi0", Reg.RAX)
                self._emit_print_container(op.plan, 0)
        pending += end_esc
        if pending:
            self._emit_print_printf(pending)
        if n_floats:
            a.emit(encode_add_r64_imm32(Reg.RSP, 64 * n_floats))
        if flush:
            self._emit_call(_call("fflush", [F.IntLiteral(0)]))

    def _emit_print_printf(self, fmt) -> None:
        """A TEXT-ONLY `printf` of `fmt` — the stream's fragment flush.

        `fmt` is already through `print_literal_text` (a part's escaped
        text, an escaped `sep`/`end`, or one of the stream's own
        constants — a bracket, a `,`), so the `F.StringLiteral` wrap is
        the DECODE ROUND TRIP rather than a re-escape: `_intern_string`
        decodes, and the doubled `%` and `\\` come back to the single
        ones, the same two-pass order the old path's synthesized format
        takes. A plain string would be taken at face value there and
        the doubling would land in the table un-decoded. SysV passes the
        first integer argument in RDI and the vector-register count in
        AL, so the format lands there and `mov rax, 0` closes the call
        — the same two instructions `_emit_call_exit` spells for a
        one-argument vararg callee.
        """
        a = self.asm
        a.emit(encode_lea_r64_rip(Reg.RDI, 0))
        a.emit_label_rip(self._intern_string(F.StringLiteral(fmt)),
                         here_offset=-4)
        a.emit(encode_mov_r64_imm32(Reg.RAX, 0))
        self._emit_extern_call("printf")

    def _emit_print_printf_value(self, fmt, value_reg=None) -> None:
        """A `printf` of `fmt` with ONE vararg, the word in `value_reg`.

        The value register defaults to the value itself (RAX, this
        backend's value register); the bool leaf and the float pass
        theirs explicitly. The move PRECEDES the format load for the
        same reason as on arm64 — the format takes RDI after it — and
        `mov rax, 0` (AL = 0 vector registers) is the SysV varargs
        convention, spelled here beside the one argument it covers.
        """
        if value_reg is None:
            value_reg = Reg.RAX
        a = self.asm
        if value_reg != Reg.RSI:
            a.emit(encode_mov_r64_r64(Reg.RSI, value_reg))
        a.emit(encode_lea_r64_rip(Reg.RDI, 0))
        a.emit_label_rip(self._intern_string(F.StringLiteral(fmt)),
                         here_offset=-4)
        a.emit(encode_mov_r64_imm32(Reg.RAX, 0))
        self._emit_extern_call("printf")

    def _emit_print_container(self, plan, d) -> None:
        """The loop of ONE container at depth `d`, the plan's one nest —
        arm64's loop on the `_emit_for_list` register pattern.

        R11 is the base, R10 the count and RAX the index, and every one
        of them is caller-saved, because the body's own `printf`s clobber
        them all: the state lives in the frame (`_ppb{d}`/`_ppi{d}`) and
        is reloaded after each, and the element address is computed fresh
        each pass by `_emit_elem_addr` — the same shift-and-adds the
        for-walk uses, so the two walks of one blob cannot disagree about
        an element's address. The count test is the for-walk's: `setae`
        over the index and the count, a branch on the flag. The
        separator is the stream's own `sep`, written before every
        element EXCEPT the first — CPython's rule, asked at run time off
        the index because the count is a run-time fact. A dict's pair is
        16 bytes (`scale=4`), the key at its head and the value at `+8`,
        and the pair address is recomputed after the key's `printf` for
        the reason the state is: that call moved the base. A
        one-element tuple's trailing comma is a run-time `count == 1`
        after the loop — the shape CPython spells, and the count the
        source does not state.

        The opening and closing brackets ARE here — one text `printf`
        before the loop and one after it (after the tuple's trailing
        comma) — rather than in the stream: the stream writes only the
        TOP-LEVEL container's siblings, and a NESTED loop is emitted from
        the leaf, where the stream is not, so the bracket that belongs to
        a nest has to come out of the loop that owns it. A loop and its
        brackets in one method cannot drift apart the way two emitters of
        one bracket would.
        """
        _tag, shape, _ob, _cb, key_plan, elem_plan = plan
        self._print_loop_counter += 1
        pid = self._print_loop_counter
        fn = self.func_name
        start_label = f"{fn}_pl{pid}_{d}_start"
        nosep_label = f"{fn}_pl{pid}_{d}_nosep"
        step_label = f"{fn}_pl{pid}_{d}_step"
        done_label = f"{fn}_pl{pid}_{d}_done"
        comma_label = f"{fn}_pl{pid}_{d}_comma"
        pb, pi = f"_ppb{d}", f"_ppi{d}"
        a = self.asm
        self._emit_print_printf(_ob)
        a.label(start_label)
        self._load_var(pb, Reg.R11)
        a.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
        self._load_var(pi, Reg.RAX)
        a.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, done_label)
        a.emit(encode_cmp_r64_imm32(Reg.RAX, 0))
        self._emit_jcc(COND_E, nosep_label)
        self._emit_print_printf(M.CONTAINER_ELEM_SEP)
        self._load_var(pb, Reg.R11)
        self._load_var(pi, Reg.RAX)
        a.label(nosep_label)
        if shape == "dict":
            self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                                 header=M.BLOB_HEADER_BYTES, scale=4)
            a.emit(encode_mov_r64_rm64(Reg.R9, Reg.RDI, 0))
            # `conv + ": "` — the pair's own separator, part of the KEY's
            # format rather than a third `printf`: CPython writes `k: v`
            # as one unit and the plan's key leaf is the uniform one.
            self._emit_print_leaf(key_plan, Reg.R9, d, pid,
                                  slot="k", conv_suffix=": ")
            self._load_var(pb, Reg.R11)
            self._load_var(pi, Reg.RAX)
            self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                                 header=M.BLOB_HEADER_BYTES, scale=4)
            a.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 8))
            self._emit_print_leaf(elem_plan, Reg.RAX, d, pid, slot="v")
        else:
            self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                                 header=M.BLOB_HEADER_BYTES, scale=3)
            a.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))
            self._emit_print_leaf(elem_plan, Reg.RAX, d, pid, slot="e")
        a.label(step_label)
        self._load_var(pi, Reg.RAX)
        a.emit(encode_add_r64_imm8(Reg.RAX, 1))
        self._store_var(pi, Reg.RAX)
        self._emit_jmp(start_label)
        a.label(done_label)
        if shape == "tuple":
            self._load_var(pb, Reg.R11)
            a.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R11, 0))
            a.emit(encode_cmp_r64_imm32(Reg.RAX, 1))
            self._emit_jcc(COND_NE, comma_label)
            self._emit_print_printf(",")
        a.label(comma_label)
        self._emit_print_printf(_cb)

    def _emit_print_leaf(self, leaf, value_reg, d, pid, slot="e",
                         conv_suffix="") -> None:
        """The element or pair half at depth `d`, the word in `value_reg`.

        Three answers, and the plan's leaf tuple is all three: an int (or
        the dict half's) word is one conversion, a bool's word is a SELECT
        over the two texts rather than a number — a branch over the two
        interned addresses, the same choice a conditional expression
        makes in a vararg elsewhere — and a nested container's word is a
        POINTER to the next depth's blob: it is stored to that depth's
        temps, its index zeroed, and the loop recursed, so the nesting's
        brackets, separators and trailing comma are the plan's inner
        nest rather than a second loop this section invents. The bool
        branch's labels carry the `slot` because a dict's key and value
        leaves sit in one loop body and two bool halves of it would
        otherwise name the same label twice.
        """
        a = self.asm
        tag = leaf[0]
        conv, is_bool = None, False
        if tag == "leaf":
            _t, conv, is_bool = leaf
        if is_bool:
            fn = self.func_name
            false_label = f"{fn}_pl{pid}_{d}_{slot}_false"
            sel_label = f"{fn}_pl{pid}_{d}_{slot}_sel"
            a.emit(encode_cmp_r64_imm32(value_reg, 0))
            a.emit(encode_lea_r64_rip(Reg.RSI, 0))
            a.emit_label_rip(self._intern_string(
                F.StringLiteral(M.BOOL_TRUE_TEXT)), here_offset=-4)
            self._emit_jcc(COND_E, false_label)
            self._emit_jmp(sel_label)
            a.label(false_label)
            a.emit(encode_lea_r64_rip(Reg.RSI, 0))
            a.emit_label_rip(self._intern_string(
                F.StringLiteral(M.BOOL_FALSE_TEXT)), here_offset=-4)
            a.label(sel_label)
            value_reg = Reg.RSI
        if tag == "leaf":
            self._emit_print_printf_value(conv + conv_suffix, value_reg)
            return
        # "cont": the word is the next depth's blob.
        if value_reg != Reg.RAX:
            a.emit(encode_mov_r64_r64(Reg.RAX, value_reg))
        self._store_var(f"_ppb{d + 1}", Reg.RAX)
        self._emit_mov_imm(Reg.RAX, 0)
        self._store_var(f"_ppi{d + 1}", Reg.RAX)
        self._emit_print_container(leaf, d + 1)

    # ── `print` of a float: the x86-64 half ──────────────────────────

    def _emit_float_print_operand(self, fp) -> None:
        """The `FloatPrintOperand` arm: the value's bits to the helper, the
        helper's buffer back as the `%s`'s argument.

        SysV: RDI=bits, RSI=buffer; returns RAX=buffer (out).
        The buffer is the 64-byte slot in the block `_emit_print` reserved.
        What lies between it and RSP is what the call has pushed so far, the
        spilled arguments and the area for those past the sixth, which
        `_emit_call` counts. Counting it here from `position` left that area
        out, and `print` of a float and five more values printed garbage.
        """
        imm = self._outgoing_bytes + 64 * fp.index
        self._emit_expr(fp.expr)
        self.asm.emit(encode_lea_r64_rm64(Reg.RSI, Reg.RSP, imm))
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._float_repr_used = True
        self.asm.emit(encode_call_rel32(0))
        self.asm.emit_label_rel32(M.FLOAT_REPR_SYMBOL, here_offset=-4)

    def _emit_float_text_operand(self, expr) -> None:
        """`str(x)` over a double in VALUE position: the repr helper's text
        over a `malloc`ed buffer, as the call's `char *`.

        SysV: RDI=bits, RSI=buffer; returns RAX=buffer (out). arm64's twin
        strikes the same bargain and for the same reason: the print arm's
        reserved slots live for the `printf` call, and a composed string
        value outlives the expression that made it, so the buffer is
        `malloc`ed for the program's life (`STRING_BUFFER_LIFETIME`, the same
        as `_emit_str_concat`'s). The bits are spilled to a 16-byte slot
        (`_push_slot`, which keeps RSP 16-byte aligned) across the `malloc`,
        then RDI takes them back and RSI the buffer for the `bl`."""
        self._emit_expr(expr)                             # RAX = the bits
        self._push_slot(Reg.RAX)
        self._emit_mov_imm(Reg.RDI, 64)                   # malloc(64)
        self._emit_extern_call("malloc")                  # RAX = the buffer
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))   # RSI = buffer
        self._pop_slot(Reg.RDI)                           # RDI = the bits
        self._float_repr_used = True
        self.asm.emit(encode_call_rel32(0))
        self.asm.emit_label_rel32(M.FLOAT_REPR_SYMBOL, here_offset=-4)

    def _emit_guarded_print_operand(self, guarded) -> None:
        """`model.GuardedPrintOperand`: the value in RAX, or a stop."""
        self._emit_expr(guarded.expr)
        if guarded.always_none:
            self._emit_expr(F.StringLiteral(M.NONE_TEXT))
            return
        for word in ((0,) if guarded.none_text else guarded.stops):
            self._if_counter += 1
            fine = f"{self.func_name}_gp{self._if_counter}"
            self.asm.emit(encode_cmp_r64_imm32(Reg.RAX, word))
            self._record_cond_branch()
            self._emit_jcc(COND_NE, fine)
            if guarded.none_text:
                self._emit_expr(F.StringLiteral(M.NONE_TEXT))
            else:
                self._emit_stop_diagnostic(guarded.message)
                self._emit_call_exit(1)
            self.asm.label(fine)

    def _emit_template_print_operand(self, tp) -> None:
        """The `TemplatePrintOperand` arm: the struct pointer to the repr.

        SysV: RDI = the Template pointer, RAX = the helper's fresh
        `char *` answer. No buffer arithmetic like the float twin's:
        the helper allocates its answer, so there is no slot in
        `_emit_print`'s reservation to number and nothing for a second
        Template operand in the same print to collide with. arm64's
        twin calls the same symbol over the same pointer for the same
        bytes.
        """
        self._emit_expr(tp.expr)            # RAX = the Template pointer
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call(M.TSTRING_REPR_HELPER)

    def _emit_template_part_print_operand(self, tp) -> None:
        """The `TemplatePartPrintOperand` arm: the part word to its text.

        `model.print_call_spelling` made the DECISION — a Template part
        (one word `for <name> in <Template>` binds: a literal chunk or an
        Interpolation) renders through the runtime's word spelling — and
        this is the ARM half: evaluate the part word (RAX), move it to RDI
        (SysV's one argument) and call `mojo_cstr_or_int_str`
        (`M.TSTRING_PART_STR_HELPER`), so RAX comes back holding the
        `char *` the printf's `%s` reads: the chunk's bare text, or the
        Interpolation's `Interpolation(...)` repr — the runtime's registries
        tell the two apart, and they are the only thing that can. arm64's
        twin calls the same symbol over the same word for the same bytes.
        """
        self._emit_expr(tp.expr)            # RAX = the part word
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call(M.TSTRING_PART_STR_HELPER)

    def _emit_float_repr_helper(self) -> None:
        """Emit the `FLOAT_REPR_SYMBOL` helper, once, after the function bodies.
        `char *f(double_bits RDI, char *out RSI) -> RAX=out`.
        """
        from formal.x86_64 import (
            encode_push_r64, encode_pop_r64, encode_ret,
            encode_mov_r64_r64, encode_mov_r64_rm64, encode_mov_rm64_r64,
            encode_mov_r64_imm32, encode_lea_r64_rm64,
            encode_sub_r64_imm32, encode_add_r64_imm32,
            encode_shift_r64_imm8, encode_and_r64_imm32,
            encode_cmp_r64_imm32, encode_cmp_r64_r64,
            encode_jcc_rel32, encode_jmp_rel32,
            encode_neg_r64, encode_xor_r64_r64, encode_test_r64_r64,
            encode_imul_r64_r64,
            encode_movzx_r64_rm8, encode_movzx_r64_rm8_idx,
            encode_mov_rm8_r8, encode_mov_rm8_r8_idx,
            encode_movq_r64_xmm, encode_or_r64_imm32,
            encode_lea_r64_rip,
        )
        from formal.x86_64 import Reg
        RAX, RCX, RDX, RSI, RDI = (Reg.RAX, Reg.RCX, Reg.RDX, Reg.RSI, Reg.RDI)
        R8, R9, R10, R11, R12 = (Reg.R8, Reg.R9, Reg.R10, Reg.R11, Reg.R12)
        RBP = Reg.RBP
        a = self.asm
        _CC = {"jb": 0x2, "jae": 0x3, "je": 0x4, "jz": 0x4,
               "jne": 0x5, "jnz": 0x5, "ja": 0x7, "jl": 0xC,
               "jge": 0xD, "jle": 0xE, "jg": 0xF, "js": 0x8}
        def shr64(r, n): a.emit(encode_shift_r64_imm8(">>", r, n))
        def shl64(r, n): a.emit(encode_shift_r64_imm8("<<", r, n))
        def m64(d, s): a.emit(encode_mov_r64_r64(d, s))
        def mm64(r, b, o): a.emit(encode_mov_r64_rm64(r, b, o))
        def mmr64(b, o, s): a.emit(encode_mov_rm64_r64(b, o, s))
        def lea64(d, b, o): a.emit(encode_lea_r64_rm64(d, b, o))
        def si(r, v): a.emit(encode_sub_r64_imm32(r, v))
        def ai(r, v): a.emit(encode_add_r64_imm32(r, v))
        def mi(r, v): a.emit(encode_mov_r64_imm32(r, v))
        def cpi(r, v): a.emit(encode_cmp_r64_imm32(r, v))
        def cpr(x, y): a.emit(encode_cmp_r64_r64(x, y))
        def jc(c, l): a.emit(encode_jcc_rel32(_CC[c], 0)); a.emit_label_rel32(l, -4)
        def jp(l): a.emit(encode_jmp_rel32(0)); a.emit_label_rel32(l, -4)
        def t64(x, y): a.emit(encode_test_r64_r64(x, y))
        def x64(x, y): a.emit(encode_xor_r64_r64(x, y))
        def neg64(r): a.emit(encode_neg_r64(r))
        def mvz(d, b, o): a.emit(encode_movzx_r64_rm8(d, b, o))
        def mvbi(d, b, s): a.emit(encode_mov_rm8_r8_idx(d, b, s))
        def mvzbi(d, b, i): a.emit(encode_movzx_r64_rm8_idx(d, b, i))
        def mvb(d, o, s): a.emit(encode_mov_rm8_r8(d, o, s))
        def lea_rip(d, lbl):
            a.emit(encode_lea_r64_rip(d, 0))
            a.emit_label_rip(lbl, here_offset=-4)
        def subrr(d, s): a.emit(encode_sub_r64_r64(d, s))
        def addrr(d, s): a.emit(encode_mov_r64_r64(d, d))

        a.label(M.FLOAT_REPR_SYMBOL)
        # prologue
        a.emit(encode_push_r64(RBP))
        m64(RBP, Reg.RSP)
        a.emit(encode_push_r64(R12))
        si(Reg.RSP, 104)
        mmr64(RBP, -24, RDI)
        mmr64(RBP, -32, RSI)
        m64(RAX, RDI); shr64(RAX, 63)
        mmr64(RBP, -16, RAX)
        m64(R12, RAX)
        m64(RAX, RDI); m64(RCX, R12); shl64(RCX, 63)
        x64(RAX, RCX)
        mmr64(RBP, -40, RAX)
        m64(R11, RAX)
        # specials
        m64(RAX, R11); shr64(RAX, 52)
        cpi(RAX, 0x7FF)
        jc("jb", "fr_zero_or_general")
        m64(RCX, R11); m64(RDX, R11)
        shr64(RDX, 52); shl64(RDX, 52)
        x64(RCX, RDX)
        t64(RCX, RCX)
        jc("jz", "fr_inf")
        lea_rip(RSI, self._intern_string("nan"))
        jp("fr_copy")
        a.label("fr_zero_or_general")
        cpi(R11, 0)
        jc("jz", "fr_zero")
        jp("fr_general")
        a.label("fr_inf")
        t64(R12, R12)
        jc("jz", "fr_inf_pos")
        lea_rip(RSI, self._intern_string("-inf"))
        jp("fr_copy")
        a.label("fr_inf_pos")
        lea_rip(RSI, self._intern_string("inf"))
        jp("fr_copy")
        a.label("fr_zero")
        t64(R12, R12)
        jc("jz", "fr_zero_pos")
        lea_rip(RSI, self._intern_string("-0.0"))
        jp("fr_copy")
        a.label("fr_zero_pos")
        lea_rip(RSI, self._intern_string("0.0"))
        a.label("fr_copy")
        mm64(RDI, RBP, -32)
        a.label("fr_copy1")
        mvz(RAX, RSI, 0)
        mvb(RDI, 0, RAX)
        t64(RAX, RAX)
        jc("jz", "fr_ret")
        ai(RDI, 1); ai(RSI, 1)
        jp("fr_copy1")
        a.label("fr_ret")
        mm64(RAX, RBP, -32)
        ai(Reg.RSP, 104)
        a.emit(encode_pop_r64(R12))
        a.emit(encode_pop_r64(RBP))
        a.emit(encode_ret())

        # scan: n = 1..17
        a.label("fr_general")
        mi(R12, 1)
        a.label("fr_scan")
        lea64(RDI, RBP, -96)
        mi(RSI, 32)
        mm64(RDX, RBP, -40)     # a_bits → RDX
        # Load a_bits into XMM0 as a double (movq xmm0, rdx) BEFORE the format
        # takes RDX — the SysV snprintf hands the double in XMM0 and the format
        # in RDX, and loading the format first left RDX = the raw bits, so
        # snprintf dereferenced them and died (the 5-row x86-64 segfault).
        a.emit(encode_movq_xmm_rm64(0, RDX))
        lea_rip(RDX, self._intern_string("%.*g"))
        m64(RCX, R12)           # n → RCX (4th int arg)
        mi(RAX, 1)              # 1 XMM register used
        self._float_repr_call_addrs.append(self._emit_extern_call("snprintf"))
        lea64(RDI, RBP, -96)
        lea64(RSI, RBP, -48)
        self._float_repr_call_addrs.append(self._emit_extern_call("strtod"))
        a.emit(encode_movq_r64_xmm(RAX, 0))
        mm64(RCX, RBP, -40)
        cpr(RAX, RCX)
        jc("je", "fr_found")
        # Below a power of two the numbers are closer together than above it:
        # the 16 digits that are x again can be the ones after the nearest.
        cpi(R12, 16)
        jc("jne", "fr_next")
        mm64(RDX, RBP, -40)
        a.emit(encode_movq_xmm_rm64(0, RDX))
        lea64(RDI, RBP, -96)
        mi(RSI, 32)
        lea_rip(RDX, self._intern_string("%.15e"))
        mi(RAX, 1)
        self._float_repr_call_addrs.append(self._emit_extern_call("snprintf"))
        lea64(R8, RBP, -96)
        a.label("fr_last")          # behind the last digit
        mvz(RAX, R8, 0)
        cpi(RAX, 0x65)
        jc("je", "fr_bump")
        ai(R8, 1)
        jp("fr_last")
        a.label("fr_bump")
        si(R8, 1)
        mvz(RAX, R8, 0)
        cpi(RAX, 0x39)              # '9' has none after it
        jc("je", "fr_next")
        ai(RAX, 1)
        mvb(R8, 0, RAX)
        lea64(RDI, RBP, -96)
        lea64(RSI, RBP, -48)
        self._float_repr_call_addrs.append(self._emit_extern_call("strtod"))
        a.emit(encode_movq_r64_xmm(RAX, 0))
        mm64(RCX, RBP, -40)
        cpr(RAX, RCX)
        jc("je", "fr_found")
        a.label("fr_next")
        ai(R12, 1)
        cpi(R12, 18)
        jc("jne", "fr_scan")

        # parse: collect digits, q, p, n_dot_before, has_e, E10, sign_e
        # R8=cursor, R9=c, R10=buf, R11=digits, RCX=n_sig, RDX=q,
        # RSI=p, RDI=n_dot_before/sign_e, RAX=E10, [rbp-56]=has_e
        a.label("fr_found")
        # Seventeen digits below 1e17 are an integer to `%.17g`, and CPython
        # writes an exponent from 1e16 up.
        cpi(R12, 17)
        jc("jne", "fr_layout")
        mm64(RDX, RBP, -40)
        for bound, past in ((1e16, "jb"), (1e17, "jae")):
            a.emit(encode_mov_r64_imm64(RAX, M.float_literal_bits(bound)))
            cpr(RDX, RAX)
            jc(past, "fr_layout")
        a.emit(encode_movq_xmm_rm64(0, RDX))
        lea64(RDI, RBP, -96)
        mi(RSI, 32)
        lea_rip(RDX, self._intern_string("%.16e"))
        mi(RAX, 1)
        self._float_repr_call_addrs.append(self._emit_extern_call("snprintf"))
        jp("fr_parse_done")
        a.label("fr_layout")
        lea64(R10, RBP, -96)
        lea64(R11, RBP, -64)
        m64(R8, R10)
        mi(RAX, 0)  # E10
        mi(RCX, 0)  # n_sig
        mi(RDX, 0)  # q
        mi(RSI, 0)  # p
        mi(RDI, 0)  # n_dot_before / sign_e
        mi(R9, 0)   # has_e
        a.label("fr_parse")
        mvz(R9, R8, 0)
        t64(R9, R9)
        jc("jz", "fr_parse_done")
        cpi(R9, 0x65)
        jc("je", "fr_set_e")
        cpi(R9, 0x2E)
        jc("je", "fr_set_dot")
        cpi(R9, 0x30)
        jc("jb", "fr_pnxt")
        cpi(R9, 0x39)
        jc("ja", "fr_pnxt")
        t64(RDX, RDX)
        jc("jz", "fr_inc_dot")
        a.label("fr_sig_test")
        cpi(R9, 0x30)
        jc("jne", "fr_store")
        t64(RCX, RCX)
        jc("jz", "fr_pnxt")
        a.label("fr_store")
        t64(RCX, RCX)
        jc("jz", "fr_set_p")
        mvbi(R11, RCX, R9)
        ai(RCX, 1)
        jp("fr_pnxt")
        a.label("fr_set_p")
        m64(RDX, R8); subrr(RDX, R10)
        m64(RSI, RDX)
        mvbi(R11, RCX, R9)
        ai(RCX, 1)
        jp("fr_pnxt")
        a.label("fr_inc_dot")
        ai(RDI, 1)
        jp("fr_sig_test")
        a.label("fr_set_e")
        # `%.*g` writes an exponent as soon as it exceeds the precision, so the
        # one digit of 100.0 came out as `1e+02`. CPython writes one from 1e16
        # up. Below that such a value is an integer a double holds exactly.
        mm64(RDX, RBP, -40)
        a.emit(encode_mov_r64_imm64(RAX, M.float_literal_bits(1.0)))
        cpr(RDX, RAX)
        jc("jb", "fr_parse_done")
        a.emit(encode_mov_r64_imm64(RAX, M.float_literal_bits(1e16)))
        cpr(RDX, RAX)
        jc("jae", "fr_parse_done")
        a.emit(encode_movq_xmm_rm64(0, RDX))
        lea64(RDI, RBP, -96)
        mi(RSI, 32)
        lea_rip(RDX, self._intern_string("%.1f"))
        mi(RAX, 1)
        self._float_repr_call_addrs.append(self._emit_extern_call("snprintf"))
        jp("fr_parse_done")
        a.label("fr_set_dot")
        t64(RDX, RDX)
        jc("jz", "fr_set_q")
        jp("fr_pnxt")
        a.label("fr_set_q")
        m64(RDX, R8); subrr(RDX, R10)
        jp("fr_pnxt")
        a.label("fr_pnxt")
        ai(R8, 1)
        jp("fr_parse")

        # layout
        # Simplified layout: copy the snprintf buffer to out, with sign
        # prepended and ".0" appended if the buffer has no dot or 'e'.
        a.label("fr_parse_done")
        mm64(RSI, RBP, -32)   # cursor = out
        mm64(R12, RBP, -16)   # sign
        # Write sign
        t64(R12, R12)
        jc("jz", "L_nosign")
        mi(RDX, 0x2D)
        mvb(RSI, 0, RDX)
        ai(RSI, 1)
        a.label("L_nosign")
        # Copy snprintf buffer to out
        lea64(RDI, RBP, -96)  # buf
        a.label("L_cpy")
        mvz(RAX, RDI, 0)
        mvb(RSI, 0, RAX)
        ai(RDI, 1)
        ai(RSI, 1)
        t64(RAX, RAX)
        jc("jz", "L_after")
        jp("L_cpy")
        a.label("L_after")
        # Check if buffer has '.' or 'e': scan the buffer
        lea64(RDI, RBP, -96)
        a.label("L_chk")
        mvz(RAX, RDI, 0)
        t64(RAX, RAX)
        jc("jz", "L_add_dot0")
        cpi(RAX, 0x2E)
        jc("je", "fr_ret")
        cpi(RAX, 0x65)
        jc("je", "fr_ret")
        cpi(RAX, 0x2D)
        jc("je", "L_chk")  # '-' might be in "1e-04"
        ai(RDI, 1)
        jp("L_chk")
        a.label("L_add_dot0")
        # No '.' or 'e' found: add ".0" (overwrite the NUL terminator from the copy)
        ai(RSI, -1)
        mi(RDX, 0x2E)
        mvb(RSI, 0, RDX)
        ai(RSI, 1)
        mi(RDX, 0x30)
        mvb(RSI, 0, RDX)
        ai(RSI, 1)
        mi(RAX, 0)
        mvb(RSI, 0, RAX)
        jp("fr_ret")

        jp("fr_ret")

    def _emit_debug_assert(self, e) -> None:
        """`debug_assert(cond, *messages)` — evaluate `cond`, and on falsy exit.

        arm64's twin, from the same two shared predicates in `M`, so the two
        architectures cannot answer differently about one call — a split that has
        happened on this backend before (see `run_cpython_pair_case`'s
        docstring for the measured instance).

        The same SHAPE as the `AssertStmt` arm, which is where the reasoning
        comes from: the nonzero exit status is the signal and the message is not
        formatted, because this backend has one output stream and the
        interpreter's contract for a failed assert is an `AssertionError`. The
        message arguments are EVALUATED on the failing path only, which keeps a
        side effect from being dropped without making a passing program pay for
        them — the same trade the real `debug_assert` makes, and the reason its
        own docstring tells callers to keep side effects out of them. Formatting
        them is `FORMAL_string_value_model.md`'s question; see
        `model.debug_assert_is_call`.
        """
        bracket_why = M.debug_assert_bracket_refusal(e.func)
        if bracket_why is not None:
            raise CodegenError(bracket_why)
        args = list(e.args)
        if e.kwargs:
            raise CodegenError(
                f"debug_assert() takes no keyword arguments on the formal "
                f"x86-64 path (got {[k for k, _v in e.kwargs]}); the only "
                f"keyword the builtin declares is `location`, which is a "
                f"source location for a diagnostic this path does not format")
        if not args:
            raise CodegenError(
                "debug_assert() takes the condition as its first argument, and "
                "got none: there is nothing to test, and lowering the empty call "
                "as a check that always passes would be an assert that can "
                "never fail, which is a program whose assertion says nothing")
        self._emit_truthy_word(args[0])
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._if_counter += 1
        aid = self._if_counter
        fail_label = f"{self.func_name}_assert{aid}_fail"
        ok_label = f"{self.func_name}_assert{aid}_ok"
        self._record_cond_branch()
        self._emit_jcc(COND_E, fail_label)
        self._emit_jmp(ok_label)
        self.asm.label(fail_label)
        for msg in args[1:]:
            self._emit_expr(msg)
        self._emit_call_exit(1)
        self.asm.label(ok_label)

    # ── methods on a value ───────────────────────────────────────────────

    def _is_value_receiver(self, obj) -> bool:
        """True when `obj` is a VALUE, so `obj.m(...)` is a method call.

        A module path (`os.path.join`) roots at a name too, so the test is
        whether that name is one of this function's own; register allocation
        knows every local, parameters included.

        A string LITERAL is a value as unambiguously as a name is, and it has
        to be here: with only `append`/`write`/`close` lowerable, every one of
        them needs a NAME to mutate or to file-descriptor, so a literal
        receiver could not arise — and `"x".strip()` fell through to the extern
        path and became a call to a symbol spelled `x.strip`, which is the
        flat-symbol bug this predicate exists to prevent. The arm64 backend
        found the same hole at the same time; the two must agree, or `"x".count("x")`
        works on one architecture and dies in dyld on the other.

        A FRAME SLOT is a value here too, and has to be: `h.f.m(...)` reads
        `[h + 8k]` and hands that word to the callee, so it is a method call on
        a value and `model.value_method_refusal` decides it. A frame slot is
        deliberately not a register or spill home, so this membership test has
        to be extended rather than left to find it by accident; without it the
        chain falls to the extern path and becomes a call against a symbol
        spelled after the chain. arm64's copy of this function says the same
        thing about the same shape, and the two have to keep agreeing.

        **A CALL RESULT is a value too, and leaving it out was a SILENT WRONG
        ANSWER rather than a refusal** — measured on both architectures, which
        is where the two backends found it at the same time:

            def main(n) -> Int:
                open("/tmp/fw.txt", "w").write("hello\\n")
                printf("done\\n")
                return 0

        built green, exited 0, printed `done`, and **wrote nothing**: this arm
        answered False, so the method arm was never taken, `_callee_symbol`
        flattened the chain to the bare name `write`, and the extern path called
        the C library's `write(2)` on a register holding the address of the path
        string. The identical program with the descriptor bound to a NAME writes
        the file on both machines. "Runs, writes nothing, exits 0" is the outcome
        `VALUE_METHOD_RECEIVERS`'s own comment describes for a descriptor this
        path cannot establish.

        A call returns one — `model.receiver_shape`'s table says exactly that
        ("a call result is whatever that call was declared to produce") and both
        backends read it, so this is a shared decision rather than one emitter's.
        arm64's copy of this function carries the same arm and the same
        measurement; they have to agree because the alternative is a program that
        writes a file on one machine and not on the other."""
        if isinstance(obj, F.StringLiteral):
            return True
        if isinstance(obj, F.CallExpr):
            return True
        if isinstance(obj, F.IdentExpr):
            return obj.name in self._var_regs or obj.name in self._var_spills
        if M.key_is_text(obj):
            return True
        if self._template_field_kind(obj) is not None:
            # arm64's twin arm: a Template field read is a `char *` value
            # the emitter loads, so a method on it is a value method as on
            # the name bound from the same read. Without it the direct
            # spelling `t.interpolations[0].conversion.upper()` fell to the
            # extern path and the bind audit refused a phantom
            # `conversion.upper` symbol, while the via-name spelling
            # built and ran on both architectures.
            return True
        if isinstance(obj, F.MemberExpr):
            key = _member_slot_key(obj)
            if key is None:
                return False
            return (key in self._var_regs or key in self._var_spills
                    or key in self._frame_slots)
        return False

    def _emit_value_method(self, e, method: str) -> None:
        """`recv.method(...)` where `recv` is a value."""
        obj = e.func.obj if isinstance(e.func, F.MemberExpr) else None
        # An `Optional` unwrap, asked FIRST: `UNWRAP_METHODS` in
        # `formal/model.py` refuses these four names by name, and its own note
        # says the refusal stands in for a representation that did not exist.
        # It does now — `optional_unwrap_lowering` is it, and it hands back the
        # niche WITH the lowering so the compare and the empty word cannot come
        # apart. An `Optional` whose payload has no niche raises that refusal
        # here, with the message that names the payload type.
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
                self._emit_mov_imm(Reg.RAX, payload)
                return
            if plan == M.STRING_PLAN_FOLD_TEXT:
                self._emit_expr(F.StringLiteral(payload))
                return
            accept = payload
        if method == "to_bits" and not e.args and not e.kwargs:
            if M.simd_bound_info(self._cur_fn, obj) is not None:
                # to_bits() on an integer SIMD is the identity (same bit
                # pattern); the formal value model represents the vector as its
                # value on this path.
                self._emit_expr(obj)
                return
        reason = M.value_method_refusal(
            method, recv_kind, _dotted(e.func),
            receiver_is_fd=self._expr_is_fd(obj),
            receiver_shape=M.receiver_shape(obj),
            receiver_trait=M.receiver_trait_bound(self._cur_fn, obj))
        if reason is not None:
            raise CodegenError(reason)
        if e.kwargs:
            raise CodegenError(
                f"{_dotted(e.func)}() takes no keyword arguments on the formal "
                f"x86-64 path (got {[k for k, _v in e.kwargs]})")
        how = (M.builtin_value_method(method)
               or M.pointer_bounded_method(method)
               or M.string_identity_method(method))
        if how == "list_append":
            if M.is_template_list_kind(recv_kind):
                # A Template FIELD TUPLE has no `append` in CPython — a
                # tuple is immutable, the attribute does not exist
                # (AttributeError) — and the blob append below would store
                # through the tuple's words as though offset 0 were a count
                # (it is the element array's ADDRESS), corrupting the
                # runtime's list. The set/dict methods' own guards and
                # `clear`'s kind guard already keep their receivers out;
                # `append`'s guard is capacity, which says nothing about
                # THIS receiver, so it is asked here. arm64's twin carries
                # the same guard.
                raise CodegenError(M.template_list_refusal(
                    obj, "appended to"))
            self._emit_list_append(e)
        elif how == "set_add":
            if not self._expr_is_set_like(obj) and not self._set_like_param_fallback(obj):
                raise CodegenError(M.set_add_receiver_refusal(
                    _dotted(e.func), M.receiver_shape(obj)))
            self._emit_list_append(e, distinct=True)
        elif how == "set_remove":
            if not self._expr_is_set_like(obj) and not self._set_like_param_fallback(obj):
                raise CodegenError(M.set_remove_receiver_refusal(
                    _dotted(e.func), M.receiver_shape(obj)))
            self._emit_set_remove(e, discard=False)
        elif how == "set_discard":
            if not self._expr_is_set_like(obj) and not self._set_like_param_fallback(obj):
                raise CodegenError(M.set_discard_receiver_refusal(
                    _dotted(e.func), M.receiver_shape(obj)))
            self._emit_set_remove(e, discard=True)
        elif how == "dict_update":
            # The guard is DICT-NESS, not a kind: a dict and a list are the
            # same pair-blob word, so `_is_dict_subscript`'s precedence (the
            # flow-sensitive `_dict_vars`, the dict shapes, then
            # `ValueKinds.is_dict_value`'s evidence) is the only thing that
            # says which one a word is — the same shape of guard as `set_add`'s,
            # and the arm itself (`_emit_dict_update`) asks it.
            self._emit_dict_update(e)
        elif how == "dict_pop":
            self._emit_dict_pop(e)
        elif how == "dict_setdefault":
            self._emit_dict_setdefault(e)
        elif how == "list_clear":
            self._emit_list_clear(e)
        elif how == "file_write":
            self._emit_file_write(e)
        elif how == "file_close":
            self._emit_file_close(e)
        elif how == "file_read":
            self._emit_file_read(e)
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
            # own was answered by calling `str.count` on its receiver.  The
            # arm64 backend carries the full reasoning; see its `else`.
            self._emit_str_count(e)
        elif how in ("str_upper", "str_lower"):
            self._emit_str_case(e, "toupper" if how == "str_upper" else "tolower")
        else:
            # `_emit_str_count` WAS this arm; `count` is an explicit arm above
            # now.  The arm64 backend carries the full reasoning — the short
            # version is that a zero-argument method with no lowering was
            # reported as `str.count() takes exactly one argument (got 0)`,
            # which is how a `value()` newly made answerable by the pointer
            # value model reported `str.count` as its blocker.  Both backends
            # now say what the arm means, and both name `how`, so a table entry
            # with no arm is visible on either architecture.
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
    # The arm64 backend carries the reasoning; the DECISION is
    # `model.dereference_lowering`, shared, so the two architectures cannot
    # disagree about a load's width — which is the failure mode that matters
    # here, because a disagreement is not a diagnostic that differs but a
    # `movzbl` on one side and a `movq` on the other over the same bytes.
    #
    #   ("load", 1, unsigned)  movzbl (%rax), %eax      0F B6  — UInt8/Byte
    #   ("load", 1, signed)    movsbq (%rax), %rax      48 0F BE — Int8
    #   ("load", 2, unsigned)  movzwl (%rax), %eax      0F B7  — UInt16
    #   ("load", 2, signed)    movswq (%rax), %rax      48 0F BF — Int16
    #   ("load", 4, unsigned)  movl   (%rax), %eax      8B     — UInt32
    #   ("load", 4, signed)    movslq (%rax), %rax      48 63  — Int32/c_int
    #   ("load", 8, *)         movq   (%rax), %rax      48 8B  — Int64/a pointer
    #
    # A STRUCT pointee has no load and that is the derivation rather than an
    # omission: a struct's value on this path IS its frame address, so the word
    # in the receiver IS the pointee and nothing is loaded — the same identity
    # `Pointer()` gives.  It is emitted as the receiver and nothing else, and the
    # fields are read off that word through the holder tables
    # (`model.pointer_frame_bindings` seeds them; the member-read arm reads
    # them), so the field read is one `mov` at `+8*slot` whichever of the two
    # spellings the source used.  `model.dereference_lowering` says why the
    # answer was refused until the holder analysis could see the name.
    def _emit_dereference(self, e, method: str) -> None:
        # `model`'s, and shared with arm64, which is what keeps the two machines
        # from describing one construct differently — including the arm that
        # names `unsafe_load(i)` as an OFFSET rather than as a syntax error.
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
        self._emit_expr(obj)                    # RAX = the address
        if _load == "identity":
            # A NULLABLE POINTER's `value()` is `Optional.value()`, the UNWRAP,
            # and the receiver IS the pointer (`model.nullable_pointer_unwrap`).
            # Nothing is emitted after the receiver: the answer is the word that
            # is already in RAX. The load below would read the FIRST BYTE of the
            # pointee instead, which is what this used to do — measured, SIGSEGV.
            return
        if _load == "frame":
            # A POINTER TO A STRUCT: the receiver word IS the frame's address
            # (`model.pointer_frame_pointee`), so RAX already holds the answer
            # and a load would read the frame's FIRST SLOT as though it were a
            # pointee — `p.value().b` would answer `a`, not `b`.
            return
        base = Reg(0)
        dst = Reg(0)
        if width == 1:
            self.asm.emit(encode_movsx_r64_rm8(dst, base) if signed
                          else encode_movzx_r64_rm8(dst, base))
        elif width == 2:
            self.asm.emit(encode_movsx_r64_rm16(dst, base) if signed
                          else encode_movzx_r64_rm16(dst, base))
        elif width == 4:
            self.asm.emit(encode_movsx_r64_rm32(dst, base) if signed
                          else encode_mov_r32_rm32(dst, base))
        else:
            self.asm.emit(encode_mov_r64_rm64(dst, base))

    # ── the pointer value model: a STORE through a dereference ─────────────
    #
    # arm64's `_emit_pointer_store` is the same algorithm and the long-form
    # reasoning; the DECISION is `model.pointer_store_lowering`, shared, so the
    # two machines cannot disagree about how wide a store is — which for a
    # store is not a diagnostic that differs but a `movb` on one side and a
    # `movq` on the other over the same bytes, the second of which corrupts the
    # seven bytes after a one-byte pointee.
    #
    #   ("store", 1, *)  mov [base], src8      88 /r      — UInt8/Byte/Int8
    #   ("store", 2, *)  mov [base], src16     66 89 /r   — UInt16/Int16
    #   ("store", 4, *)  mov [base], src32     89 /r      — UInt32/Int32
    #   ("store", 8, *)  mov [base], src64     REX.W 89 /r — Int64/a pointer
    #
    # The value is spilled across the address computation in a 16-byte slot for
    # the reason `_emit_subscript_store_reg` gives: `_emit_expr` builds an
    # address in RAX out of RAX, R10 and R11, so a value left in RAX is the
    # ADDRESS by the time the store is emitted.
    def _emit_pointer_store(self, target, value) -> None:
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
        self._emit_expr(value)                    # RAX = value
        self._push_slot(Reg.RAX)
        self._emit_expr(obj)                      # RAX = the address
        self._pop_slot(Reg.R11)                    # R11 = the value
        if width == 1:
            self.asm.emit(encode_mov_rm8_r8(Reg.RAX, 0, Reg.R11))
        elif width == 2:
            self.asm.emit(encode_mov_rm16_r16(Reg.RAX, 0, Reg.R11))
        elif width == 4:
            self.asm.emit(encode_mov_rm32_r32(Reg.RAX, 0, Reg.R11))
        else:
            self.asm.emit(encode_mov_rm64_r64(Reg.RAX, 0, Reg.R11))

    def _try_member_frame_aug(self, stmt, op: str) -> bool:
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
    # The register discipline is `_emit_pointer_store`'s above and `_store_var`'s
    # one-load frame arm, for their reasons: the base is computed out of RAX and
    # the caller-saved scratches, so the VALUE is pushed before the base is
    # evaluated, and the store is a displacement off RAX rather than a
    # register-to-register move.
    def _emit_frame_store_through(self, value, base, slot: int) -> None:
        self._emit_expr(value)                    # RAX = value
        self._push_slot(Reg.RAX)
        self._emit_expr(base)                     # RAX = the frame's address
        self._pop_slot(Reg.R11)                    # R11 = the value
        self.asm.emit(encode_mov_rm64_r64(Reg.RAX, 8 * slot, Reg.R11))

    # ── methods on a string ───────────────────────────────────────────────
    #
    # The arm64 backend carries the reasoning; this is the same list of
    # methods for the same reasons, with x86-64 instructions. `lstrip`,
    # `startswith`, `endswith`, `find` and `count` are pointer-bounded — their
    # answer is a function of the bytes from the receiver to its NUL — and
    # libSystem already implements each one, so what is emitted is a CALL and
    # not a second implementation of `strstr` that could be subtly wrong.
    # `strip`/`rstrip`/`upper`/`split`/... are refused by name, with the
    # reason in model.LENGTH_DEPENDENT_METHODS, which both backends share so
    # the two architectures cannot disagree about what is supported.

    def _method_recv_kind(self, e):
        """What the receiver of a method call holds, for the model's guard.

        The same question `print` asks, under the same precedence — the
        flow-sensitive `_string_vars` first, the whole-function `ValueKinds`
        second. It is load-bearing: without it `mlir_value.value()` (359 of the
        method calls in the stdlib) would be lowered as a string operation on
        whatever word the receiver holds."""
        obj = e.func.obj if isinstance(e.func, F.MemberExpr) else None
        return None if obj is None else self._expr_str_kind(obj)

    def _emit_str_lstrip(self, e, *, accept=None) -> None:
        """`s.lstrip()` / `s.lstrip(chars)` — an INTERIOR pointer to the answer.

        `strspn(s, ACCEPT)` IS the left-strip: it returns the length of the
        initial segment of `s` made only of those characters, so `s + that` is
        the answer. Nothing is written and nothing is copied, which is what
        makes this pointer-bounded and `strip` not.

        The character set is model.STRIP_CHARS, ONE definition for both
        backends. An earlier version hand-wrote the scan loop per architecture
        and each copy had its own bug.

        **THE ACCEPT SET IS THE ARGUMENT**, and that is the whole of the
        `chars` parameter: `model.string_method_lstrip_accept_set` decides which
        set it is and refuses the call where a byte set and a character set
        would disagree, so `accept is None` here means exactly one thing — the
        source wrote no `chars`. It was `STRIP_CHARS` UNCONDITIONALLY before
        this, so `"xxaxx".lstrip("x")` built, ran and answered `"xxaxx"` where
        CPython answers `"axx"`."""
        chars = (F.StringLiteral(accept) if accept is not None
                 else F.StringLiteral(M.STRIP_CHARS))
        # One push, so [rsp] = s.
        self._emit_expr(e.func.obj)
        self._push_slot(Reg.RAX)
        self._emit_expr(chars)
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))    # accept set
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 0))  # s
        self._emit_extern_call("strspn")
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))     # s + strspn
        self._pop_slot(Reg.R11)          # never RAX — it holds the answer

    # `_push_slot` pushes, so the LAST thing pushed is at [rsp+0] and each
    # earlier one is one _SLOT further up. Every offset below is counted from
    # that, and the rule is worth stating because getting it backwards is
    # invisible: the call still happens, still returns a value, and the
    # arguments are simply the wrong two strings. `strstr(needle, haystack)`
    # is a well-defined NULL, so a reversed pair of arguments made every
    # `find` return -1 and every `count` return 0 — plausible-looking wrong
    # answers, which is the one outcome these methods must never produce.

    def _emit_str_affix(self, e, *, at_end: bool) -> None:
        """`s.startswith(p)` / `s.endswith(p)` — a bounded compare, 0 or 1.

        Both are `strncmp(...) == 0`, and `strncmp` stops at the first
        difference or at a NUL in either operand, so neither can read past the
        end of a NUL-terminated buffer. An empty affix is a zero-length
        compare, which compares equal — the "yes" Python gives.

        `endswith` compares from `s + len(s) - len(p)`, so the lengths are
        needed first AND the suffix must be shown not to be longer than the
        receiver: without that test the subtraction underflows and `strncmp`
        reads before the start of the buffer. Unsigned compares, matching the
        signedness `strlen` actually returns."""
        args = list(e.args)
        # The arity and the affix's kind were BOTH decided by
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
        # RDI, not RAX: an expression leaves its value in RAX and the first
        # ARGUMENT register is RDI. Omitting the move is not a wrong-answer bug
        # but a fault inside libc — strlen dereferences whatever RDI held.
        if not at_end:
            # push s, then p  =>  [rsp] = p, [rsp+16] = s
            self._emit_expr(e.func.obj)
            self._push_slot(Reg.RAX)
            self._emit_expr(args[0])
            self._push_slot(Reg.RAX)
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))     # p
            self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_extern_call("strlen")           # RAX = len(p)
            self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))         # n
            self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))    # s
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))     # p
            self._emit_extern_call("strncmp")
            # `_emit_setcc_bool`, not a bare `sete`: a SETcc writes only the
            # low byte and RAX still holds strncmp's return value, so the
            # answer would be 0x...0000FF and every later comparison of it
            # wrong. The helper's own docstring says so.
            self._emit_setcc_bool(Reg.RAX, "sete")
            # Pop into R11, never RAX: arm64's epilogue is an `add rsp, N` that
            # leaves the result alone, but x86-64's _pop_slot WRITES its target
            # — popping into RAX threw away the 0/1 the setcc had just produced.
            self._pop_slot(Reg.R11)
            self._pop_slot(Reg.R11)
            return
        # push s, p, len(p), len(s)
        #   => [rsp] = len(s), [rsp+16] = len(p), [rsp+32] = p, [rsp+48] = s
        self._while_counter += 1
        no_label = f"{self.func_name}_endswith{self._while_counter}_no"
        done_label = f"{self.func_name}_endswith{self._while_counter}_done"
        self._emit_expr(e.func.obj)
        self._push_slot(Reg.RAX)                      # s
        self._emit_expr(args[0])
        self._push_slot(Reg.RAX)                      # p
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))     # p
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")
        self._push_slot(Reg.RAX)                      # len(p)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))    # s
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")
        self._push_slot(Reg.RAX)                      # len(s)
        # len(s) < len(p) -> cannot be a suffix
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))      # len(s)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSP, 16))     # len(p)
        self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.RDX))
        self._emit_jcc(COND_B, no_label)
        # RAX = s + len(s) - len(p)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 48))     # s
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))
        self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.RDX))
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))         # s+ls-lp
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 32))    # p
        self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSP, 16))    # len(p)
        self._emit_extern_call("strncmp")
        self._emit_setcc_bool(Reg.RAX, "sete")
        self._emit_jmp(done_label)
        self.asm.label(no_label)
        self._emit_mov_imm(Reg.RAX, 0)
        self.asm.label(done_label)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)

    def _emit_str_find(self, e) -> None:
        """`s.find(p)` — the index of the first occurrence, or -1.

        `strstr` walks both operands to their NULs, so the answer is exactly
        the difference of two pointers, and the case that has to be handled is
        "not found", which is a NULL rather than a position: -1 is what Python
        returns, and returning the NULL's own low bits would be a
        plausible-looking address. An empty needle makes `strstr` return the
        receiver itself, i.e. 0, which is also what Python returns.

        The argument order is `strstr(HAYSTACK, NEEDLE)` and it is the whole
        method: `strstr("bc", "abcabc")` is a well-defined NULL, so getting it
        backwards does not crash and does not look wrong in the image — it
        returns -1 for every haystack that contains its needle.

        THE OFFSET IS A BYTE OFFSET, which is the same question `len` has and
        is asked by `model.string_position_verdict` rather than here.  Measured
        on this backend and on arm64, `"héllo".find("llo")` answered 3 where
        CPython says 2: `strstr` found the needle three bytes in, and the two
        extra bytes are the `é`.  A byte offset presented as a character offset
        is a wrong INDEX rather than a wrong display, so a program that slices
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
            self._emit_mov_imm(Reg.RAX, int(folded))
            return
        self._while_counter += 1
        no_label = f"{self.func_name}_find{self._while_counter}_no"
        done_label = f"{self.func_name}_find{self._while_counter}_done"
        # push s, then p  =>  [rsp] = p, [rsp+16] = s
        self._emit_expr(e.func.obj)
        self._push_slot(Reg.RAX)                      # [rsp+16] = s
        self._emit_expr(args[0])
        self._push_slot(Reg.RAX)                      # [rsp] = p
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))    # haystack
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))     # needle
        self._emit_extern_call("strstr")
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, no_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 16))    # s
        self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.RCX))
        self._emit_jmp(done_label)
        self.asm.label(no_label)
        self._emit_mov_imm(Reg.RAX, -1)
        self.asm.label(done_label)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)

    def _emit_str_count(self, e) -> None:
        """`s.count(p)` — how many NON-OVERLAPPING occurrences.

        Non-overlapping is Python's rule and it is the whole of the loop: each
        match advances the cursor by the needle's length, so "aaa".count("aa")
        is 1 and not 2. Overlapping it would be a one-instruction difference
        and a silently wrong count.

        The empty needle is the case with no loop at all — it matches at each of
        the L+1 positions in a string of length L, so the count is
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
        end = f"{fn}_count{n}_end"
        # push s, p, len(p), cursor, count
        #   => [rsp] = count, [rsp+16] = cursor, [rsp+32] = len(p),
        #      [rsp+48] = p, [rsp+64] = s
        self._emit_expr(e.func.obj)
        self._push_slot(Reg.RAX)                      # s
        self._emit_expr(args[0])
        self._push_slot(Reg.RAX)                      # p
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))     # p
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")
        self._push_slot(Reg.RAX)                      # len(p)
        # Still three slots deep here: [rsp] = len(p), [rsp+16] = p,
        # [rsp+32] = s — NOT the offsets the five-slot layout below uses.
        # Reading len(p) from the five-slot table's [rsp+16] loads `p` itself,
        # a non-zero pointer, so the empty-needle branch is never taken and
        # count("") spins forever in the loop.
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))     # len(p)
        self.asm.emit(encode_cmp_r64_imm8(Reg.RCX, 0))
        self._emit_jcc(COND_E, empty)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))    # s
        self._push_slot(Reg.RAX)                      # cursor
        self._emit_mov_imm(Reg.RAX, 0)
        self._push_slot(Reg.RAX)                      # count = 0
        self.asm.label(loop)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))    # cursor
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 48))    # p
        self._emit_extern_call("strstr")
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, done)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))      # count
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RCX))
        # cursor = hit + len(p)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 32))    # len(p)
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 16, Reg.RAX))
        self._emit_jmp(loop)
        self.asm.label(empty)
        # Three slots deep: [rsp+32] = s. The answer goes into [rsp+0], which
        # on this path holds len(p) == 0 and is dead — and it has to go there
        # rather than staying in RAX, because `done` reads the answer from
        # [rsp+0] and a path that branches there with the answer only in RAX
        # returns the loop's counter instead.
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))    # s
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))   # L+1 positions
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RAX))
        # Release the THREE slots this path actually pushed and leave. Branching
        # to `done` instead would run its five pops over three pushes and leave
        # RSP 32 bytes too high — which does not fault here, it makes the NEXT
        # statement's stack-relative operand loads read the wrong slots. A
        # following printf then printed the image's own bytes. The arm64
        # backend cannot hit this: its window is one `sub sp` at the top and
        # one `add sp` at the bottom, so both paths share a depth.
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._emit_jmp(end)
        self.asm.label(done)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))      # count
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self.asm.label(end)

    def _emit_str_concat(self, e) -> None:
        """`a + b` on two strings: a buffer sized for both, for the program's life.

        `ValueKinds.concatenates_strings` admits the shape, so a `char *` here
        is a string's bytes and never a C pointer. Byte-wise, which for UTF-8
        is concatenation of the characters. The buffer is `malloc`ed for the
        two lengths and the NUL (`STRING_BUFFER_LIFETIME`): a `strdup` of the
        left operand has no room for the right one, and `strcat` onto it wrote
        past the end of the heap block."""
        self._emit_expr(e.left)
        self._push_slot(Reg.RAX)                               # left
        self._emit_expr(e.right)
        self._push_slot(Reg.RAX)                               # right
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        self._push_slot(Reg.RAX)                               # right's length
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 2 * _SLOT))
        self._emit_extern_call(M.STRING_LENGTH_SYMBOL)
        self._pop_slot(Reg.RDI)
        self.asm.emit(encode_add_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_add_r64_imm32(Reg.RDI, 1))
        self._emit_extern_call("malloc")
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, _SLOT))
        self._emit_extern_call("strcpy")                       # the buffer
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._pop_slot(Reg.RSI)
        self._emit_extern_call("strcat")                       # and again
        self._pop_slot(Reg.R11)

    def _emit_str_case(self, e, libc_fn: str) -> None:
        """`s.upper()` / `s.lower()` via strdup + toupper/tolower."""
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_case{n}_loop"
        done = f"{fn}_case{n}_done"
        # slots: [rsp] = cursor, [rsp+16] = base
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strdup")
        self._push_slot(Reg.RAX)
        self._push_slot(Reg.RAX)
        self.asm.label(loop)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_movzx_r64_rm8(Reg.RAX, Reg.RAX, 0))
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, done)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call(libc_fn)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))
        self.asm.emit(encode_mov_rm8_r8(Reg.RCX, 0, Reg.RAX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RAX))
        self._emit_jmp(loop)
        self.asm.label(done)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 16))
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)

    def _emit_str_trim(self, e, *, leading: bool) -> None:
        """`s.strip()` / `s.rstrip()` via strdup + trim on the copy."""
        self._while_counter += 1
        n = self._while_counter
        fn = self.func_name
        loop = f"{fn}_trim{n}_loop"
        done = f"{fn}_trim{n}_done"
        set_lit = F.StringLiteral(M.STRIP_CHARS)
        self._emit_expr(e.func.obj)
        if leading:
            self._push_slot(Reg.RAX)  # save recv
            self._emit_expr(set_lit)
            self._push_slot(Reg.RAX)  # save set
            # `_push_slot` reserves a 16-BYTE slot, so the receiver pushed first
            # sits at rsp+16 behind the set at rsp+0 (it was read at rsp+8, which
            # is padding).
            self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))  # recv
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))   # set
            self._emit_extern_call("strspn")
            self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))
            self.asm.emit(encode_add_r64_r64(Reg.RDI, Reg.RAX))
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDI))
        else:
            self._push_slot(Reg.RAX)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strdup")
        self._push_slot(Reg.RAX)  # p
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")
        self._push_slot(Reg.RAX)  # n
        self.asm.label(loop)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, done)
        # The set is built FIRST and moved to RDI; the byte is read after, into
        # RSI, with nothing between it and the call that could clobber it
        # (building the literal first and holding the byte in RCX across it lost
        # the byte whenever the literal's address needed a scratch register).
        self._emit_expr(set_lit)  # set in RAX
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 16))  # p
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))   # n
        self.asm.emit(encode_sub_r64_imm8(Reg.RCX, 1))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))       # p+n-1
        self.asm.emit(encode_movzx_r64_rm8(Reg.RSI, Reg.RAX, 0))   # byte in RSI
        self._emit_extern_call("strchr")
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, done)  # not whitespace
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_sub_r64_imm8(Reg.RAX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RAX))
        self._emit_jmp(loop)
        self.asm.label(done)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 16))
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))
        self.asm.emit(encode_mov_r64_imm32(Reg.RCX, 0))
        self.asm.emit(encode_mov_rm8_r8(Reg.RAX, 0, Reg.RCX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 16))
        # Slots pushed: recv, [set if leading], p, n -- pop exactly those.
        # (This popped FIVE for the leading form after pushing four, which moved
        # the stack pointer above the caller's frame.)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        if leading:
            self._pop_slot(Reg.R11)

    def _emit_str_membership(self, left, right, invert: bool) -> None:
        """`needle in haystack` with a STRING haystack — `strstr`/`strchr`.

        The measured state of this before it existed, on BOTH backends: `if
        "ell" in s:` for `s = "hello"` terminated the process with SIGBUS. A
        string haystack had no case here at all, so the blob scan read the
        first eight bytes of the CHARACTERS as a `[count]` header and walked
        off the end of the mapping — and where the count it read happened to
        be small enough not to fault, it returned FALSE, which is a wrong
        answer rather than a crash.

        Two libc calls, one per needle shape, and which one is decided by
        `model.string_membership_lowering` so that this backend and the arm64
        one cannot disagree about what a given `in` is:

            needle is a char *   ->  strstr(HAYSTACK, NEEDLE) != NULL
            needle is a byte     ->  strchr(HAYSTACK, BYTE)    != NULL

        THE ARGUMENT ORDER IS THE WHOLE METHOD for `strstr`, and it is the
        reason this is not a one-liner: `strstr("bc", "abcabcabc")` is a
        well-defined NULL, so getting it backwards does not crash, does not
        look wrong in the image, and returns FALSE for every haystack that
        contains its needle — which is every real use of `in`. SysV puts the
        haystack in RDI and the needle in RSI, and an expression leaves its
        value in RAX, so both operands are moved across explicitly.

        Two libc calls rather than a hand-written scan, for the reason the
        `strspn` change gives for `lstrip`: the call IS the algorithm, it
        cannot be half-right, and there is then nothing here to keep in step
        between two architectures.

        THE RESULT IS 0/1 IN RAX, and that is not a detail: there is no BOOL
        kind distinct from INT on this path (which is why `__mlir_bool__` is
        refused), so "0/1" and "a bool" are the same thing here. `not in`
        inverts at the end, once, rather than at each exit.

        EDGE CASES, all of which the caller reaches:

          * an EMPTY needle is TRUE, and `strstr` agrees: it returns the
            haystack itself, which is non-NULL. A membership test that says an
            empty needle is absent is wrong in the direction that HIDES bugs.
          * a needle LONGER than the haystack is FALSE, and `strstr` agrees:
            the terminator cannot match a non-terminator byte.
          * a needle at offset 0 and a needle at the very END both come back
            non-NULL, and both are TRUE.
          * the byte case with byte == 0 is the ONE thing libc gets wrong for
            this representation: `strchr(s, 0)` returns a pointer to the
            terminator, so a bare `!= NULL` would make `0 in "abc"` TRUE where
            Python says FALSE — and on this path it is certainly false, since
            the only NUL in a string is the one that ends it. So the byte is
            tested against zero IN FRONT of the call and the answer is
            materialised without calling anything. The test is `je` to the
            absent block and not `jne`: the inverted test inverts the whole
            table, so every real byte comes back absent and only `0 in s`
            comes back present.
        """
        # Both operands literal is a COMPILE-TIME answer, taken first because
        # it is the one case where the answer is not a question about
        # the representation. The empty needle is TRUE here, which is Python's
        # rule and also what `strstr` would say, so the constant and the call
        # cannot disagree.
        #
        # BOTH SIDES ARE DECODED before the substring test, and that is what
        # keeps the constant and the call agreeing now that the call's operands
        # are interned decoded text. `"t" in "\t"` is a needle of `t` against a
        # haystack of one TAB, so it is FALSE; folding it on the raw source text
        # made it TRUE, because the raw haystack is a backslash and a `t` and
        # contains a `t`. `fire_compiler.decode_c_escapes` is the one decoder,
        # the same one `_intern_string` uses — see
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
            self._emit_mov_imm(Reg.RAX, (0 if found else 1) if invert
                               else (1 if found else 0))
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
        self._if_counter += 1
        mid = self._if_counter
        fn = self.func_name
        hit = f"{fn}_smh{mid}"
        miss = f"{fn}_smn{mid}"
        end = f"{fn}_smx{mid}"
        # push haystack, then needle  =>  [rsp] = needle, [rsp+16] = haystack.
        # Both have to survive the call, and every register is caller-saved
        # across one, so both go to the stack — the same discipline
        # `_emit_str_find` and `_emit_str_count` use, and for the same reason.
        self._emit_expr(right)
        self._push_slot(Reg.RAX)                      # [rsp+16] = haystack
        self._emit_expr(left)
        self._push_slot(Reg.RAX)                      # [rsp]    = needle
        if how == M.STRING_MEMBERSHIP_BYTE:
            # The needle is a byte VALUE, not a pointer, so it is masked here
            # rather than dereferenced: `s[1]` and a subscript are how a byte
            # is spelled, and both are integers that may be wider than 8 bits.
            self.asm.emit(encode_and_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
            self.asm.emit(encode_test_r64_r64(Reg.RSI, Reg.RSI))
            self._emit_jcc(COND_E, miss)              # 0 in s is False
        else:
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))
        self._emit_extern_call(M.STRING_BYTE_SEARCH_SYMBOL if how ==
                               M.STRING_MEMBERSHIP_BYTE
                               else M.STRING_SEARCH_SYMBOL)
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_jcc(COND_NE, hit)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._emit_mov_imm(Reg.RAX, 0)                # NULL → absent
        self._emit_jmp(end)
        self.asm.label(miss)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_jmp(end)
        self.asm.label(hit)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._emit_mov_imm(Reg.RAX, 1)                # non-NULL → present
        self.asm.label(end)
        if invert:
            # NOT as a TEST/SETcc on the 0/1 already in RAX rather than as
            # three separate inverted constants at the three exits: three
            # inversions is three chances for one of them to be the missing one.
            self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
            self._emit_setcc_bool(Reg.RAX, "sete")

    def _emit_list_clear(self, e) -> None:
        """`xs.clear()` — one store of zero at offset 0 of the blob.

        The x86-64 twin of arm64's, over the same shared node
        (`model.BUILTIN_VALUE_METHODS["clear"]`, whose KIND guard is asked by
        `model.value_method_refusal` before this runs) and the same blob layout:
        `[count][elem0]…`, so the COUNT is offset 0 and emptying the list is
        that one store. It is `List.clear` in
        `std/collections/binary_heap.mojo` and nothing else.

        **No capacity check, and that is the difference from `append`** — an
        append needs room the compile-time scan cannot find for a blob it did
        not see built, so `_emit_list_append` refuses rather than growing one; a
        clear needs no room at all.

        The base is recomputed into R11 after the receiver is emitted, the
        register discipline `_emit_block_store` and `_emit_file_write` both use:
        evaluating a receiver can be anything, and both clobber R11.

        Returns 0, this model's `None`, for `_emit_list_append`'s reason."""
        if e.args or e.kwargs:
            raise CodegenError(
                f"list.clear() takes no arguments on this path "
                f"(got {len(e.args or []) + len(e.kwargs or [])})")
        self._emit_expr(e.func.obj)                     # RAX = the blob base
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self.asm.emit(encode_mov_r64_imm64(Reg.RAX, 0))       # count = 0
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.RAX))

    def _emit_set_remove(self, e, *, discard: bool = False) -> None:
        """`s.remove(x)` / `s.discard(x)` — find the element and shift-delete it.

        The x86-64 twin of arm64's `_emit_set_remove`: a linear scan with the
        same word/text comparison `_emit_set_contains` uses, then a left shift
        of the tail by one 8-byte slot and a count decrement.  Missing element:
        `discard` is a no-op; `remove` stops with a KeyError diagnostic, as
        CPython does.  Returns 0, this model's `None`.
        """
        name = "discard" if discard else "remove"
        args = list(e.args)
        if len(args) != 1:
            raise CodegenError(
                f"set.{name}() takes exactly one argument on this path "
                f"(got {len(args)})")
        recv = e.func.obj
        self._require_set_word_element(args[0], recv)
        base_name = recv.name if isinstance(recv, F.IdentExpr) else "<set>"
        self._push_slot(Reg.RAX)                      # scratch
        self._emit_expr(recv)                         # RAX = base
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._push_slot(Reg.R11)                      # base
        self._emit_expr(args[0])                      # RAX = needle
        self._push_slot(Reg.RAX)                      # [rsp] = needle
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))    # needle
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 16))   # base
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.R11, 0))    # count
        self._emit_mov_imm(Reg.RDX, 0)                              # i = 0
        self._while_counter += 1
        sid = self._while_counter
        fn = self.func_name
        loop = f"{fn}_srm{sid}"
        miss = f"{fn}_srm{sid}_miss"
        found = f"{fn}_srm{sid}_found"
        shift = f"{fn}_srm{sid}_shift"
        shd = f"{fn}_srm{sid}_shd"
        end = f"{fn}_srm{sid}_end"
        text = self._key_is_compared_by_text(recv, args[0])
        self.asm.label(loop)
        self.asm.emit(encode_cmp_r64_r64(Reg.RDX, Reg.RCX))
        self._emit_jcc(COND_AE, miss)                 # i >= count -> miss
        self._emit_elem_addr(Reg.R11, Reg.RDX, Reg.R9, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))      # elem
        if text:
            self._emit_same_text(Reg.R9, Reg.R10, found)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R10))
            self._emit_jcc(COND_E, found)
        self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))
        self._emit_jmp(loop)
        self.asm.label(found)
        # j = i + 1; shift [j, count) -> [j-1, count-1)
        self.asm.emit(encode_mov_r64_r64(Reg.R8, Reg.RDX))
        self.asm.emit(encode_add_r64_imm8(Reg.R8, 1))
        self.asm.label(shift)
        self.asm.emit(encode_cmp_r64_r64(Reg.R8, Reg.RCX))
        self._emit_jcc(COND_AE, shd)
        self._emit_elem_addr(Reg.R11, Reg.R8, Reg.R9, 8, 3)        # &elem[j]
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))     # tmp = elem[j]
        self.asm.emit(encode_sub_r64_imm8(Reg.R9, 8))              # &elem[j-1]
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.RAX))     # elem[j-1] = tmp
        self.asm.emit(encode_add_r64_imm8(Reg.R8, 1))
        self._emit_jmp(shift)
        self.asm.label(shd)
        self.asm.emit(encode_sub_r64_imm8(Reg.RCX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.RCX))    # count--
        # pop needle, base, scratch
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT * 3))
        self._emit_jmp(end)
        self.asm.label(miss)
        if discard:
            self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT * 3))
        else:
            self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT * 3))
            self._emit_stop_diagnostic(M.set_remove_missing_message(
                base_name, M.spelled(args[0])))
            self._emit_call_exit(1)
        self.asm.label(end)
        self._emit_mov_imm(Reg.RAX, 0)                              # None

    def _emit_list_append(self, e, *, distinct: bool = False) -> None:
        """`xs.append(v)` — store v at the blob's count and bump the count.

        `distinct=True` is `set.add(v)`: the same store and capacity guard,
        preceded by the word scan (`_emit_set_contains`) and skipped when the
        word is already there. The scan comes BEFORE the guard, so adding a
        member to a full set is the no-op CPython makes of it.

        The blob is `[count][elem0]…` in the frame, so there is no room to
        grow one: the capacity is a compile-time number (`_scan_list_caps`) and
        the store is checked against it, refusing to write past the blob.
        Appending more times than the scan found — inside a loop — stops the
        program instead of quietly corrupting the frame, the same bargain every
        other bounded container operation on this path makes.

        The stop is LOUD. It used to be a bare `exit(1)` with nothing on either
        stream, which is the worst of the three answers this backend can give:
        not a wrong number a reader can compare, not a named refusal they can
        act on, but silence. `model.list_append_overflow_message` (shared with
        arm64, so the two machines cannot name this limit differently) is
        written to fd 2 first, through `write(2)`, and then the program stops.

        Returns 0, this model's `None`; `list.append` returns None, and
        returning the new count would be a value Python does not have."""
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
                f"list.append() is not lowered on the formal x86-64 path: a "
                f"list blob lives in the frame, so the room an append needs "
                f"has to be known when the list is built. This one is not "
                f"(the receiver is not a list literal this function appends "
                f"to, or it is also bound to something that is not a list)")
        base, count = room
        cap = base + count
        self._push_slot(Reg.RAX)
        self._emit_expr(recv)                      # RAX = base
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._push_slot(Reg.R11)                   # [rsp] = base
        self._emit_expr(args[0])                   # RAX = value
        self._push_slot(Reg.RAX)                   # [rsp] = value
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        dup = f"{fn}_appdup{wid}"
        if distinct:
            self._require_set_word_element(args[0], recv)
            # `_emit_set_contains` clobbers R10/R11, so the operands come
            # from the stack slots into registers it leaves alone.
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))   # value
            self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))  # base
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RDI, 0))    # count
            self._emit_set_contains(Reg.RDI, Reg.R8, Reg.RAX, Reg.R9,
                                    self._key_is_compared_by_text(recv, args[0]))
            self.asm.emit(encode_test_r64_r64(Reg.R9, Reg.R9))
            self._emit_jcc(COND_NE, dup)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))   # value
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 16))  # base
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.R11, 0))   # count
        self.asm.emit(encode_cmp_r64_imm32(Reg.R8, cap))
        self._emit_setcc_bool(Reg.R8, "setae")
        oob = f"{fn}_appoob{wid}"
        ok = f"{fn}_appok{wid}"
        self._emit_jcc_bool(Reg.R8, COND_NE, oob)
        self._emit_jmp(ok)          # in range: skip the exit
        self.asm.label(oob)
        self._emit_stop_diagnostic(
            M.list_append_overflow_message(
                recv.name if isinstance(recv, F.IdentExpr) else "<expr>", cap))
        self._emit_call_exit(1)
        self.asm.label(ok)
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.R11, 0))   # count again
        # The slot is at the RECEIVER's own element stride, and the store is the
        # width that stride implies: a byte blob appends a BYTE, so the value is
        # narrowed by the store itself — the same pairing the subscript store
        # makes, and the same reason a `UInt8` pointee store truncates rather
        # than widening into the next element.
        stride = M.blob_elem_stride(self._expr_str_kind(recv))
        self._emit_elem_addr(Reg.R11, Reg.R8, Reg.RDI,
                             header=M.BLOB_HEADER_BYTES,
                             scale=M.walk_shift(False, stride))
        if stride == M.BYTE_ELEM_STRIDE:
            self.asm.emit(encode_mov_rm8_r8(Reg.RDI, 0, Reg.R10))
        else:
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R10))  # value
        self.asm.emit(encode_add_r64_imm32(Reg.R8, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R8))    # count = n+1
        self._pop_slot(Reg.RAX)
        self._pop_slot(Reg.RAX)
        self._pop_slot(Reg.RAX)
        if distinct:
            done = f"{fn}_appdone{wid}"
            self._emit_jmp(done)
            self.asm.label(dup)          # already a member: unwind, store nothing
            self._pop_slot(Reg.RAX)
            self._pop_slot(Reg.RAX)
            self._pop_slot(Reg.RAX)
            self.asm.label(done)
        self._emit_mov_imm(Reg.RAX, 0)             # None

    def _emit_list_clear(self, e) -> None:
        """`xs.clear()` — store 0 at the blob's count, which empties it.

        ONE store, and that is the whole difference from `append`: there is no
        capacity to know (an append has to know there is room, an empty needs
        none), no element type to agree on, and no traversal. The blob is
        `[count][elem0]…` and a list value IS its address, so this is the word
        `len` of the same receiver reads — which is why the guard is a KIND and not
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
        `list.clear` returns None and nothing in the language can tell that from a
        zero."""
        if list(e.args) or e.kwargs:
            raise CodegenError(
                f"list.clear() takes no arguments on this path "
                f"(got {len(e.args) + len(e.kwargs)})")
        recv = e.func.obj
        self._emit_expr(recv)                              # RAX = the blob base
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))    # R11 = base
        self._emit_mov_imm(Reg.R8, 0)                      # R8 = 0
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R8))   # [R11+0] = 0
        self._emit_mov_imm(Reg.RAX, 0)                     # None

    def _conversion_operand_is_text(self, operand) -> object:
        """True / False / None: does this conversion's operand hold text.

        The three-way answer `model.int_parse_lowering` and
        `model.printf_text_conversion_refusal` are both written against, asked
        here through `model.string_operand_is_string` so that the string reader
        is `_expr_str_kind`'s — the flow-sensitive one that tracks what THIS
        function's emission has bound, a parameter's annotation and a
        `comptime` binding included.

        `None` is the permissive direction and is the whole reason `int(n)` keeps
        working: an unannotated parameter is a word this build cannot classify,
        and reading "not known to be text" as text would parse a number as
        digits.
        """
        if M.string_operand_is_string(self._expr_str_kind(operand)):
            return True
        return None

    def _emit_int_parse(self, text_expr, base: int) -> None:
        """`int(s, base)` — `strtoll(s, &end, base)`, and the `end` is checked.

        The arm64 twin (`ARM64Codegen._emit_int_parse`), on the same decision
        from `formal/model.py` and the same message, and the steps are the same
        four because they are the four things CPython's `int(s)` asks:

        1. `strtoll(s, &end, base)` — libc, already on this link line for
           `strlen` and `strncmp`, and the answer is a machine word, which is
           what a formal value already is, so nothing new is stored;
        2. `end == s` means no digit was consumed, and CPython raises rather
           than answering 0;
        3. `*end` past any TRAILING whitespace is a NUL when the whole string was
           consumed, and CPython accepts the padding (`int("  41  ")` is 41), so
           the run is measured with `strspn` over `model.C_WHITESPACE`;
        4. otherwise the program stops with a named message on fd 2, because a
           silent `exit(1)` is the worst of the three answers this path can give
           (`_emit_list_append`'s docstring is the argument) and because 0 is not
           available as the answer — `int("0")` is 0.

        32 bytes of frame below RSP, as a multiple of 16 so RSP is still aligned
        at each call, which is the SysV requirement and the same reason every
        other RSP movement here is. `[rsp+0]` the string, `[rsp+8]` the `endptr`
        `strtoll` writes and `[rsp+16]` the value it returns.

        The `end == s` comparison is 64-bit and through a REGISTER: two pointers
        four bytes apart compare equal as bytes, so a byte-width test would call
        `int("4x1")` … fine and `int("xy")` … not, which is not a rule.

        `model.int_parse_overflow_refusal` is asked before anything is emitted,
        and it is the THIRD thing this parse gets wrong that `strtoll` cannot
        report: a string whose value does not fit comes back CLAMPED to
        `LLONG_MAX` with `errno = ERANGE`, the endptr is at the end of the
        string, and both of the checks below therefore pass — so the clamped
        word is the answer. Measured: `int("9223372036854775808")` printed
        `-1`, exit 0, nothing on stderr, on BOTH backends. The decision and the
        message are `model.py`'s so this backend cannot word it differently.
        """
        reason = M.int_parse_overflow_refusal(
            M.fold_literal_expr(text_expr), base)
        if reason:
            raise CodegenError(reason)
        self._while_counter += 1
        trap = f"{self.func_name}_ip{self._while_counter}_trap"
        endl = f"{self.func_name}_ip{self._while_counter}_end"
        self.asm.emit(encode_sub_r64_imm32(Reg.RSP, 32))
        self._emit_expr(text_expr)                       # RAX = s
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RAX))
        # An expression's result is in RAX; SysV's first INTEGER argument is in
        # RDI, and arm64 needing nothing here (X0 is both) is exactly why this
        # line was missing until the program faulted.
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_lea_r64_rm64(Reg.RSI, Reg.RSP, 8))   # &end
        self._emit_mov_imm(Reg.RDX, base)
        self._emit_mov_imm(Reg.RAX, 0)   # AL = 0 vector registers (varargs)
        self._emit_extern_call("strtoll")
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 16, Reg.RAX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 8))     # RCX = end
        self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSP, 0))     # RDX = s
        self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.RDX))
        self.asm.emit(encode_je_rel8(0))
        self.asm.emit_label_rel8(trap, here_offset=-1)
        # The POINTER to the remainder, not the byte at it: `strspn` takes
        # a `const char *`. arm64 gets this for free (X0 already holds it).
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RCX))         # RDI = end
        self.asm.emit(encode_lea_r64_rip(Reg.RSI, 0))
        self.asm.emit_label_rip(self._intern_string(M.C_WHITESPACE),
                                here_offset=-4)
        self._emit_mov_imm(Reg.RDX, 0)
        self._emit_extern_call("strspn")                            # RAX = run
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 8))
        self.asm.emit(encode_add_r64_r64(Reg.RCX, Reg.RAX))
        # ONE BYTE, not eight: `*past` is a NUL when the string was consumed, and
        # an 8-byte load there has the NUL in its low byte and whatever follows
        # the string in the other seven, so the word is non-zero and every parse
        # of a valid string stops.
        self.asm.emit(encode_movzx_r64_rm8(Reg.RCX, Reg.RCX, 0))
        self.asm.emit(encode_test_r64_r64(Reg.RCX, Reg.RCX))
        self.asm.emit(encode_jne_rel8(0))
        self.asm.emit_label_rel8(trap, here_offset=-1)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 16))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, 32))
        if self.python_source:                      # the trap is longer
            self._emit_jmp(endl)
        else:
            self.asm.emit(encode_jmp_rel8(0))
            self.asm.emit_label_rel8(endl, here_offset=-1)
        self.asm.label(trap)
        self._emit_stop_diagnostic(M.int_parse_trap_message(base))
        if self.python_source:
            self.asm.emit(encode_mov_r64_rm64(Reg.RBX, Reg.RSP, 0))
            self._say_text("ValueError: invalid literal for int() with base "
                           f"{base}: ", Reg.RBX)
        self._emit_call_exit(M.SHIFT_TRAP_STATUS)
        # ONCE, and the arm64 twin is the reason to say so: this carried a
        # second, identical `self.asm.label(endl)` from the commit that added the
        # parse (`05d720ef`), and the assembler's own duplicate-label check then
        # refused every x86-64 image containing an `int(...)` — so the whole
        # parse was arm64-only and it read as a LIMIT rather than as the internal
        # error it was ("label 'main_ip1_end' is defined twice, at 0x... and at
        # 0x...", a sentence naming a label and naming no construct). Measured on
        # `print(int("12"))`: arm64 printed 12, x86-64 refused. Both labels were
        # at the same offset, so dropping the duplicate moves no branch;
        # `test_formal_x86_64_parity.py`'s `int_parse_*` rows are the pin.
        self.asm.label(endl)

    def _emit_stop_diagnostic(self, text: str, saving=None) -> None:
        """`write(2, text, len)` — say WHAT was hit before stopping.

        Named for what it is: it was `_emit_overflow_diagnostic` while only the
        integer-overflow trap used it, and six other bounded stops use it too —
        a dict with no room for its key, a blob past its frame reservation, an
        int parse, a division by zero — none of which is an overflow.  A name
        describing one of seven call sites is how the eighth gets its own copy.

        The arm64 twin of this (`ARM64Codegen._emit_stop_diagnostic`), on
        the same message from `formal/model.py`, and for the same reasons: the
        two architectures printing two different sentences for one limit is how
        a reader ends up looking for a construct one of them invented, and a
        bare `exit(1)` was the worst answer this backend could give.

        RAX/RCX/RDX/R8/R9/R10/R11 are all caller-saved and dead on this path —
        the out-of-range branch discards the base and the value — so the whole
        System V argument triple can be set without saving anything. RSP is
        already 16-byte aligned (the append's own pushes are a multiple of it)
        and is left where it was, so the pushed base and value stay readable
        past the call.

        **The length is `M.diagnostic_length(text)` and not `len(text)`**, which
        is arm64's fix and the same defect: a `write` length is a BYTE count, a
        message is a Python `str`, and every non-ASCII character is a byte the
        program never wrote. Measured on this tree before the fix, both
        architectures wrote 774 of the list-append message's 778 bytes and
        stopped mid-word. One shared reader for both emitters, so the two
        machines cannot write a different number of bytes of the same sentence,
        and `test_formal_run.py`'s `STDERR_EXACT_CASES` is the row that keeps
        it honest."""
        if self.python_source and not text.endswith("\n"):
            text += "\n"
        if saving is not None and self.python_source:
            self.asm.emit(encode_mov_r64_r64(Reg.RBX, saving))
        self.asm.emit(encode_lea_r64_rip(Reg.RSI, 0))
        self.asm.emit_label_rip(self._intern_string(text), here_offset=-4)
        self._emit_mov_imm(Reg.RDI, 2)                 # fd = stderr
        # The interned blob is UTF-8 + NUL, so this is the BYTE count and not
        # `len(text)`; see `model.diagnostic_length` for the truncation the
        # character count caused on a non-ASCII message.
        self._emit_mov_imm(Reg.RDX, M.diagnostic_length(text))   # length
        self._emit_mov_imm(Reg.RAX, 0)                 # AL = 0 (not varargs)
        self._emit_extern_call("write")

    def _emit_blob_growth_guard(self, what: str, total_reg, capacity: int,
                                tag: str) -> None:
        """Stop the program LOUDLY when a blob-producing site's run-time element
        total is past the reservation it made — the ONE guard for `a + b` and
        `xs * n`, and the x86-64 twin of
        `ARM64Codegen._emit_blob_growth_guard`.

        **This backend had a guard on `+` and none on `*`, and the one it had
        was a SILENT `exit(1)`.** Three defects, one cause: each site reserved a
        static estimate (`_blob_site_growth`, clamped to the frame's remaining
        blob area) and then copied a run-time element count into it, and the
        count comes from the operands' own `[count]` header words, which no pass
        over the source can read. Measured before the change: the
        `for i in range(16000): s = s + [1]` program built, ran, and `exit(1)`
        having printed nothing — so even where the check existed, a program
        whose only symptom was that it stopped. arm64 had no check at all on any
        of its three sites and printed `len=16001` after writing 16001 elements
        into a 65-element region.

        The stop is loud for the reason `list_append_overflow_message` gives: a
        program that only stopped, with nothing on either stream, is the worst
        of the three answers this backend can give.
        `model.blob_growth_overflow_message` is shared with arm64 so the two
        machines cannot name this limit differently — and it is a SIBLING of the
        append message rather than that message, because the two bounds are
        different facts (an append's capacity is the number of append SITES;
        this one's is a static estimate of the element total).

        Emitted HERE, in front of the copy loops rather than as a branch to a
        block at the end of the site: the check has to be the last thing before
        anything is written into the destination, and a forward branch to a
        trailing block would put the loops inside the guarded region. This form
        is a forward conditional branch OVER the diagnostic-and-exit, so the
        not-taken path is the code that follows and the taken path never
        returns.

        Unsigned (`COND_BE`), which is right: both sides are element COUNTS read
        from count words, so a negative one is not a case. The reservation is
        materialised into R11 and compared register-to-register rather than as a
        `cmp r64, imm32`, because the reservation can be any size the frame
        allows and the immediate form's range would make the guard silent for
        every large reservation — exactly the programs whose estimate is most
        likely to be low. R11 is free here (the copy loops use R10 and RAX) and
        `_emit_stop_diagnostic` below sets up its own argument registers.

        `total_reg` holds the element total the caller computed — `nL + nR` for
        a concatenation, `nL * count` for a repetition — and the caller computes
        it into a register other than RAX only where RAX is the RESULT register
        of the emitter, which is why `_emit_list_concat` keeps RAX.

        `tag` is per-SITE (`cat`/`rep`) rather than a bare counter so a program
        with two concatenations gets two distinct labels and a reader
        disassembling it can tell which site a diagnostic came from.
        """
        self._emit_mov_imm(Reg.R11, capacity)
        self.asm.emit(encode_cmp_r64_r64(total_reg, Reg.R11))
        self._while_counter += 1
        ok = f"{self.func_name}_{tag}ok{self._while_counter}"
        self._emit_jcc(COND_BE, ok)                     # fits → skip the block
        self._emit_stop_diagnostic(
            M.blob_growth_overflow_message(what, capacity))
        self._emit_call_exit(1)
        self.asm.label(ok)

    def _emit_file_write(self, e) -> None:
        """`f.write(s)` — `write(fd, s, strlen(s))` through the C library.

        `open(...)` on this path is already the C library's `open` (left to
        the extern path, which is right for it), so the receiver of a file
        method IS a descriptor. The length has to be computed, because a
        `char *` here has no header — the same reason `len()` of a string is
        refused."""
        args = list(e.args)
        if len(args) != 1:
            raise CodegenError(
                f"file.write() takes exactly one argument on this path "
                f"(got {len(args)})")
        self._emit_expr(e.func.obj)                # RAX = fd
        self._push_slot(Reg.RAX)                   # [rsp] = fd
        self._emit_expr(args[0])                   # RAX = string
        # An expression leaves its value in RAX; the first argument register
        # is RDI. AL has to be zeroed for a variadic callee, which means after
        # the value is safely in its slot.
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._push_slot(Reg.RAX)                   # [rsp] = string
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("strlen")           # RAX = length
        self._push_slot(Reg.RAX)                   # [rsp] = length
        # Three values, three slots: [rsp] length, [rsp+16] string,
        # [rsp+32] descriptor. The descriptor is the DEEPEST of the three
        # because the string was pushed after it.
        self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSP, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 16))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 32))
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("write")
        self._pop_slot(Reg.RAX)
        self._pop_slot(Reg.RAX)
        self._pop_slot(Reg.RAX)

    def _emit_file_close(self, e) -> None:
        """`f.close()` — the C library's `close` on the descriptor."""
        if e.args:
            raise CodegenError(
                f"file.close() takes no arguments on this path "
                f"(got {len(e.args)})")
        self._emit_expr(e.func.obj)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("close")

    def _emit_file_read(self, e) -> None:
        """`f.read()` — the whole remaining contents, as text.

        The arm64 twin's shape, in this backend's idiom: `read(2)` in a loop
        into a doubling buffer (`malloc`/`realloc`), NUL-terminated and
        handed back as the `char *` a string is here. A short read is not
        end-of-file (a pipe may deliver less than asked), so the loop runs
        until `read` answers 0 or a negative — an unreadable descriptor
        therefore answers what has accumulated (the empty string when
        nothing has), never a raise this path cannot make, exactly as
        `_emit_open` answers -1 for a failed open. A `malloc` failure
        answers the interned empty string; a `realloc` failure keeps the
        old buffer and stops. The descriptor guard is
        `VALUE_METHOD_RECEIVERS`'s, asked before this arm is reached.

        Four slots are pushed once and addressed from RSP throughout —
        [rsp] capacity, [rsp+16] total, [rsp+32] buffer, [rsp+48] descriptor
        (16-byte slots, `_SLOT` — `_push_slot` reserves sixteen bytes a
        push, as `_emit_file_write`'s three slots already rely on; deepest
        first as pushed) — so the loop's state survives every call
        in caller-saved registers. The invariant the buffer rests on:
        allocation is always at least `capacity + 1`, so the terminating
        NUL at `buf[total]` with `total == capacity` is in bounds.
        """
        if e.args or e.kwargs:
            raise CodegenError(
                f"file.read() takes no arguments on this path — the whole "
                f"remaining contents or nothing (got {len(e.args)} "
                f"argument(s)); ask for a byte count by reading the "
                f"descriptor with the C library's read(2) through an "
                f"external call instead")
        self._if_counter += 1
        rid = self._if_counter
        loop_label = f"{self.func_name}_fileread{rid}_loop"
        chunk_label = f"{self.func_name}_fileread{rid}_chunk"
        done_label = f"{self.func_name}_fileread{rid}_done"
        empty_label = f"{self.func_name}_fileread{rid}_empty"
        self._emit_expr(e.func.obj)                # RAX = fd
        self._push_slot(Reg.RAX)                   # deepest: descriptor
        self._emit_mov_imm(Reg.RAX, 0)
        self._push_slot(Reg.RAX)                   # buffer (placeholder)
        self._push_slot(Reg.RAX)                   # total = 0
        self._emit_mov_imm(Reg.RAX, 256)
        self._push_slot(Reg.RAX)                   # capacity
        # [rsp] cap, [rsp+16] total, [rsp+32] buf, [rsp+48] fd.
        self._emit_mov_imm(Reg.RDI, 257)
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("malloc")           # RAX = buf
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_jcc(COND_E, empty_label)
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 32, Reg.RAX))
        self.asm.label(loop_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 16))   # total
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 0))    # cap
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R11))
        self._emit_jcc(COND_NE, chunk_label)
        # Grow: realloc(buf, 2*cap + 1).
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 32))   # buf
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))    # cap
        self.asm.emit(encode_add_r64_r64(Reg.RSI, Reg.RSI))        # 2*cap
        self.asm.emit(encode_add_r64_imm32(Reg.RSI, 1))            # +1
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("realloc")
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_jcc(COND_E, done_label)
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 32, Reg.RAX))   # buf
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))    # cap
        self.asm.emit(encode_add_r64_r64(Reg.R10, Reg.R10))        # cap *= 2
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.R10))
        self.asm.label(chunk_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 48))   # fd
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 32))   # buf
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 16))   # total
        self.asm.emit(encode_add_r64_r64(Reg.RSI, Reg.R10))        # buf+total
        self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSP, 0))    # cap
        self.asm.emit(encode_sub_r64_r64(Reg.RDX, Reg.R10))        # cap-total
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("read")                             # RAX = n
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_jcc(COND_LE, done_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 16))   # total
        self.asm.emit(encode_add_r64_r64(Reg.R10, Reg.RAX))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 16, Reg.R10))
        self._emit_jmp(loop_label)
        self.asm.label(empty_label)
        self._emit_expr(F.StringLiteral(value=""))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 32, Reg.RAX))   # buf = ""
        self.asm.label(done_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))   # buf
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 16))   # total
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.emit(encode_mov_rm8_r8_idx(Reg.RAX, Reg.RCX, Reg.R11))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))   # result
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)

    def _emit_open(self, e) -> None:
        """`open(path, mode)` — the C library's `open(2)`.

        The mode is a Python spelling and the C function wants a flag word, so
        the translation happens here: passing the mode STRING as the flags word
        is not a wrong answer, it is a wrong SYSTEM CALL.

        A descriptor is returned whatever happens, and a failure is NOT turned
        into an exit: the language raises for it and this model cannot raise
        from inside a call, so a program that checks the descriptor sees -1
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
                    f"x86-64 path (got {type(mode_arg).__name__}): a string "
                    f"is a bare char * and the flags word is built before the "
                    f"call is emitted")
            mode = mode_arg.value
        flags = M.OPEN_FLAGS.get(mode)
        if flags is None and mode.endswith("+"):
            base = M.OPEN_FLAGS.get(mode[:-1])
            flags = None if base is None else base | M.OPEN_READ_WRITE
        if flags is None:
            raise CodegenError(
                f"open(): mode {mode!r} is not lowered on the formal x86-64 "
                f"path (supports {', '.join(sorted(set(M.OPEN_FLAGS)))}, each "
                f"with an optional trailing '+')")
        self._emit_expr(args[0])                   # RAX = path
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))   # RDI = path
        self._emit_mov_imm(Reg.RSI, flags)         # RSI = flags
        self._emit_mov_imm(Reg.RDX, M.OPEN_CRE_MODE)   # RDX = mode
        self._emit_mov_imm(Reg.RAX, 0)
        self._emit_extern_call("open")

    def _emit_range_list(self, rargs: list) -> None:
        """`_emit_range_blob` out of the container context: the `+` in
        `[i for i in range(n + 1)]` adds two numbers."""
        saved, self._container_ctx = self._container_ctx, 0
        try:
            self._emit_range_blob(rargs)
        finally:
            self._container_ctx = saved

    def _emit_range_blob(self, rargs: list) -> None:
        """`range(a[,b[,step]])` as a VALUE → a list blob in RAX.

        The element count is computed at run time (the bounds can be
        variables), but the reservation cannot be — a blob is a fixed-size
        frame object, and a nested container emitted while filling it must
        land above the whole thing. So the reservation is the exact count when
        every bound is a literal and a fixed cap otherwise, and the runtime
        count is checked against it: too many elements exits(1) rather than
        running past the blob area into the spill slots."""
        start_e, stop_e, step_e = _range_info(rargs)
        statics = [self._static_int(e) for e in (start_e, stop_e, step_e)]
        exact = None
        if all(v is not None for v in statics):
            start, stop, step = statics
            if step == 0:
                raise CodegenError("range() step must not be zero")
            span = (stop - start) if step > 0 else (start - stop)
            exact = max(0, (span + abs(step) - 1) // abs(step))
        cap = exact if exact is not None else 64
        offset = self._reserve_blob(8 + 8 * cap, "a range() literal")

        # R10 = start, R11 = step, RAX = stop; count goes in R9. The first two
        # wait on the stack: evaluating the next one can use any scratch
        # register, as the comparison in `range(a if a < b else b)` does.
        self._emit_expr(start_e)
        self._push_slot(Reg.RAX)
        self._emit_expr(stop_e)
        self._push_slot(Reg.RAX)
        self._emit_expr(step_e)
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._pop_slot(Reg.RAX)
        self._pop_slot(Reg.R10)
        # Unique per emission: a second range() in the same function would
        # otherwise reuse these names, and the label table keeps only the LAST
        # definition — so the first fill loop's backward branch would resolve
        # to the second one.
        self._while_counter += 1
        rid = self._while_counter
        zero_label = f"{self.func_name}_rz{rid}"
        div_label = f"{self.func_name}_rd{rid}"
        ok_label = f"{self.func_name}_rok{rid}"
        fill_label = f"{self.func_name}_rfill{rid}"
        done_label = f"{self.func_name}_rdone{rid}"
        abs_label = f"{self.func_name}_rabs{rid}"
        spanok_label = f"{self.func_name}_rspanok{rid}"
        if self.python_source and exact is None:
            self._emit_no_zero_step(Reg.R11)
        self.asm.emit(encode_test_r64_r64(Reg.R11, Reg.R11))
        self._emit_jcc_bool(Reg.R11, COND_E, zero_label)
        # Directional span: stop-start for a positive step, start-stop for a
        # negative one. It used to be negated only when the step was a literal
        # negative, so a descending range whose step came from a name computed
        # a negative span, and an empty range in either direction did too; the
        # unsigned divide below then read either as an enormous count and the
        # cap check exited(1) on a range CPython calls empty. The sign is a
        # runtime fact about R11, so the negate is conditional on it here.
        self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.R10))
        self.asm.emit(encode_test_r64_r64(Reg.R11, Reg.R11))
        self._emit_jcc(COND_GE, spanok_label)
        self.asm.emit(encode_neg_r64(Reg.RAX))
        self.asm.label(spanok_label)
        # A non-positive directional span is an empty range, not a huge one:
        # clamp it to the zero count through the same label the zero-step
        # check lands on after its own refusal branch is passed.
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_jcc(COND_LE, zero_label)
        # count = ceil(span / |step|). |step| has to be computed as a
        # CONDITIONAL negate, not an unconditional one: NEG of 1 is
        # 0xFFFF_FFFF_FFFF_FFFF, and `span + |step| - 1` then wraps, so the
        # divide yields 0 and the list comes out empty. R11 keeps the SIGNED
        # step for the fill below.
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RAX))
        self.asm.emit(encode_mov_r64_r64(Reg.R8, Reg.R11))
        self.asm.emit(encode_test_r64_r64(Reg.R8, Reg.R8))
        # The rid-suffixed `abs_label` above, and NOT a bare `_rabs`: the
        # label table keeps one address per NAME, so a shared name silently
        # re-points every earlier `jge` at the LAST range()'s block — and that
        # block ends in `jmp <that range's div_label>`, so the earlier range's
        # control flow continues into the later one's materialization. Its blob
        # is then never built, its base never stored, and the loop that meant
        # to walk it walks a register nothing wrote. Two `range()` calls in one
        # function is what it takes: a nested comprehension whose inner
        # iterable is a range() is the shape that has both.
        self._emit_jcc(COND_GE, abs_label)
        self.asm.emit(encode_neg_r64(Reg.R8))
        self.asm.label(abs_label)
        self.asm.emit(encode_add_r64_r64(Reg.R9, Reg.R8))
        self.asm.emit(encode_sub_r64_imm8(Reg.R9, 1))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R9))
        self.asm.emit(encode_xor_edx_edx())
        self.asm.emit(encode_div_r64(Reg.R8))
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RAX))
        self._emit_jmp(div_label)
        self.asm.label(zero_label)
        self._emit_mov_imm(Reg.R9, 0)
        self.asm.label(div_label)
        # Cap check: the reservation is `cap` elements.
        self.asm.emit(encode_cmp_r64_imm32(Reg.R9, cap))
        self._emit_jcc(COND_BE, ok_label)
        self._emit_call_exit(1)
        self.asm.label(ok_label)
        self._emit_blob_base(offset, Reg.RDI)
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R9))
        # Fill: out[1+j] = start + j*step, walking the source by 8*|step| is
        # not possible (the step is a runtime value), so compute each element.
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RDI))
        self.asm.emit(encode_add_r64_imm32(Reg.RCX, 8))
        self._emit_mov_imm(Reg.R8, 0)
        self.asm.label(fill_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R8, Reg.R9))
        self._emit_jcc(COND_AE, done_label)
        # value = start + j*step. The product goes in RAX, NOT in R8: the
        # two-operand `imul R8, R11` replaced the index j with j*step, and the
        # `add R8, 1` below then advanced it by the product — right only for
        # step 1 (where j*1 + 1 == j + 1), an endless overrun past the blob
        # for step -1 (SIGSEGV), and skipped, unwritten elements — read back
        # as garbage past the ones it did write — for every other step. It
        # was unreachable while a range held in a name was refused for its
        # kind; the conformance `range` group caught it the moment `len(r)`
        # and `r[i]` could read one.
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        self.asm.emit(encode_imul_r64_r64(Reg.RAX, Reg.R11))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R10))
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.R8, 1))
        self._emit_jmp(fill_label)
        self.asm.label(done_label)
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDI))

    def _is_string_subscript(self, obj) -> bool:
        """True when `obj` is known to hold a string (char*) address, so a
        subscript is a byte load rather than a list index.

        The same one-authority rule as the arm64 backend's, and for the same
        reason: the flow-sensitive `_string_vars` map only ever sees a BINDING
        statement, so a `String`-annotated PARAMETER was missing from it while
        the whole-function `ValueKinds` — which `_expr_str_kind` falls back to —
        knows. The same name was then a `char *` to `len` and a list blob to
        this predicate, and the blob path bounds-checks against the first eight
        CHARACTERS of the string. See
        “`s[i]` on a `String`-annotated PARAMETER reads the blob's count field”.
        """
        if isinstance(obj, F.StringLiteral) or M.key_is_text(obj):
            return True
        return M.string_operand_is_string(self._expr_str_kind(obj))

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
        the address, decided by `struct_is_framed(P)` from `P`'s own field list.
        Measured before it was asked: `for v in P(1, 2)` printed `v=2` on BOTH
        architectures where CPython prints `v=1` then `v=2`. The shared
        recognition is `M.framed_construction_structs`, so the name arm stays the
        holder table this method already consulted.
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

        The container family's fourth member, asked through the SAME holder
        table as `_refuse_frame_container_operand` — one recognition with two
        callers, not two recognitions. What is new is that `_emit_for_unpack`
        reads its operand exactly as the other four container lowerings do:
        offset 0 as the arity, `base + 8 + 8k` per target.

        `M.frame_value_expr_structs` answers it for a bare name and for a
        CONSTRUCTION of a framed struct, which is the shape that got through:
        `a, b = P(1, 2)` has no name in it for the holder table to speak about.

        `model.frame_unpack_operand_refusal` holds the measurement, and the
        x86-64 column of it is why this could not be left to arm64's fix:
        `p = P(2, 99); a, b = p` answered `a=99 b=171778048` here and
        `a=99 b=0` on arm64 — two different wrong answers to one source, both
        exit 0.
        """
        structs = M.frame_value_expr_structs(obj, self._frame_candidates,
                                             self._structs)
        if not structs:
            return
        raise CodegenError(M.frame_unpack_operand_refusal(
            M.spelled(obj), [st.name for st in structs]))

    def _refuse_non_container_operand(self, op: str, obj) -> None:
        """Raise if `obj` is a plain WORD this function bound to an integer.

        The same third arm of the container family as arm64's, asked at the
        same choke point and for the same reason: `a = 5` is neither a FRAME
        ADDRESS nor a `char *`, so nothing refused it, the blob walk read a
        count out of the integer and computed an element address of `5 + 8`.
        Measured on BOTH architectures, `a[0] = 1` builds, links and dies of
        SIGSEGV at run time with the build green. The shared text is
        `model.non_container_subscript_refusal`, so the two architectures
        cannot describe one construct differently — and cannot disagree about
        WHICH bases qualify, which is the half that is a language question
        rather than a wording one.

        BARE NAME ONLY, for the reason `_refuse_frame_container_operand` above
        gives, and the kind is read from `own_shape_kind` rather than from
        `_expr_str_kind`: `INT_KIND` is the model's DEFAULT for a word, so a
        parameter, a call result and a loop variable all carry it while being
        containers, and reading it as a claim refuses `for row in rows: row[0]`.
        arm64's copy of this docstring has the measured table.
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
        to by design.** `_refuse_frame_container_operand` and
        `_refuse_non_container_operand` are BARE-NAME-only, each saying why:
        `h.x` is a 64-bit field and reading it as a blob is what a declared
        `List` field is FOR. That is right about a field whose declared type
        says nothing, and it is why `s.n[0]` on `s.n: Int` reached the blob walk
        and SEGVED (exit 139) here while arm64 refused the same file with a
        sentence about a node the source never wrote. Its operand need not be a
        NAME at all, which is why it is asked of any expression where the first
        two are asked of a bare one.

        `M.scalar_container_base_evidence` is the whole of the decision and
        `M.scalar_container_base_refusal` the whole of the wording, so the two
        architectures cannot describe one construct differently — nor disagree
        about WHICH bases qualify, which is the half that is a language
        question rather than a wording one. That reader also carries the corpus
        census that says the gate is the KIND and that `None` stays out of it —
        which is why this asks `_expr_str_kind` and not `own_shape_kind`: an
        unclassified field is a word this image cannot read, and refusing it
        would refuse every `h.xs[i]` on a field declared in another module.
        Growing this backend's own copy of arm64's emitter gate would have been
        half a line and is not sufficient: it makes the two agree on two of the
        three shapes and leaves the constructor-established one faulting on
        both.

        Asked at the same four choke points as its two siblings, so a read, a
        store, an augmented assignment, a slice, a membership test and a for-in
        iteration all get this answer and the two architectures cannot come to
        disagree about which bases qualify.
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
        """RAX = the ADDRESS of `obj[index]` (not its value).

        Split out so the same address computation serves a read, a store and
        an augmented assignment. A list index is bounds-checked (negative
        indices wrap like Python first, then the bound is checked); an
        out-of-range index exits(1), which is the same signal the arm64
        backend uses.

        Both refusals live HERE, and the x86-64 path had NEITHER of them, so
        `x[i, j]` and `x[k=1]` did not fail on this architecture: the first
        materialized the index tuple as a frame blob and then used that blob's
        own ADDRESS as an element index — `s[i, j]` segfaulted, and
        `a[i, j]` returned an element nobody asked for — while arm64 refused
        the first. Same language, two architectures, one crashing and one
        confidently wrong. `model.multi_index_refusal_for` is the shared text,
        so the two cannot drift again."""
        if self._expr_str_kind(e.obj) == M.TEMPLATE_KIND:
            # arm64's twin, in the same address computation both forms
            # (read/store/augmented) go through.
            raise CodegenError(M.template_subscript_refusal(e))
        obj_kind = self._expr_str_kind(e.obj)
        if M.is_template_list_kind(obj_kind):
            # A Template FIELD TUPLE: the element walk is the runtime
            # `MojoList`'s, not the frame blob's — the COUNT is the `len`
            # field at offset 8 (offset 0 is the element array's ADDRESS,
            # and a walk that read it would bounds-check against a heap
            # address and then walk the struct's words as elements), and
            # the elements hang off the `data` pointer. The blob walk below
            # is unchanged for every other base; this arm is the tuple's own
            # count/element reads and nothing else. arm64's twin emits the
            # same walk over the same two offsets.
            #
            # A STORE (and the augmented form, which stores through the
            # address computed here) is refused by name: CPython's tuple is
            # immutable (`TypeError: 'tuple' object does not support item
            # assignment`), and the runtime's tuple is freshly built by the
            # field read — writing into it would corrupt the Template's own
            # arrays, which the record reads borrow. The augmented and del
            # statements ask this at their own level too (they reach the
            # address without `for_store`), so the three forms cannot
            # diverge.
            if for_store:
                raise CodegenError(M.template_list_refusal(e, "stored into"))
            self._sub_width = 8
            self._sub_signed = False
            self._emit_expr(e.obj)                # RAX = the MojoList *
            self._push_slot(Reg.RAX)              # base
            self._emit_expr(e.index)
            self._pop_slot(Reg.R11)               # R11 = base
            self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.R10, 8))
            # R11 = the tuple's `len` — offset 8, not the blob's offset 0.
            self._emit_bounds_check(
                Reg.RAX, Reg.R11,
                M.subscript_out_of_range_message(
                    M.spelled(e), M.subscript_container_name(e.obj, obj_kind)),
                LW.out_of_range(e.obj, self._sequence(e.obj),
                                for_store or self._storing_at)
                if self.python_source else None)
            # The elements hang off the `data` pointer (offset 0), not
            # inline after a header: the same indirection `_emit_for_list`'s
            # Template-iterable arm makes, and the word stride is the
            # element stride (`walk_shift` of 8).
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.R10, 0))
            self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RAX,
                                 header=0, scale=M.walk_shift(False, 8))
            return
        if self._is_template_conversion_value(e.obj):
            # arm64's twin of the conversion-subscript guard: a subscript
            # of the conversion text (direct or via a marked name) is a
            # None-or-character question — CPython's `None` has no
            # subscript and `'r'[0]` is a string, while the text here
            # would answer the byte of `"None"`. Measured before the
            # guard: `printf("%s", c[0])` built and segfaulted in
            # `strlen` on both architectures, and `c[0] = 65` overwrote
            # the helper's buffer. Read, store and augmented all pass
            # here; a slice keeps the generic string-slice refusal.
            raise CodegenError(M.template_conversion_refusal(
                e.obj, "subscripted"))
        self._refuse_frame_container_operand("a subscript", e.obj)
        self._refuse_scalar_container_operand("a subscript", e.obj)
        self._refuse_non_container_operand("a subscript", e.obj)
        self._sub_width = 8
        self._sub_signed = True
        if M.is_external_call_template(e):
            # The twin of arm64's check, and the same reasoning: `M.iter_nodes`
            # has no parent, so `M.multi_index_refusal_for` cannot tell a
            # template applied as a callee (lowered) from the same template
            # read as a value (not lowerable).  `_emit_call` intercepts the
            # callee form before any address is computed, so getting here means
            # the source used it as a value — and there is no such value.
            raise CodegenError(M.external_call_value_refusal(
                M.external_call_spelling(e)))
        if e.attrs is not None:
            raise CodegenError(
                "type-parameter subscript [...] is not supported on the "
                "formal x86-64 path")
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
        if self._is_dict_subscript(e.obj):
            self._emit_dict_lookup_addr(e, store=for_store)
            return
        # arm64's twin of the same refusal, asked at the same point in the same
        # dispatch: a string index against a base whose shape nothing states,
        # which is neither the dict KEY scan nor a byte offset into a `char *`.
        # See
        # “FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”.
        why = M.unstated_base_string_index_refusal(
            False, self._expr_str_kind(e.obj), self._expr_str_kind(e.index),
            M.spelled(e.obj), M.spelled(e.index))
        if why is not None:
            raise CodegenError(why)
        try:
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
            ch_fold_pre = M.string_element_fold(e.obj, e.index, _text_of)
            if ch_fold_pre is None and isinstance(e.obj, F.IdentExpr):
                try:
                    name = e.obj.name
                    tcv = None
                    if name in self._text_vals():
                        cv = self._text_vals()[name]
                        tcv = M.string_literal_text(cv) or _text_of(cv)
                    if tcv is not None:
                        if isinstance(e.index, F.IntLiteral):
                            k = int(e.index.value)
                            if k < 0: k += len(tcv)
                            if 0 <= k < len(tcv): ch_fold_pre = tcv[k]
                        elif isinstance(e.index, F.UnaryOp) and getattr(e.index, "op", None) == "-" and isinstance(getattr(e.index, "operand", None), F.IntLiteral):
                            k = -int(e.index.operand.value)
                            if k < 0: k += len(tcv)
                            if 0 <= k < len(tcv): ch_fold_pre = tcv[k]
                except Exception:
                    pass
            if ch_fold_pre is not None and (self._is_string_subscript(e.obj) or isinstance(e.obj, F.StringLiteral) or isinstance(e.obj, F.IdentExpr)):
                self._emit_expr(F.StringLiteral(ch_fold_pre))
                return
        except Exception:
            pass
        self._emit_expr(e.obj)
        self._push_slot(Reg.RAX)                    # base
        self._emit_expr(e.index)
        self._pop_slot(Reg.R11)                     # R11 = base
        if self._is_string_subscript(e.obj):
            # A string INDEX would make this `s + i` with two addresses.
            ireason = M.string_index_refusal(
                self._expr_str_kind(e.obj), self._expr_str_kind(e.index),
                M.spelled(e.index))
            if ireason is not None:
                raise CodegenError(ireason)
            try:
                def _text_of(a):
                    t = self._printf_arg_text(a)
                    if t is not None:
                        return t
                    try:
                        if isinstance(a, F.IdentExpr):
                            nm = a.name
                            if nm in self._text_vals():
                                cv = self._text_vals()[nm]
                                t2 = M.string_literal_text(cv)
                                if t2 is not None: return t2
                                t2 = self._printf_arg_text(cv)
                                if t2 is not None: return t2
                    except Exception:
                        pass
                    return None
                ch_fold = M.string_element_fold(e.obj, e.index, _text_of)
                if ch_fold is None and isinstance(e.obj, F.IdentExpr):
                    try:
                        name = e.obj.name
                        tcv = None
                        if name in self._text_vals():
                            cv = self._text_vals()[name]
                            tcv = M.string_literal_text(cv) or _text_of(cv)
                        if tcv is not None:
                            if isinstance(e.index, F.IntLiteral):
                                k = int(e.index.value)
                                if k < 0: k += len(tcv)
                                if 0 <= k < len(tcv): ch_fold = tcv[k]
                            elif isinstance(e.index, F.UnaryOp) and getattr(e.index, "op", None) == "-" and isinstance(getattr(e.index, "operand", None), F.IntLiteral):
                                k = -int(e.index.operand.value)
                                if k < 0: k += len(tcv)
                                if 0 <= k < len(tcv): ch_fold = tcv[k]
                    except Exception:
                        pass
                if ch_fold is not None:
                    try:
                        self._pop_slot(Reg.R11)
                    except Exception:
                        pass
                    self._emit_expr(F.StringLiteral(ch_fold))
                    return
            except Exception:
                pass
            why = M.string_element_refusal(e.obj, e.index, self._cur_fn,
                                           self._structs, self._functions)
            if why is not None:
                raise CodegenError(why)
            self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R11))
            self._sub_width = 1
            self._sub_signed = False
            return
        # A FRAME-valued FIELD, asked HERE — after the dict and string readings
        # above and before `subscript_base_lowering`'s blob fallback, which is
        # the only reading left at this point. `_refuse_frame_slot_element` has
        # the arithmetic and the placement argument; the short version is that
        # the blob's COUNT is offset 0 of the base, and offset 0 of a frame is
        # its first FIELD, so `w.d[0]` read `w.d` as a container and answered 4
        # where the frame held 3 in its first slot.
        self._refuse_frame_slot_element("a subscript", e.obj)
        shape, width, signed, sub_why = M.subscript_base_lowering(
            self._cur_fn, e.obj, self._structs, self._functions, self._structs,
            element_kind_ok=element_kind_ok)
        if shape is None:
            raise CodegenError(sub_why)
        if shape == "load":
            # A POINTER subscript is `base + index*width`, with NO count header
            # and no bounds check — the same question `p.value()` asks, routed
            # through the same reader, and the reason the two spellings of it
            # now agree.  Before the route existed this fell through to the blob
            # walk, whose first word of the base is a COUNT, so `p[0]` read the
            # byte at offset 0 as the element count and loaded
            # `base + 8 + 8*count`.  See
            # FORMAL_subscript_of_a_pointer_reads_a_blob_count.
            self._sub_width = width
            self._sub_signed = signed
            if width != 1:
                # The scale is emitted rather than assumed: `base + i` is right
                # for a one-byte element and is the SECOND element for any
                # other width, the same trap `model._offset_scale` refuses on
                # the dereference path.
                self.asm.emit(encode_imul_r64_r64_imm(Reg.RAX, Reg.RAX,
                                                           width))
            self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R11))
            return
        obj_kind = self._expr_str_kind(e.obj)
        self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.R11))
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.R10, 0))    # count
        # The base's KIND is read ONCE and both readers below take it from this
        # local — the stride and the word the diagnostic calls the container —
        # so a diagnostic cannot name a different container than the one whose
        # element width was emitted.  The message is handed to the check rather
        # than emitted beside it, because `bad_label` is inside the check: the
        # arm that stops is the check's, and a diagnostic emitted after the fact
        # would have to reproduce the branch to reach it.
        self._emit_bounds_check(
            Reg.RAX, Reg.R11,
            M.subscript_out_of_range_message(
                M.spelled(e), M.subscript_container_name(e.obj, obj_kind)),
            LW.out_of_range(e.obj, self._sequence(e.obj),
                            for_store or self._storing_at)
            if self.python_source else None)
        # The blob's OWN element stride, and `_sub_width` from the same number:
        # a byte blob steps one byte per element and loads a byte, and a
        # right address with a word load would read seven bytes of whatever
        # follows — a wrong answer rather than a crash, which is why the two
        # come from one line rather than from two decisions.
        stride = M.blob_elem_stride(obj_kind)
        self._sub_width = stride
        # A byte blob's element is a `UInt8`; a word blob's width is 8, where
        # the extension choice does not arise.
        self._sub_signed = False
        self._emit_elem_addr(Reg.R10, Reg.RAX, Reg.RAX,
                             header=M.BLOB_HEADER_BYTES,
                             scale=M.walk_shift(False, stride))

    def _emit_bounds_check(self, index_reg: Reg, count_reg: Reg, message: str,
                           line=None):
        """Stop with `message` unless `index_reg` is a valid element index.

        A negative index counts from the end, Python-style: it is added to
        `count`, and only then range-checked, so an index below `-count` stays
        negative and is rejected by the same unsigned comparison. The count
        register is left intact — the caller needs it for the address arithmetic
        that follows.

        **`message` is required and is the reason the stop is not silent.** This
        arm used to be a bare `exit(1)`: `a[3]` on a three-element list printed
        its two in-range lines and then stopped with nothing on stdout or stderr,
        which is the worst of the three answers this backend can give and the
        one thing every other bounded stop here (`_emit_blob_growth_guard`'s, the
        dict store's, `int()`'s) does not do. It is also invisible to a
        stdout/exit-status oracle by construction, so the memcheck sweep reported
        the row `MATCH` and the silence survived. The text comes from
        `model.subscript_out_of_range_message` so this architecture and arm64's
        say the same sentence about the same limit.

        **A string has no count header and no check**, so the caller does not
        reach here for one: reading to the NUL terminator is the answer a
        NUL-terminated read gives, and `_emit_subscript_addr` returns above the
        check for that case. That is why `count_reg` is a register and not an
        optional."""
        self._if_counter += 1
        bid = self._if_counter
        fn = self.func_name
        ok_label = f"{fn}_bnds{bid}_ok"
        bad_label = f"{fn}_bnds{bid}_bad"
        wrapped_label = f"{fn}_bnds{bid}_wrapped"
        self.asm.emit(encode_cmp_r64_imm8(index_reg, 0))
        self._emit_jcc(COND_GE, wrapped_label)
        # Python: a negative index counts from the end, i.e. it is ADDED
        # to the count (-1 + 3 == 2), not subtracted from it as an
        # absolute value (3 - 1 == 2 coincides, 3 - |−1| == 4 does not).
        # An index below -count stays negative and fails the check below.
        self.asm.emit(encode_add_r64_r64(index_reg, count_reg))
        self.asm.label(wrapped_label)
        self.asm.emit(encode_cmp_r64_r64(index_reg, count_reg))
        self._emit_jcc(COND_AE, bad_label)     # index >= count
        self._emit_jmp(ok_label)
        self.asm.label(bad_label)
        self._emit_stop_diagnostic(message)
        self._say(line)
        self._emit_call_exit(1)
        self.asm.label(ok_label)

    def _emit_subscript(self, e: F.SubscriptExpr) -> None:
        """`obj[index]` → the element (or byte, for a string) in RAX.

        The subscript's refusals are in `_emit_subscript_addr`, which this
        calls, so that the store path is covered by the same check."""
        if isinstance(e.index, F.SliceExpr):
            self._emit_slice_parts(e.obj, e.index.start, e.index.stop,
                                   e.index.step)
            return
        try:
            def _text_of(a):
                t = self._printf_arg_text(a)
                if t is not None:
                    return t
                try:
                    if isinstance(a, F.IdentExpr):
                        nm = a.name
                        if nm in self._text_vals():
                            cv = self._text_vals()[nm]
                            t2 = M.string_literal_text(cv)
                            if t2 is not None: return t2
                            t2 = self._printf_arg_text(cv)
                            if t2 is not None: return t2
                        # try to scan function body
                        try:
                            for node in M.iter_nodes(getattr(self, '_cur_fn', None).body if getattr(self, '_cur_fn', None) else []):
                                if isinstance(node, F.VarDecl) and getattr(node, 'name', None) == nm and isinstance(getattr(node, 'value', None), F.StringLiteral):
                                    return M.string_literal_text(node.value)
                                if isinstance(node, F.Assign) and isinstance(getattr(node, 'target', None), F.IdentExpr) and node.target.name == nm and isinstance(getattr(node, 'value', None), F.StringLiteral):
                                    return M.string_literal_text(node.value)
                        except Exception:
                            pass
                except Exception:
                    pass
                return None
            if self._is_string_subscript(e.obj) or isinstance(e.obj, F.StringLiteral) or isinstance(e.obj, F.IdentExpr):
                ch_f = M.string_element_fold(e.obj, e.index, _text_of)
                if ch_f is not None:
                    self._emit_expr(F.StringLiteral(ch_f))
                    return
                try:
                    pass  # no manual fallback to avoid breaking ASCII-only images
                except Exception:
                    pass
        except Exception:
            pass
        # A READ: the element's kind is the pointee's (`pointee_kind_of`), so a
        # float element is loaded and answered as a double. The flag is what
        # admits it; the store and augmented/del/tuple forms do not pass it.
        self._emit_subscript_addr(e, element_kind_ok=True)
        self._emit_subscript_load(Reg.RAX)

    def _emit_subscript_load(self, dst: Reg) -> None:
        """Load one element through X{dst}-as-address into `dst`, at
        `_sub_width` and `_sub_signed`.

        ONE place, because the read, the augmented assignment's own read and
        the store's read-modify each used to spell this choice separately. The
        four loads mirror arm64's `_emit_subscript_load` and
        `_emit_dereference`'s table, so the two backends read an element the
        same width and with the same extension.

        **`_sub_width == 1` used to be the whole of this test after an
        unconditional 64-bit `MOV`.** A `Pointer[Int32]` element is four bytes,
        so `q[0]` read `q[1]`'s bytes as its high half; the write side of
        `aug_through_int32_pointer` clobbered the next element. Both backends
        had it and neither gate could see it until Rosetta ran the x86-64 half
        of the parity differential.
        """
        if self._sub_width == 1:
            self.asm.emit((encode_movsx_r64_rm8 if self._sub_signed
                           else encode_movzx_r64_rm8)(dst, dst, 0))
        elif self._sub_width == 2:
            self.asm.emit((encode_movsx_r64_rm16 if self._sub_signed
                           else encode_movzx_r64_rm16)(dst, dst, 0))
        elif self._sub_width == 4:
            self.asm.emit((encode_movsx_r64_rm32 if self._sub_signed
                           else encode_mov_r32_rm32)(dst, dst, 0))
        else:
            self.asm.emit(encode_mov_r64_rm64(dst, dst, 0))

    def _emit_subscript_store_at(self, base: Reg, value: Reg) -> None:
        """Store the low `_sub_width` bytes of `value` at [base].

        The store half, and the same bug lived here: `_sub_width == 1` was the
        whole test, so a 2- or 4-byte element was written with a full 64-bit
        `MOV` and the bytes after it were overwritten. A store has no
        signedness to consult — it truncates to the width.
        """
        if self._sub_width == 1:
            self.asm.emit(encode_mov_rm8_r8(base, 0, value))
        elif self._sub_width == 2:
            self.asm.emit(encode_mov_rm16_r16(base, 0, value))
        elif self._sub_width == 4:
            self.asm.emit(encode_mov_rm32_r32(base, 0, value))
        else:
            self.asm.emit(encode_mov_rm64_r64(base, 0, value))

    def _blob_est(self, e, exact: bool = False) -> int:
        """Static upper bound on a blob expression's element count.

        A concat has to reserve its result BEFORE evaluating either operand
        (a nested container must not land inside the region being filled), so
        the size has to be known without running anything — hence an estimate
        over the syntax rather than the value. The runtime count is checked
        against it below, so an under-estimate fails loudly instead of
        overrunning the frame."""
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
        if isinstance(e, F.DictExpr):
            return len(e.pairs)
        if isinstance(e, F.SliceExpr):
            return M.BLOB_ESTIMATE_FALLBACK
        if isinstance(e, F.Comprehension):
            return self._compr_cap(e)
        if isinstance(e, F.CallExpr):
            # `range` is the ONE call with a length this path can read off the
            # header, and reading it is what makes `_compr_cap` size
            # `[.. for i in range(20)]` the same 20 elements arm64's does —
            # which `_compr_cap`'s own docstring already claimed and which was
            # false: this arm did not exist, so every `range` iterable here was
            # `BLOB_ESTIMATE_FALLBACK` and x86-64 reserved up to 64x what
            # arm64 reserved for the same source. Through `_range_info`, which
            # is the one normaliser for the three spellings, so the
            # one-argument `range(3)` — which is how almost every `range` in
            # this repository and the stdlib is written — is not the
            # no-bound answer it used to be. arm64's twin is the same four
            # lines over the same two shared functions.
            if isinstance(e.func, F.IdentExpr) and e.func.name == "range":
                si, ti, pi = _range_info(list(e.args))
                bound = M.loop_trip_count(self._static_int(si),
                                          self._static_int(ti),
                                          self._static_int(pi))
                return bound if bound is not None else M.BLOB_ESTIMATE_FALLBACK
            return M.BLOB_ESTIMATE_FALLBACK
        if isinstance(e, F.BinaryOp):
            if e.op in ("+", "|"):
                return self._blob_est(e.left) + self._blob_est(e.right)
            if e.op == "*":
                # REPETITION: len(blob) x count. The count has to be the
                # literal `_emit_list_repeat` requires, so the reservation is
                # the product rather than the 64 an unknown side gets below —
                # over-reserving is the safe direction, since a
                # `frame_blob_refusal` at the end of the frame answers either
                # way.
                blob, count = ((e.left, e.right)
                               if self._is_container_expr(e.left)
                               else (e.right, e.left))
                n = self._static_int(count)
                if n is None:
                    return M.BLOB_ESTIMATE_FALLBACK
                return max(0, self._blob_est(blob) * max(0, n))
            if e.op in ("or", "and"):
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

    def _compr_cap(self, expr: F.Comprehension) -> int:
        """Upper bound on a comprehension's RESULT size, for the reservation.

        Nested generators MULTIPLY: `[i + j for i in range(n) for j in
        range(n)]` can produce n*n elements, and taking the maximum of the
        per-generator bounds (as an earlier version here did) reserves a
        fraction of what the appends will need, so the result runs off the end
        of its own blob. An unknown iterable falls back to a frame-safe
        default, and the runtime append still bounds-checks against whatever
        was reserved (see _compr_append_elem).

        Capped at 256 the way the arm64 backend caps it, so a `range` of
        something huge cannot reserve the whole frame at compile time."""
        gens = expr.generators or []
        if not gens:
            return 1
        total = 1
        for g in gens:
            total *= max(1, self._blob_est(g.iterable))
            if total > 256:
                return 256
        return max(1, total)

    def _emit_list_concat(self, left, right) -> None:
        """`a + b` over two blobs → a fresh blob holding both, in RAX.

        The result is a COPY: a blob is a fixed-size frame object with no
        capacity to grow into, so the element counts are read at run time and
        the two copies are loops. The reservation is a static estimate clamped
        to the frame's remaining blob area, and the runtime total is checked
        against it — an under-estimate exits(1) rather than overwriting the
        spill slots above the blob area.

        **The estimate is multiplied by the loop the site sits in**, because
        the emitted code is one copy however many times it runs, and the value
        it produces is what the next iteration reads. `_blob_site_growth` is
        the whole of that, and the arithmetic is `model`'s so x86-64 sizes the
        same program the same way. Measured on both
        architectures before it: this reservation was the fallback estimate
        plus one element, so x86-64 answered `len=65` and then exited 1 having
        printed nothing, and arm64 wrote past its own reservation.

        Register plan for the two copies (no call happens in between, so
        caller-saved scratch is free): RSI/RDX the operands, RDI the result,
        R8/R9 the two counts, RCX a walking destination pointer, RAX the
        element, R11 the index."""
        legacy = max(1, self._blob_est(left) + self._blob_est(right))
        exact = max(1, self._blob_est(left, exact=True)
                   + self._blob_est(right, exact=True))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_available() - self._blob_used()
        if avail < 16:
            raise CodegenError(M.frame_blob_refusal(
                "a list concatenation", 16, avail))
        cap = min(want, (avail - 8) // 8)

        self._emit_expr(left)
        self._push_slot(Reg.RAX)                    # [rsp] = left
        self._emit_expr(right)
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))   # right
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT))

        # A nested emit above advanced the cursor; re-clamp against what is
        # actually left.
        avail = self._blob_available() - self._blob_used()
        if avail < 16:
            raise CodegenError(M.frame_blob_refusal(
                "a list concatenation", 16, avail))
        cap = min(want, (avail - 8) // 8)
        nbytes = 8 + 8 * cap
        offset = self._reserve_blob(nbytes, "a list concatenation")
        # The RESULT's own size, recorded here because this is the one place
        # that reserved it. A comprehension whose element is a concat copies
        # this blob per iteration (`_materialize_compr_element`) and must not
        # size the copy from the ledger delta, which also carries the two
        # operands this function reserved just above.
        self._last_concat_result_bytes = nbytes

        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSI, 0))   # nL
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RDX, 0))   # nR
        self._emit_blob_base(offset, Reg.RDI)                    # dst
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R9))       # total
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.RAX))
        # The guard, BEFORE either copy loop and before the count word's own
        # store is anything but correct.  This site had one, written as
        # `cmp total, cap ; jbe past_the_exit ; call exit(1)` — which was right
        # about WHEN and silent about WHAT, so a program whose estimate was low
        # stopped with nothing on either stream.  It is the shared helper now,
        # which also gives the repetition the check it never had.  See
        # `_emit_blob_growth_guard`.
        self._emit_blob_growth_guard("a list concatenation", Reg.RAX, cap,
                                     "cat")

        self._while_counter += 1
        fn = f"{self.func_name}_cat{self._while_counter}"
        self._while_counter += 2
        cl = f"{fn}_lcl{self._while_counter}"
        cld = f"{fn}_lcd{self._while_counter}"
        cr = f"{fn}_lcr{self._while_counter - 1}"
        crd = f"{fn}_lcrd{self._while_counter - 1}"
        # left: dst[1+i] = left[1+i]
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RSI))
        self.asm.emit(encode_add_r64_imm32(Reg.RAX, 8))
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RDI))
        self.asm.emit(encode_add_r64_imm32(Reg.RCX, 8))
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.label(cl)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R8))
        self._emit_jcc(COND_AE, cld)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RAX, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.R10))
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(cl)
        self.asm.label(cld)
        # right: RCX already points at dst + 8 + 8*nL, which is where the
        # right operand's elements start.
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDX))
        self.asm.emit(encode_add_r64_imm32(Reg.RAX, 8))
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.label(cr)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R9))
        self._emit_jcc(COND_AE, crd)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RAX, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.R10))
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(cr)
        self.asm.label(crd)
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDI))

    def _emit_list_repeat(self, blob, count) -> None:
        """`xs * n` over a blob -> a fresh blob with the elements n times, in
        RAX.  arm64's `_emit_list_repeat`, and the same register plan as this
        backend's `_emit_list_concat` so the two shapes read alike.

        The construct was not lowered at all before this: `*` reached the
        integer ALU with both operands still holding blob ADDRESSES, so
        `C = [7] * 4` bound `C` to `7*4` scaled by eight — the address of
        nothing — and every read through it walked a count at that address.
        Measured on both architectures before this emitter, on one program per
        architecture: `C = [7] * 4` then `for x in C: n = n + 1` built, ran and
        died with SIGSEGV (exit 139) where CPython counts 4.  A build that
        succeeds and then crashes is the worst of the three answers this
        backend can give, so it was worth the emitter rather than a refusal.

        Two loops and no division, as on arm64: `k` over the repetitions, `i`
        over the source's elements, and the source pointer is reset per
        repetition instead of taking a modulo.  The count word is
        `len(blob) * count` computed from the two counts the loops used, so
        `len(xs * n)` is the number of elements the copy actually wrote.

        RSI the source blob, R8 its length, R9 the count, RDX the destination
        BASE, RDI the walking destination, RCX the walking source, R10 the
        inner index, R11 the repetition index, RAX the element.  No call
        happens between the two loops, so the caller-saved scratch is free.

        `count` is the literal: `_emit_binop` refuses a repetition whose count
        it cannot read (`model.list_repeat_count_refusal`), because the
        reservation is made before anything runs and there is no heap to grow
        into afterwards.
        """
        legacy = max(0, self._blob_est(blob) * max(0, count))
        exact = max(0, self._blob_est(blob, exact=True) * max(0, count))
        want = self._blob_site_growth(legacy, exact, blob)
        avail = self._blob_available() - self._blob_used()
        if avail < 16:
            raise CodegenError(M.frame_blob_refusal(
                "a list repetition", 16, avail))
        cap = max(1, min(want, (avail - 8) // 8))

        self._emit_expr(blob)
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))   # blob
        # A count of 0 or less is the EMPTY list in Python (`[7] * 0` and
        # `[7] * -1` are both `[]`), so the loop bound is clamped rather than
        # being allowed to run with a negative trip count.
        self._emit_mov_imm(Reg.R9, max(0, count))
        # A nested emit above advanced the cursor; re-clamp against what is
        # actually left, exactly as `_emit_list_concat` does.
        avail = self._blob_available() - self._blob_used()
        if avail < 16:
            raise CodegenError(M.frame_blob_refusal(
                "a list repetition", 16, avail))
        cap = max(1, min(want, (avail - 8) // 8))
        offset = self._reserve_blob(8 + 8 * cap, "a list repetition")

        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSI, 0))   # len(blob)
        # The guard, and this site had NONE — `*` was the one blob-producing
        # operator x86-64 reserved room for and then wrote into with no
        # comparison at all, so a low estimate was a silent frame overrun here
        # exactly as it was on arm64.  The total is `len(blob) * count`
        # computed into RAX (which the loops overwrite as they go, and which is
        # why the test is here rather than after them): `len(blob)` is the
        # SOURCE's run-time length, read from its own count word, and the
        # reservation is a static estimate of `blob_est(blob) * count`.  See
        # `_emit_blob_growth_guard`.
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        self.asm.emit(encode_imul_r64_r64(Reg.RAX, Reg.R9))
        self._emit_blob_growth_guard("a list repetition", Reg.RAX, cap, "rep")
        self._emit_blob_base(offset, Reg.RDX)                      # dst base
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RDX))
        self.asm.emit(encode_add_r64_imm32(Reg.RDI, 8))           # dst = +8
        self._while_counter += 1
        fn = f"{self.func_name}_rep{self._while_counter}"
        self._emit_mov_imm(Reg.R11, 0)                            # k = 0
        ck = f"{fn}_k"
        ckd = f"{fn}_kd"
        self.asm.label(ck)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R9))
        self._emit_jcc(COND_AE, ckd)
        # The SOURCE restarts at its first element for every copy; the
        # DESTINATION walks on where the previous copy left it.
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RSI))
        self.asm.emit(encode_add_r64_imm32(Reg.RCX, 8))           # src
        self._emit_mov_imm(Reg.R10, 0)                            # i = 0
        ci = f"{fn}_i"
        cid = f"{fn}_id"
        self.asm.label(ci)
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R8))
        self._emit_jcc(COND_AE, cid)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RCX, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.RDI, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))
        self._emit_jmp(ci)
        self.asm.label(cid)
        # RDI is NOT reset and NOT advanced again: the inner loop's own
        # `add rdi, 8` per element already left it at the first slot of the
        # NEXT copy, which is what arm64's X10 (the running k*nL) holds there.
        # Adding a second 8*len(blob) here is how every other repetition landed
        # two slots further on and left half the blob as frame garbage, with
        # the count word — computed from nL*count, not from the copies — still
        # exactly right.
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(ck)
        self.asm.label(ckd)
        # count word = len(blob) * count, so `len(xs * n)` is the number of
        # elements the copy actually wrote.
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        self.asm.emit(encode_imul_r64_r64(Reg.RAX, Reg.R9))
        self.asm.emit(encode_mov_rm64_r64(Reg.RDX, 0, Reg.RAX))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDX))

    def _emit_same_text(self, cand: Reg, needle: Reg, same: str) -> None:
        """Go to `same` if the two strings are one key (`M.key_comparison`):
        one address, or the same bytes. Every register is as it was."""
        self._while_counter += 1
        tag = f"{self.func_name}_kwt{self._while_counter}"
        loop, miss, hit = f"{tag}_loop", f"{tag}_miss", f"{tag}_hit"
        self.asm.emit(encode_cmp_r64_r64(cand, needle))
        self._emit_jcc(COND_E, same)
        used = (Reg.RAX, Reg.RCX, Reg.RDX, Reg.RSI)
        for reg in (*used, cand, needle):
            self.asm.emit(encode_push_r64(reg))
        self.asm.emit(encode_pop_r64(Reg.RDX))
        self.asm.emit(encode_pop_r64(Reg.RCX))
        for reg in (Reg.RCX, Reg.RDX):                  # None has no bytes
            self.asm.emit(encode_test_r64_r64(reg, reg))
            self._emit_jcc(COND_E, miss)
        self.asm.label(loop)
        self.asm.emit(encode_movzx_r64_rm8(Reg.RAX, Reg.RCX, 0))
        self.asm.emit(encode_movzx_r64_rm8(Reg.RSI, Reg.RDX, 0))
        self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.RSI))
        self._emit_jcc(COND_NE, miss)
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._emit_jcc(COND_E, hit)
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
        self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))
        self._emit_jmp(loop)
        self.asm.label(hit)
        for reg in reversed(used):
            self.asm.emit(encode_pop_r64(reg))
        self._emit_jmp(same)
        self.asm.label(miss)
        for reg in reversed(used):
            self.asm.emit(encode_pop_r64(reg))

    def _key_is_compared_by_text(self, container, key) -> bool:
        return M.key_comparison(container, key, self._expr_str_kind(key))

    def _emit_pairs_once(self, expr) -> None:
        """Leave one pair for each key of the dict just built in RAX."""
        once = M.pairs_once(expr)
        if once is None:
            return
        self._push_slot(Reg.RAX)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self.asm.emit(encode_call_rel32(0))
        self.asm.emit_label_rel32(once, here_offset=-4)
        self._pop_slot(Reg.RAX)

    def _emit_set_filter_pass(self, offset: int, src: Reg, src_n: Reg,
                              other: Reg, other_n: Reg,
                              keep_present: bool, text: bool) -> None:
        """Append every `src[i]` whose membership in `other` matches to the
        result blob at `offset`, whose count is in R10.

        The x86-64 twin of `ARM64Codegen._emit_set_filter_pass`, over the same
        three operators and the same two-pass symmetric difference: `a & b`
        keeps the left elements the right holds, `a - b` the left elements the
        right lacks, and `a ^ b` runs both (each side's elements the other
        lacks) into one result.  `src`/`other` are the base registers the two
        operands were loaded into (RSI for the left, RDX for the right) and
        `src_n`/`other_n` their count words (R8/R9).  The count R10 is a
        PARAMETER of the site rather than reset here because the two passes of
        a symmetric difference append into one result.

        The elements are read as whole 8-byte slots, which is what a set means
        on this path (`bugs/FORMAL_set_value_model.md`: a set lowers as a
        LIST), so an element is a word and `1 in {1, 2}` is a word compare.

        REGISTER PLAN.  src/other/src_n/other_n are the caller's; R10 is the
        count; R11 the outer index `i`, RCX the membership index `k`, RAX the
        element and RDI the address scratch (recomputed from RBP at the one
        store, because the scan overwrote it).  Nothing here makes a call, so
        the caller-saved scratch is free across both loops.
        """
        self._emit_mov_imm(Reg.R11, 0)                        # i = 0
        self._while_counter += 1
        lp = f"{self.func_name}_sfp{self._while_counter}"
        lpd = f"{self.func_name}_sfd{self._while_counter}"
        lk = f"{self.func_name}_sfk{self._while_counter}"
        lkf = f"{self.func_name}_sff{self._while_counter}"
        lkn = f"{self.func_name}_sfn{self._while_counter}"
        keep = f"{self.func_name}_sfe{self._while_counter}"
        nxt = f"{self.func_name}_sfs{self._while_counter}"
        self.asm.label(lp)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, src_n))
        self._emit_jcc(COND_AE, lpd)                          # i >= n → done
        # elem = src[i] → RAX
        self._emit_elem_addr(src, Reg.R11, Reg.RDI, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))
        self._emit_mov_imm(Reg.RCX, 0)                        # k = 0
        self.asm.label(lk)
        self.asm.emit(encode_cmp_r64_r64(Reg.RCX, other_n))
        self._emit_jcc(COND_AE, lkn)                          # k >= n → miss
        self._emit_elem_addr(other, Reg.RCX, Reg.RDI, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RDI, 0))
        if text:
            self._emit_same_text(Reg.RDI, Reg.RAX, lkf)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.RDI, Reg.RAX))
            self._emit_jcc(COND_E, lkf)                       # equal → hit
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
        self._emit_jmp(lk)
        self.asm.label(lkf)
        self._emit_jmp(keep if keep_present else nxt)
        self.asm.label(lkn)
        self._emit_jmp(nxt if keep_present else keep)
        self.asm.label(keep)
        self._emit_blob_base(offset, Reg.RDI)
        self._emit_elem_addr(Reg.RDI, Reg.R10, Reg.RCX, 8, 3)  # &dst[count]
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))        # count++
        # The growing count has to reach the blob's own count word: R10 is the
        # loop's register copy, and a result whose count word stayed at 0 is
        # `len` of nothing with the appended elements sitting above it — the
        # exact defect arm64's filter pass stores the count to avoid.
        self._emit_blob_base(offset, Reg.RDI)
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R10))
        self.asm.label(nxt)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(lp)
        self.asm.label(lpd)

    def _emit_set_contains(self, base: Reg, count: Reg, elem: Reg, out: Reg,
                           text: bool = False) -> None:
        """`out = 1` if `elem` is one of the blob's elements, else 0.

        `base` points at the blob's COUNT word, elements start at `base+8`,
        each element one 8-byte word. Linear scan over the elements.

        Clobbers only R10/R11 and `out`; all other caller registers untouched.
        """
        self._while_counter += 1
        top = f"{self.func_name}_scn{self._while_counter}"
        done = f"{self.func_name}_scd{self._while_counter}"
        nxt, hit = f"{top}_c", f"{top}_h"
        self._emit_mov_imm(out, 0)                            # found = 0
        self._emit_mov_imm(Reg.R11, 0)                        # k = 0
        self.asm.label(top)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, count))
        self._emit_jcc(COND_AE, done)                         # k >= count -> not found
        self._emit_elem_addr(base, Reg.R11, Reg.R10, 8, 3)    # &base[8 + 8*k]
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R10, 0))
        if text:
            self._emit_same_text(Reg.R10, elem, hit)
            self._emit_jmp(nxt)
            self.asm.label(hit)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R10, elem))
            self._emit_jcc(COND_NE, nxt)
        self._emit_mov_imm(out, 1)
        self._emit_jmp(done)
        self.asm.label(nxt)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(top)
        self.asm.label(done)

    def _require_set_word_element(self, el, held) -> None:
        """Refuse a set element whose equality is not a word comparison (the
        twin of the arm64 method of the same name; the rule is the model's
        `set_runtime_element_refusal`)."""
        if isinstance(el, F.FloatLiteral):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "float"))
        if M.element_word_is_settled(held, el, self._expr_str_kind(el)):
            return
        kind = self._expr_str_kind(el)
        if kind == "str" or (kind is None and not isinstance(
                el, (F.IntLiteral, F.BoolLiteral, F.IdentExpr))):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), kind))

    def _emit_deduped_set(self, expr, kept, dropped) -> None:
        """A set literal whose element words are known at compile time: the
        list blob of its distinct elements (cap carried to the replacement)."""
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

    def _emit_set_literal(self, expr) -> None:
        """Set literal with runtime deduplication for non-canonical elements."""
        if getattr(self, '_compr_reloc', None):
            raise CodegenError(M.set_runtime_element_refusal_in_comprehension(
                M.spelled(expr)))
        if any(isinstance(el, F.UnaryOp) and el.op == "*"
               for el in (expr.elements or [])):
            raise CodegenError("star unpack in set literal not supported")
        elements = list(expr.elements or [])
        n = len(elements)
        cap = max(n, self._list_caps.get(id(expr), n))
        offset = self._reserve_blob(8 * (1 + cap), "a set literal")
        self._materialised[id(expr)] = (offset, 8 * (1 + cap))
        # Initialize count to 0
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, 0)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        for i, el in enumerate(elements):
            self._require_set_word_element(el, expr)
            # Evaluate element -> RAX
            self._emit_expr(el)
            elem_reg = Reg.RAX
            # Reload base
            self._emit_blob_base(offset, Reg.RDI)  # base in RDI
            # Load count
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RDI, 0))  # count in R8
            # Check contains: base in RDI, count in R8, elem in RAX, out in R9
            self._emit_set_contains(Reg.RDI, Reg.R8, elem_reg, Reg.R9,
                                    self._key_is_compared_by_text(expr, el))
            self._while_counter += 1
            skip = f"{self.func_name}_sls{self._while_counter}_{i}"
            self.asm.emit(encode_test_r64_r64(Reg.R9, Reg.R9))
            self._emit_jcc(COND_NE, skip)  # if found (non-zero), skip
            # Insert
            self._emit_blob_base(offset, Reg.RDI)
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RDI, 0))  # count
            self._emit_elem_addr(Reg.RDI, Reg.R8, Reg.RCX, 8, 3)
            self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.RAX))
            self.asm.emit(encode_add_r64_imm8(Reg.R8, 1))
            self._emit_blob_base(offset, Reg.RDI)
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R8))
            self.asm.label(skip)
        self._emit_blob_base(offset, Reg.RAX)
        return

    def _emit_set_union(self, left, right) -> None:
        """`a | b` as set union over two blobs → a fresh blob in RAX.

        The x86-64 twin of `ARM64Codegen._emit_set_union`: copy all of the
        left operand into the result (so the result's count starts at `nL` and
        nothing else describes it), then for each right-hand element scan the
        result so far and append it only when it is absent.  The reservation
        and the run-time growth guard are the concatenation's — the worst case
        is `nL + nR` distinct elements — and the guard is emitted BEFORE either
        loop, because the append loop's `result[count]` store is bounded by the
        guard and by nothing else.

        `container_union_refusal` (asked in `_emit_binop`) has already refused
        every `|` shape except two sets, so this runs only for the operator
        CPython defines as union.

        REGISTER PLAN.  RSI the left operand, RDX the right, R8/R9 their count
        words, RDI the result base, R11 the outer index, RAX the element, RCX
        the membership index and R10 a scratch that carries the result's count
        during the append scan (reloaded from `[RDI]` where it is needed,
        because the growing count is the loop variant).  No call happens in
        either loop, so the caller-saved scratch is free.
        """
        legacy = max(1, self._blob_est(left) + self._blob_est(right))
        exact = max(1, self._blob_est(left, exact=True)
                   + self._blob_est(right, exact=True))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_available() - self._blob_used()
        if avail < 8:
            raise CodegenError(M.frame_blob_refusal("a set union", 8, avail))
        cap = max(1, min(want, (avail - 8) // 8))
        self._emit_expr(left)
        self._push_slot(Reg.RAX)                              # left
        self._emit_expr(right)
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))   # right
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT))
        # A nested emit above advanced the cursor; re-clamp against what is
        # actually left, exactly as `_emit_list_concat` does.
        avail = self._blob_available() - self._blob_used()
        if avail < 8:
            raise CodegenError(M.frame_blob_refusal("a set union", 8, avail))
        cap = max(1, min(want, (avail - 8) // 8))
        offset = self._reserve_blob(8 + 8 * cap, "a set union")
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSI, 0))   # nL
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RDX, 0))   # nR
        self._emit_blob_base(offset, Reg.RDI)                    # dst
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R9))       # nL + nR
        self._emit_blob_growth_guard("a set union", Reg.RAX, cap, "uni")
        # THE COUNT IS nL, NOT nL + nR: the result starts out holding the nL
        # left-hand elements and nothing else, and the append loop below grows
        # it by one per element it actually appends.  With the sum written here
        # `len` and a subscript read a number no store produced — the same
        # defect arm64's union carried for a while (see its comment).
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R8))
        # copy all of left into dst[0..nL)
        self._emit_mov_imm(Reg.R11, 0)                        # i = 0
        self._while_counter += 1
        ul = f"{self.func_name}_su{self._while_counter}"
        uld = f"{self.func_name}_sud{self._while_counter}"
        self.asm.label(ul)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R8))
        self._emit_jcc(COND_AE, uld)                          # i >= nL → done
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.RAX, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX, 0))   # left[i]
        self._emit_elem_addr(Reg.RDI, Reg.R11, Reg.RCX, 8, 3)
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(ul)
        self.asm.label(uld)
        # append each right element that is not already in the result
        self._emit_mov_imm(Reg.R11, 0)                        # j = 0
        self._while_counter += 1
        ur = f"{self.func_name}_sur{self._while_counter}"
        urd = f"{self.func_name}_surd{self._while_counter}"
        uss = f"{self.func_name}_sus{self._while_counter}"
        usf = f"{self.func_name}_suf{self._while_counter}"
        usn = f"{self.func_name}_sun{self._while_counter}"
        self.asm.label(ur)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R9))
        self._emit_jcc(COND_AE, urd)                          # j >= nR → done
        self._emit_elem_addr(Reg.RDX, Reg.R11, Reg.RAX, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX, 0))   # right[j]
        self._emit_mov_imm(Reg.RCX, 0)                        # k = 0
        self.asm.label(uss)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RDI, 0))   # count
        self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.R10))
        self._emit_jcc(COND_AE, usn)                          # k >= count → append
        self._emit_elem_addr(Reg.RDI, Reg.RCX, Reg.R10, 8, 3)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R10, 0))
        if M.element_comparison(left, right):
            self._emit_same_text(Reg.R10, Reg.RAX, usf)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.RAX))
            self._emit_jcc(COND_E, usf)                           # present → next j
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
        self._emit_jmp(uss)
        self.asm.label(usn)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RDI, 0))   # count
        self._emit_elem_addr(Reg.RDI, Reg.R10, Reg.RCX, 8, 3)
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))        # count++
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R10))
        self.asm.label(usf)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(ur)
        self.asm.label(urd)
        self._emit_blob_base(offset, Reg.RAX)

    def _emit_set_op(self, left, right, op: str) -> None:
        """`a & b`, `a - b` and `a ^ b` as set operations → a fresh blob in RAX.

        The x86-64 twin of `ARM64Codegen._emit_set_op`: the left's elements the
        right holds (`&`), the left's the right lacks (`-`), or the elements
        exactly one side holds (`^`).  The capacity and the guard are the
        union's with one difference — an intersection or a difference can hold
        at most `nL` elements, so its reservation and guard total are `nL`,
        while a symmetric difference is the union of two disjoint differences
        and reserves the union's `nL + nR`.  Both numbers come from the shared
        `_blob_site_growth`, so this backend sizes the same program the same
        way arm64 does.

        The elements are compared as whole 8-byte slots for the reason
        `_emit_set_union` gives: a set lowers as a list here, so an element is
        a word.
        """
        symdiff = op == "^"
        text = M.element_comparison(left, right)
        legacy = max(1, self._blob_est(left)
                     + (self._blob_est(right) if symdiff else 0))
        exact = max(1, self._blob_est(left, exact=True)
                    + (self._blob_est(right, exact=True) if symdiff else 0))
        want = self._blob_site_growth(legacy, exact, left, right)
        avail = self._blob_available() - self._blob_used()
        if avail < 8:
            raise CodegenError(
                M.frame_blob_refusal("a set operation", 8, avail))
        cap = max(1, min(want, (avail - 8) // 8))
        self._emit_expr(left)
        self._push_slot(Reg.RAX)                              # left
        self._emit_expr(right)
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))   # right
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT))
        avail = self._blob_available() - self._blob_used()
        if avail < 8:
            raise CodegenError(
                M.frame_blob_refusal("a set operation", 8, avail))
        cap = max(1, min(want, (avail - 8) // 8))
        offset = self._reserve_blob(8 + 8 * cap, "a set operation")
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSI, 0))   # nL
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RDX, 0))   # nR
        self._emit_blob_base(offset, Reg.RDI)                    # dst
        if symdiff:
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
            self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.R9))   # nL + nR
            what, tag = "a set symmetric difference", "ssd"
        else:
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))   # nL
            what = "a set intersection" if op == "&" else "a set difference"
            tag = "sin" if op == "&" else "sdf"
        self._emit_blob_growth_guard(what, Reg.RAX, cap, tag)
        self._emit_mov_imm(Reg.R10, 0)                        # count = 0
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R10))
        if symdiff:
            # (a - b) then (b - a); the two are disjoint by construction, so
            # appending the second to the first is the whole of `^`.
            self._emit_set_filter_pass(offset, Reg.RSI, Reg.R8, Reg.RDX, Reg.R9,
                                       False, text)
            self._emit_set_filter_pass(offset, Reg.RDX, Reg.R9, Reg.RSI, Reg.R8,
                                       False, text)
        else:
            self._emit_set_filter_pass(offset, Reg.RSI, Reg.R8, Reg.RDX, Reg.R9,
                                       op == "&", text)
        self._emit_blob_base(offset, Reg.RAX)

    def _emit_membership(self, left, right, invert: bool) -> None:
        """`needle in haystack` / `needle not in haystack`, list blob or string.

        Two haystacks, and which one this is has to be decided BEFORE anything
        is emitted, because the two share no code at all: a list haystack is a
        frame-allocated blob whose first 8 bytes are its count, and a string
        haystack is a `char *` into the image's read-only text.

        THIS BACKEND HAD NO STRING CASE AT ALL, which is the measured state and
        not an oversight in the reading of it: `"ell" in s` for `s = "hello"`
        terminated the process with SIGBUS on BOTH architectures, and where it
        did not fault — `"bc" in "abcd"` on this one — it returned FALSE, which
        is a wrong answer rather than a crash. The blob scan read the first
        eight bytes of the CHARACTERS as a `[count]` header and walked off the
        end of the mapping looking for elements.

        The decision itself is `model.string_membership_lowering`, shared with
        the arm64 backend, so the two architectures cannot come apart on which
        of the two a given haystack is, nor on which libc call a given needle
        shape makes. Neither can they come apart on the RESULT: 0/1 in RAX,
        `not in` inverted, and a bool is an int on this path because there is
        no BOOL kind distinct from INT (which is why `__mlir_bool__` is
        refused) — the same 0/1 the blob scan has always produced.

        The needle stays in its 16-byte stack slot for the whole blob scan and
        is read (not popped) each iteration, because every register is scratch
        inside the loop; it is released once, on whichever exit is taken."""
        if (isinstance(right, F.StringLiteral)
                or M.string_membership_lowering(
                    self._expr_str_kind(left),
                    self._expr_str_kind(right)) is not None):
            self._emit_str_membership(left, right, invert=invert)
            return
        if M.is_template_list_kind(self._expr_str_kind(right)):
            # A Template FIELD TUPLE haystack: the blob scan below reads the
            # haystack's count at offset 0 — for the runtime `MojoList` that
            # is the element array's ADDRESS — and scans the struct's words
            # as elements, so `5 in xs` would compare against a heap
            # address's bytes. CPython answers membership per element; the
            # scan has no stride over a runtime tuple, so this is refused by
            # name with the shared text. arm64's twin carries the same guard.
            raise CodegenError(M.template_list_refusal(
                right, "membership-tested"))
        # A string haystack is answered above and a blob one is refused here.
        # A FRAME is neither, and the blob scan below would read its first
        # field as the count — see `model.frame_container_operand_refusal` for
        # the measurement, which is a wrong answer rather than a crash.
        self._refuse_frame_container_operand("a membership test", right)
        self._refuse_scalar_container_operand("a membership test", right)
        self._refuse_non_container_operand("a membership test", right)
        self._refuse_frame_slot_element("a membership test", right)
        # A container NEEDLE is the one shape this scan gets wrong, and arm64
        # got a different wrong for the same source — `model.
        # container_membership_refusal` holds the three-row measurement, and it
        # is asked here as well as there so the two architectures cannot keep
        # disagreeing about `in`.  A SCALAR needle is a linear scan and is
        # answered below, which is why the question is about the needle alone.
        # ONE shape is admitted around the refusal: a dict haystack whose
        # every key is established a container (`model.
        # container_dict_membership_admitted` — the same census the dict
        # lookup scan asks), compared element-wise by the dyn loop below.
        # The dict question is asked here for the same reason the `for`-in
        # walk asks it and for the same reason `model.walk_stride` exists:
        # a dict is a PAIR blob, so at the element stride this scan compares
        # half the VALUES against the needle and can only see half the
        # keys. arm64 asks the same predicate (`_is_dict_subscript`) at the
        # same point.
        is_dict = self._is_dict_subscript(right)
        dict_needle = (is_dict and M.container_dict_membership_admitted(
            self._vkinds, left, right))
        reason = None if dict_needle else M.container_membership_refusal(
            M.spelled(left), M.spelled(right), self._expr_str_kind(left))
        if reason is not None:
            raise CodegenError(reason)
        self._emit_expr(left)
        self._push_slot(Reg.RAX)                   # needle
        self._emit_expr(right)
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RAX))    # haystack
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R9, 0))   # count
        self._emit_mov_imm(Reg.R8, 0)              # index
        self._if_counter += 1
        mid = self._if_counter
        fn = self.func_name
        loop_label = f"{fn}_in{mid}_loop"
        notfound_label = f"{fn}_in{mid}_nf"
        found_label = f"{fn}_in{mid}_hit"
        end_label = f"{fn}_in{mid}_end"
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R8, Reg.R10))
        self._emit_setcc_bool(Reg.R11, "setae")
        self._emit_jcc_bool(Reg.R11, COND_NE, notfound_label)
        # The haystack's OWN element stride, for the same reason the `for` walk
        # asks it: `65 in b` compares a BYTE against the needle, and a word load
        # at a byte offset compares seven bytes of the next element.
        stride = M.blob_elem_stride(self._expr_str_kind(right))
        self._emit_elem_addr(Reg.R9, Reg.R8, Reg.RDI,
                             header=M.BLOB_HEADER_BYTES,
                             scale=M.walk_shift(is_dict, stride))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RDI, 0))
        if stride == M.BYTE_ELEM_STRIDE:
            self.asm.emit(encode_movzx_r64_r8(Reg.RDI, Reg.RDI))
        # The needle into RSI, and NOT into R10.  R10 holds the COUNT, and a
        # scan that reloads the needle over it replaces the bound with the
        # needle itself on the first iteration: `i >= needle` is false for
        # every index a blob has, so a MISS walked straight out of the blob
        # into whatever the frame holds next.  Measured on this backend, with
        # arm64 answering the same two programs correctly: `xs = ["ab", "cde"]`
        # then `"zz" in xs` died with SIGSEGV (exit 139), and the same shape
        # over a dict with a missing key did too — while a HIT answered
        # correctly, because the runaway scan reaches the next key on the way
        # past the end.  With an INTEGER needle the bound is the needle's own
        # value, so the scan read up to 999 words of adjacent frame and
        # returned "not found" — a wrong answer whenever one of those words
        # happened to be the needle.  This is the file's own rule ("re-loaded
        # every iteration rather than held in registers, because the body
        # clobbers every register there is") applied to the one register the
        # body must not clobber.
        if dict_needle:
            # Element-wise at run time against the materialised needle
            # in its stack slot — the dict lookup scan's dyn form.
            # RAX/RSI are the candidate/needle cursors, R11 the
            # remaining count (its setcc-bool use at the loop head is
            # spent by the time the candidate loads), RCX/RDX the
            # element temps (dead in this scan: live state is the
            # haystack in R9, the count in R10, the index in R8, the
            # candidate in RDI and the needle in its slot).
            dyn_loop = f"{fn}_in{mid}_dyn"
            next_label = f"{fn}_in{mid}_next"
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSI, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDI))
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_add_r64_imm8(Reg.RSI, 8))
            self.asm.label(dyn_loop)
            self.asm.emit(encode_cmp_r64_imm8(Reg.R11, 0))
            self._emit_jcc(COND_E, found_label)
            self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RAX, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RSI, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.RDX))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_add_r64_imm8(Reg.RSI, 8))
            self.asm.emit(encode_sub_r64_imm8(Reg.R11, 1))
            self._emit_jmp(dyn_loop)
            self.asm.label(next_label)
        else:
            self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))   # needle
            if self._key_is_compared_by_text(right, left):
                self._emit_same_text(Reg.RDI, Reg.RSI, found_label)
            else:
                self.asm.emit(encode_cmp_r64_r64(Reg.RDI, Reg.RSI))
                self._emit_setcc_bool(Reg.R11, "sete")
                # Equal -> found. (Jumping to `found` on NOT-equal is the same
                # inverted-polarity trap as the loop exit above.)
                self._emit_jcc_bool(Reg.R11, COND_NE, found_label)
        self.asm.emit(encode_add_r64_imm8(Reg.R8, 1))
        self._emit_jmp(loop_label)
        self.asm.label(found_label)
        self._pop_slot(Reg.R10)
        self._emit_mov_imm(Reg.RAX, 0 if invert else 1)
        self._emit_jmp(end_label)
        self.asm.label(notfound_label)
        self._pop_slot(Reg.R10)
        self._emit_mov_imm(Reg.RAX, 1 if invert else 0)
        self.asm.label(end_label)

    def _emit_for_list(self, stmt, else_body) -> None:
        """`for x in <blob>` — including a tuple target.

        The iterable is materialized ONCE (so `for x in x` behaves), the
        index and the blob pointer live in per-depth temps `_fi{d}`/`_fb{d}`,
        and `continue` jumps past the increment's target (step), so it still
        advances — the same contract the range loop has."""
        d = self._for_depth
        self._for_depth += 1
        self._for_blob_depth += 1
        try:
            it = stmt.iterable
            # Iterating a Template is the one iterable this walk does not
            # read as a frame blob: CPython's `Template.__iter__` yields the
            # Template's PARTS — each non-empty literal chunk and each
            # Interpolation, in order — and the runtime's parts view
            # (`mojo_template_parts_list`, `M.TSTRING_PARTS_HELPER`) answers
            # them as a heap `MojoList` whose layout is `{data; len; …}`,
            # not the frame blob's `[count][elements…]`. The Template struct
            # itself must NOT be walked as one: its offset 0 is the strings
            # ARRAY POINTER, so the count test read an address and the walk
            # printed struct words and died — the mis-lowering this arm
            # replaces. arm64's twin carries the same arm and the same
            # reasoning; `_is_template_base` is the one discriminator the
            # Template lowerings all ask.
            template_iter = self._is_template_base(it)
            if not isinstance(it, (F.IdentExpr, F.ListExpr, F.TupleExpr,
                                   F.SetExpr, F.DictExpr, F.StringLiteral,
                                   F.SubscriptExpr, F.SliceExpr,
                                   F.Comprehension, F.MemberExpr,
                                   F.TernaryExpr, F.UnaryOp, F.CallExpr,
                                   F.BinaryOp, F.AwaitExpr, F.WalrusExpr)) \
                    and not (template_iter
                             and isinstance(it, F.TstringLiteral)):
                raise CodegenError(
                    f"unsupported for-loop iterable {type(it).__name__} on "
                    f"the formal x86-64 path")
            # The blob walk below reads the count at offset 0 of the iterable
            # and then elements at `base + 8 + 8k`, so a FRAME ADDRESS here
            # iterates the struct's fields.  Measured on both architectures:
            # summing a four-field struct gave 99 on arm64 and 53 on x86-64.
            self._refuse_frame_container_operand("a for-in iteration", it)
            self._refuse_scalar_container_operand("a for-in iteration", it)
            self._refuse_non_container_operand("a for-in iteration", it)
            self._refuse_frame_slot_element("a for-in iteration", it)
            self._refuse_string_iteration("a for-in iteration", it)
            if M.is_template_list_kind(self._expr_str_kind(it)):
                # A Template FIELD TUPLE is iterable in CPython (it IS a
                # tuple), and the walk below would iterate it as a frame
                # blob: the count at offset 0 is the element array's
                # ADDRESS, so the loop would run count-of-words times over
                # the struct. The parts view above (part8's arm) is the
                # Template ITSELF; the field tuples have no walk yet, and a
                # named refusal is the honest answer over a plausible wrong
                # one. arm64's twin carries the same guard.
                raise CodegenError(M.template_list_refusal(it, "iterated"))
            # The SHAPE, not the flattened names: a nested group is itself a
            # blob, and `_emit_for_unpack` has to unpack it as one. Passing
            # `_lbn_target_names` (leaves flattened) checked the OUTER blob's
            # count against the flattened arity, so `for a, (b, c) in [(1, (2,
            # 3))]` compared an element count of 2 against a target count of 3
            # and exited(1) with nothing printed, where arm64 and CPython both
            # answer. arm64 reads the same tree through the same `M` reader.
            ttree = M.for_target_tree(stmt.target) \
                if isinstance(stmt.target, str) else None
            # The SHAPE's leaves, for the same reason the arm64 site asks for
            # them: a star leaf keeps its `*`, so a starred for-target is
            # refused HERE, by this identifier check, with the same sentence
            # arm64 gives it — the option (1) refusal, pinned by
            # `test_formal_run.py`'s `both_arch_refuse_a_starred_for_target`
            # and its two sibling rows.
            leaves = M.for_target_leaves(ttree) if ttree is not None else []
            if not leaves or any(not n.isidentifier() for n in leaves):
                raise CodegenError(
                    f"for-loop target must be a plain name or tuple of plain "
                    f"names (got {stmt.target!r})")
            # The target as a TREE, not the flattened leaf list: a nested
            # group is a second unpack against the element at that position,
            # and comparing the outer blob's count against the number of
            # LEAVES made `for a, (b, c) in [(1, (20, 300))]` check 2 against 3
            # and exit 1 with nothing printed, where arm64 and CPython answer
            # 21. `M.for_target_tree` is the one builder both backends ask.
            ttree = M.for_target_tree(stmt.target) if isinstance(
                stmt.target, str) else None
            if ttree is None:
                raise CodegenError(
                    f"for-loop target must be a plain name or tuple of plain "
                    f"names (got {stmt.target!r})")
            # The TARGET AS A TREE, not the flattened name list: a nested group
            # `a, (b, c)` must stay a nested group so the arity check counts 2
            # against the element's blob and recurses, exactly as arm64's
            # `_emit_for_unpack` does.  Flattening it (the old
            # `_emit_for_unpack(tnames, …)` here) compared the blob's count of
            # 2 against a target count of 3 and exited 1 with nothing printed,
            # where arm64 and CPython both answer.  `M.for_target_tree` is the
            # one parser both backends now use, so the two cannot disagree
            # about what a target's shape is.
            #
            # A `*rest` leaf KEEPS its star: `_emit_for_unpack` owns the rest
            # binding, so stripping it here (which this did while the star was
            # broken on both backends) would bind the star's name to the whole
            # element and leave the star's own arm unreachable.
            ttree = M.for_target_tree(stmt.target) \
                if isinstance(stmt.target, str) else None
            why = _for_target_refusal(ttree)
            if why is not None:
                raise CodegenError(why)
            if template_iter and not isinstance(ttree, str):
                # A part is ONE WORD — a chunk's `char *` or an
                # Interpolation pointer — and the unpack below reads an
                # element as a `[count][e0…]` blob, so `for a, b in t`
                # would dereference the word as an address. CPython unpacks
                # each part (a chunk by its characters, an Interpolation
                # with a TypeError), which is a runtime question about the
                # part's own kind; this path answers neither, and a
                # plausible wrong binding is worse than a named refusal.
                # arm64's twin refuses the same shape with the same reason.
                raise CodegenError(
                    f"for-loop target must be a plain name when the "
                    f"iterable is a Template (got {stmt.target!r}): each "
                    f"part is one word, and a tuple target unpacks blobs")
            # The part mark, set for a Template iteration and cleared for
            # every other one: the target names above hold one PART per
            # iteration, and a name rebound by a later non-Template loop is
            # no longer a part variable (`_note_binding` clears the mark for
            # an ordinary assignment, for the same reason). arm64's twin
            # carries the same rule.
            for _leaf in leaves:
                if template_iter:
                    self._template_part_vars.add(_leaf)
                else:
                    self._template_part_vars.discard(_leaf)

            self._while_counter += 1
            wid = self._while_counter
            fn = self.func_name
            start_label = f"{fn}_fl{wid}_start"
            step_label = f"{fn}_fl{wid}_step"
            false_label = f"{fn}_fl{wid}_false"
            end_label = f"{fn}_fl{wid}_end"
            fi_name, fb_name = f"_fi{d}", f"_fb{d}"

            # Materialize the iterable once, under container context so a
            # BinaryOp `+` here means list concat rather than integer add.
            self._container_ctx += 1
            try:
                self._emit_expr(it)
                if template_iter:
                    # RAX = the Template pointer → RAX = the parts list
                    # (`MojoList *`): CPython's `Template.__iter__` view,
                    # the same runtime call the compiled path's for goes
                    # over. SysV: RDI = the one argument, RAX = the answer.
                    self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
                    self._emit_extern_call(M.TSTRING_PARTS_HELPER)
            finally:
                self._container_ctx -= 1
            self._store_var(fb_name, Reg.RAX)
            self._emit_mov_imm(Reg.RAX, 0)
            self._store_var(fi_name, Reg.RAX)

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
                self._load_var(fb_name, Reg.R11)
                if template_iter:
                    # A heap `MojoList` (`runtime/fire_runtime.h`):
                    # `{int64_t *data; int64_t len; …}` — the COUNT is at
                    # offset 8, not 0, and offset 0 is the element array's
                    # address (loaded below). Reading offset 0 as a count
                    # would read that address. arm64's twin asks the same
                    # question of the same struct.
                    self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 8))
                else:
                    self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
                self._load_var(fi_name, Reg.RAX)
                self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R10))
                # R8, not R11: R11 holds the blob base, and the element
                # address computed next is relative to it.
                self._emit_setcc_bool(Reg.R8, "setae")
                self._emit_jcc_bool(Reg.R8, COND_NE, false_label)
                # The STRIDE is the dict question, asked here and on the same
                # terms on arm64.  A dict pair blob is `[npairs][k0][v0]
                # [k1][v1]…` — `_emit_dict` writes it and
                # `_emit_dict_lookup_addr` scans it at 16 bytes a pair — so one
                # COUNT is one PAIR, and at `scale=3` this walk reads
                # `k0, v0, k1`: a `for k in d` bound half the values, skipped
                # half the keys, and every one of them exited 0.  Measured on
                # both architectures: `{10: 100, 20: 200}` printed `10 100`
                # where CPython prints `10 20`, and a three-pair table printed
                # `30 1 10`.  `_is_dict_subscript` is the same three-source
                # predicate the subscript path asks, so a dict that is a dict
                # there is the same dict here.
                #
                # A BYTE BLOB is the third answer, and it is a stride of 1, so
                # the shift `_emit_elem_addr` takes is ZERO. The shift is passed
                # rather than compared here because `_emit_elem_addr` scales by
                # a shift and `shl rax, 0` is a correct no-op — arm64 selects
                # `LSL #3` by COMPARING the stride, so it has to know about 1,
                # and both ask `M.walk_stride` over the iterable's own element
                # stride so they cannot answer differently about it.
                stride = M.blob_elem_stride(self._expr_str_kind(it))
                if template_iter:
                    # The parts list's elements hang off its `data` pointer
                    # (offset 0), not inline after a header: R10 = the array
                    # address (its count is dead past the head test), and the
                    # scale below applies over it with header 0. The parts
                    # list holds WORDS (a chunk pointer or an Interpolation
                    # pointer per slot), so the stride is the element stride —
                    # the answer `blob_elem_stride` gives for any non-byte
                    # kind, TEMPLATE_KIND included. arm64's twin loads the
                    # same pointer into the same position.
                    self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))
                    self._emit_elem_addr(Reg.R10, Reg.RAX, Reg.RDI,
                                         header=0,
                                         scale=M.walk_shift(
                                             self._is_dict_subscript(it),
                                             stride))
                else:
                    self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                                         header=M.BLOB_HEADER_BYTES,
                                         scale=M.walk_shift(
                                             self._is_dict_subscript(it), stride))
                self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))
                if stride == M.BYTE_ELEM_STRIDE:
                    # A byte blob yields BYTES, and a byte is the integer
                    # `0..255`, so `MOVZX` — the same load a byte subscript and
                    # a `UInt8` pointee use. A word load here would bind the
                    # loop variable to seven bytes of the next element.
                    self.asm.emit(encode_movzx_r64_r8(Reg.RAX, Reg.RAX))
                if isinstance(ttree, str):
                    self._store_var(ttree, Reg.RAX)
                else:
                    self._emit_for_unpack(ttree, Reg.RAX,
                                          f"{fn}_flt{wid}")

                for s in stmt.body:
                    self._emit_stmt(s)

                self.asm.label(step_label)
                self._load_var(fi_name, Reg.RAX)
                self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))
                self._store_var(fi_name, Reg.RAX)
                self._emit_jmp(start_label)

                self.asm.label(false_label)
                if saved_mub is not None:
                    self._mub = saved_mub
                for s in (else_body or []):
                    self._emit_stmt(s)
                self.asm.label(end_label)
            finally:
                self._loops.pop()
        finally:
            self._for_depth -= 1
            self._for_blob_depth -= 1

    def _emit_dict(self, expr: F.DictExpr) -> None:
        """A dict literal → its pair-blob address in RAX.

        Layout `[count:i64][key0][value0]…` — pairs at 16-byte stride, which
        is what makes a lookup a linear scan over the KEYS at that stride
        (a stride-8 scan would walk keys and values alternately). `**other` /
        `*xs` are evaluated for their side effects and skipped: a pair-blob
        has a fixed size and no way to grow into a runtime-sized merge."""
        pairs = []
        for k, v in expr.pairs:
            if isinstance(k, F.UnaryOp) and k.op in ("**", "*"):
                self._emit_expr(k.operand)
                if v is not None:
                    self._emit_expr(v)
                continue
            pairs.append((k, v))
        n = M.dict_literal_static_pairs(expr)
        assert n == len(pairs), (
            "dict_literal_static_pairs and _emit_dict disagree about what a "
            "literal writes: the reservation the store path is checked against "
            "is computed from the former and the blob from the latter")
        # The blob is reserved for `pairs_written + store_sites`; the count
        # word holds only `pairs_written`. arm64's `_emit_dict` has the same
        # arrangement and the same reason (`model.dict_store_capacity`).
        reserved = self._dict_caps.get(id(expr), n)
        if self._compr_reloc:
            # The per-iteration base for a dict pair literal in a relocated
            # element: the same slot as the list path, over the pair blob.
            res_offset, slots = self._compr_reloc[-1]
            size = 8 + 16 * reserved
            array_off = self._reserve_blob(slots * size,
                                           "comprehension element array")
            self._materialised[id(expr)] = (array_off, size)
            self._emit_relocated_blob_base(res_offset, array_off, size)
            self._emit_mov_imm(Reg.R10, n)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
            for i, (k, v) in enumerate(pairs):
                self._emit_expr(k)
                self._emit_relocated_blob_base(res_offset, array_off, size)
                self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 + 16 * i, Reg.RAX))
                if v is not None:
                    self._emit_expr(v)
                else:
                    self._emit_mov_imm(Reg.RAX, 0)
                self._emit_relocated_blob_base(res_offset, array_off, size)
                self.asm.emit(encode_mov_rm64_r64(Reg.R11, 16 + 16 * i,
                                                  Reg.RAX))
            self._emit_relocated_blob_base(res_offset, array_off, size)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
            self._emit_pairs_once(expr)
            return
        offset = self._reserve_blob(8 + 16 * reserved, "a dict literal")
        self._materialised[id(expr)] = (offset, 8 + 16 * reserved)
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, n)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        for i, (k, v) in enumerate(pairs):
            self._emit_expr(k)
            self._emit_blob_base(offset, Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 8 + 16 * i, Reg.RAX))
            if v is not None:
                self._emit_expr(v)
            else:
                self._emit_mov_imm(Reg.RAX, 0)
            self._emit_blob_base(offset, Reg.R11)
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, 16 + 16 * i, Reg.RAX))
        self._emit_blob_base(offset, Reg.RAX)
        self._emit_pairs_once(expr)

    def _is_dict_subscript(self, obj) -> bool:
        """True when `obj` is known to hold a dict pair-blob pointer, so a
        subscript is a key lookup rather than an index.

        arm64's twin, with the same three sources in the same precedence: the
        literal, the flow-sensitive `_dict_vars`, and then
        `ValueKinds.is_dict_value` for the base with no binding statement —
        a `Dict[String, Int]` PARAMETER, which exited 1 with nothing printed
        here as it did there. See
        `“FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”`.
        """
        # `M.is_dict_expr` and not `isinstance(obj, F.DictExpr)`: a dict
        # COMPREHENSION is a `Comprehension` with kind='dict', and asking
        # only about literals sent `d[k]` down the index path, which reads
        # the key as the value. See `M.is_dict_expr`.
        if M.is_dict_expr(obj):
            return True
        if isinstance(obj, F.IdentExpr) and obj.name in self._dict_vars:
            return True
        return self._vkinds.is_dict_value(obj) is True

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

    def _emit_dict_lookup_addr(self, e: F.SubscriptExpr,
                               store: bool = False) -> None:
        """RAX = the ADDRESS of the value stored under `e`'s key — or, on a
        STORE, the store itself and RAX = 0.

        A linear scan over the pairs at 16-byte stride, comparing keys. The
        key is spilled first because the scan clobbers RAX.

        **`store` is what separates the two miss answers, and it is the same
        three arms arm64 has** (`_emit_dict_lookup_addr` there): a miss on a
        READ stops the program, which is right because a missing key is
        CPython's `KeyError` and this path has no exception runtime; a miss on a
        STORE is CPython's INSERT and needs room the literal reserved for it
        (`model.dict_store_capacity`), checked at run time against that same
        capacity; and a store this build cannot size for says which of the two
        reasons it is and stops. Both machines answer the same three ways,
        which is the one thing this pair must never fail to do.
        """
        base_name = e.obj.name if isinstance(e.obj, F.IdentExpr) else None
        cap = None
        why_no_room = None
        # A CONTAINER-literal key is MATERIALISED below (its blob pointer is
        # the key in RDI, and the word an insert writes) and compared
        # ELEMENT-WISE at run time against each candidate blob — arm64's
        # `_emit_key_blob_eq` rule. This scan used to compare canonical keys
        # against compile-time constants and never materialise, so a STORE
        # miss had no key word to write on either machine; materialising
        # makes the insert work and lets a computed element (a name, an
        # arithmetic expression, a call) hit a key an equal literal inserted,
        # by the same word model scalar keys use
        # (`M.container_key_is_admissible` is the one admission rule, asked
        # here as placement asks it — defence in depth, refusing an
        # inadmissible spelling rather than falling through to raw compare).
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
        # is a stop, never a fault). The dyn arm below is the run-time-
        # count form of the static compare beside it.
        dyn_needle = (key_elems is None
                      and M.dict_scan_keys_are_containers(self._vkinds, e.obj)
                      and M.container_name_needle_is_blob(self._vkinds,
                                                          e.index))
        if store:
            cap = self._dict_caps_by_name.get(base_name)
            if cap is None:
                why_no_room = M.dict_store_other_blob_message(
                    base_name or "<expr>", M.spelled(e.index))
        self._emit_expr(e.obj)
        self._push_slot(Reg.RAX)                   # dict blob
        self._emit_expr(e.index)
        self._push_slot(Reg.RAX)                   # key
        self._pop_slot(Reg.RDI)                    # key / needle blob
        self._pop_slot(Reg.RSI)                    # dict blob
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))   # npairs
        self._emit_mov_imm(Reg.R11, 0)             # i
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop_label = f"{fn}_dl{wid}_loop"
        miss_label = f"{fn}_dl{wid}_miss"
        hit_label = f"{fn}_dl{wid}_hit"
        end_label = f"{fn}_dl{wid}_end"
        next_label = f"{fn}_dl{wid}_next"
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, miss_label)
        # key at dict + 8 + 16*i
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))
        if self._key_is_compared_by_text(e.obj, e.index):
            self._emit_same_text(Reg.R9, Reg.RDI, hit_label)
        elif key_elems is None and not dyn_needle:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RDI))
            self._emit_setcc_bool(Reg.R8, "sete")
            self._emit_jcc_bool(Reg.R8, COND_NE, hit_label)
        elif dyn_needle:
            # A name-bound blob needle: the run-time-count form of the
            # static compare below (arm64 `_emit_key_blob_eq_dyn`'s
            # shape). Counts first — a mismatch is the next candidate —
            # then element words until the needle's count is spent.
            # Registers: RAX/RCX are the candidate/needle cursors and
            # R8 the remaining count (RCX/RDX are dead in this scan:
            # the live words are RSI/R10/R11/RDI/R9, and
            # `_emit_elem_addr` writes only its dst); R9/RDX are the
            # element temps once the cursors hold the pointers (RDI is
            # NOT a temp — it is the word the insert arm writes).
            dyn_loop = f"{fn}_dkd{wid}_loop"
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RDI, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R8))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R9))
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RDI))
            self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
            self.asm.label(dyn_loop)
            self.asm.emit(encode_cmp_r64_imm8(Reg.R8, 0))
            self._emit_jcc(COND_E, hit_label)
            self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RAX, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.RDX, Reg.RCX, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RDX))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_add_r64_imm8(Reg.RCX, 8))
            self.asm.emit(encode_sub_r64_imm8(Reg.R8, 1))
            self._emit_jmp(dyn_loop)
            self.asm.label(next_label)
        else:
            # Element-wise at run time, arm64 `_emit_key_blob_eq`'s shape:
            # the candidate blob's count first (a length mismatch is the
            # cheapest rejection), then each element word against the
            # MATERIALISED needle blob's element word. RDI holds the needle
            # pointer throughout (and is the word the insert writes); R9
            # keeps the candidate pointer; RAX/R8 are the two scratch words.
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
            self.asm.emit(encode_cmp_r64_imm32(Reg.RAX, len(key_elems)))
            self._emit_jcc(COND_NE, next_label)
            for j in range(len(key_elems)):
                self.asm.emit(encode_mov_r64_rm64(
                    Reg.RAX, Reg.R9, M.element_offset(j)))
                self.asm.emit(encode_mov_r64_rm64(
                    Reg.R8, Reg.RDI, M.element_offset(j)))
                if M.key_element_is_text(
                        self._expr_str_kind(key_elems[j]), key_elems[j]) \
                        and M.dict_key_element_string_compare_safe(
                            self._vkinds, e.obj, j):
                    # CONTENT compare at this position (arm64
                    # `_emit_key_blob_eq`'s string arm): a computed
                    # string element is not interned, so its word
                    # differs from an equal literal's while its bytes
                    # do not. RCX/RDX are the cursors (dead in this
                    # scan — see the dyn arm above); RDI keeps the
                    # needle pointer the insert arm writes.
                    sloop = f"{fn}_dks{wid}_{j}_loop"
                    sdone = f"{fn}_dks{wid}_{j}_done"
                    self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
                    self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.R8))
                    self.asm.label(sloop)
                    self.asm.emit(encode_movzx_r64_rm8(Reg.RAX, Reg.RCX, 0))
                    self.asm.emit(encode_movzx_r64_rm8(Reg.R8, Reg.RDX, 0))
                    self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R8))
                    self._emit_jcc(COND_NE, next_label)
                    self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
                    self._emit_jcc(COND_E, sdone)
                    self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
                    self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))
                    self._emit_jmp(sloop)
                    self.asm.label(sdone)
                    continue
                self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R8))
                self._emit_jcc(COND_NE, next_label)
            self._emit_jmp(hit_label)
            self.asm.label(next_label)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(loop_label)
        self.asm.label(hit_label)
        # value address = dict + 16 + 16*i
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.RAX, header=16, scale=4)
        if store:
            # The store happens HERE and RAX becomes the assignment's `None`:
            # a dict store on a miss has no address to return at all (the store
            # IS the insert), so handing a slot back to a caller that stores
            # through it is a write to whatever the miss arm left in RAX.
            self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RSP, 0))
            self.asm.emit(encode_mov_rm64_r64(Reg.RAX, 0, Reg.R9))
            self._emit_mov_imm(Reg.RAX, 0)
        self._emit_jmp(end_label)
        self.asm.label(miss_label)
        if cap is None:
            # A bounded stop NAMES its bound, and this one had nothing to name
            # it with: the three dict STORE messages all need a capacity, and a
            # READ's base has no reservation to know one by.  Measured on this
            # tree, both backends, `d = {"a": 1}` then `d["z"]` exited 1 with
            # nothing on stdout and nothing on stderr, which a reader cannot
            # tell from an assert, a divide by zero or a crash.  arm64's twin
            # arm says the same thing from the same message.
            self._emit_stop_diagnostic(
                why_no_room if why_no_room is not None else M.dict_lookup_miss_message(
                    M.spelled(getattr(e, "obj", None)),
                    M.spelled(getattr(e, "index", None))), saving=Reg.RDI)
            if why_no_room is None:
                self._say_key(e.index, Reg.RBX)
            self._emit_call_exit(1)
        else:
            # The INSERT arm of a dict store, and it is the one that answers
            # `dict changed size during iteration`: whether the miss happens at
            # all is a RUN-TIME question, so this cannot be a build-time
            # refusal the way `del_during_walk_refusal` is for `del`, and the
            # BLOB-walk depth is read here while emitting.  Only reached when
            # the emitter is inside a `for … in <container>`, so a program that
            # does not do this pays one branch on an arm it never takes.
            if self._for_blob_depth > 0 and not M.is_apart(e):
                self._emit_stop_diagnostic(M.dict_walk_mutation_message(
                    "`d[k] = v`",
                    "INSERTS a pair that was not there"))
                self._emit_call_exit(1)
            oob_label = f"{fn}_dl{wid}_oob"
            self.asm.emit(encode_cmp_r64_imm32(Reg.R10, cap))
            self._emit_setcc_bool(Reg.R8, "setae")
            self._emit_jcc_bool(Reg.R8, COND_NE, oob_label)
            self._emit_elem_addr(Reg.RSI, Reg.R10, Reg.R9, header=8, scale=4)
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.RDI))   # the key
            # The value is read AFTER the compare: `setcc` above writes R8, and
            # reading it before would store the capacity comparison's 0/1
            # instead of the value.
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSP, 0))
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.R8))   # the value
            self.asm.emit(encode_add_r64_imm32(Reg.R10, 1))
            self.asm.emit(encode_mov_rm64_r64(Reg.RSI, 0, Reg.R10))  # the count
            self._emit_mov_imm(Reg.RAX, 0)       # the assignment's None
            self._emit_jmp(end_label)
            self.asm.label(oob_label)
            self._emit_stop_diagnostic(
                M.dict_store_overflow_message(base_name or "<expr>", cap))
            self._emit_call_exit(1)
        self.asm.label(end_label)

    def _emit_dict_pop(self, e: F.CallExpr) -> None:
        """`d.pop(k, default)` — remove k and return its value, or return default."""
        recv = e.func.obj
        args = list(e.args or [])
        dotted = _dotted(e.func)
        if len(args) != 2:
            raise CodegenError(
                f"{dotted}() takes exactly two arguments (key, default) on this path "
                f"(got {len(args)})")
        if not isinstance(recv, F.IdentExpr):
            raise CodegenError(M.dict_pop_receiver_shape_refusal(
                dotted, M.receiver_shape(recv)))
        if not self._is_dict_subscript(recv):
            raise CodegenError(M.dict_pop_receiver_refusal(
                dotted, M.receiver_shape(recv)))
        if M.dict_scan_keys_are_containers(self._vkinds, recv):
            raise CodegenError(M.dict_method_container_key_refusal(dotted, "pop"))
        key_expr, default_expr = args[0], args[1]
        text = self._key_is_compared_by_text(recv, key_expr)
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop_label = f"{fn}_dpop{wid}_loop"
        hit_label = f"{fn}_dpop{wid}_hit"
        miss_label = f"{fn}_dpop{wid}_miss"
        shift_label = f"{fn}_dpop{wid}_shift"
        shift_done = f"{fn}_dpop{wid}_sdone"
        done_label = f"{fn}_dpop{wid}_done"

        # slots: [RSP+0]=base, [RSP+16]=key, [RSP+32]=default
        self._emit_expr(default_expr)
        self._push_slot(Reg.RAX)
        self._emit_expr(key_expr)
        self._push_slot(Reg.RAX)
        self._emit_expr(recv)
        self._push_slot(Reg.RAX)
        # RSI = base, R10 = count, R11 = i
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, miss_label)
        # candidate key at base + 8 + 16*i
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))  # needle
        if text:
            self._emit_same_text(Reg.R9, Reg.RDI, hit_label)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RDI))
            self._emit_setcc_bool(Reg.R8, "sete")
            self._emit_jcc_bool(Reg.R8, COND_NE, hit_label)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(loop_label)

        self.asm.label(hit_label)
        if self._for_blob_depth > 0 and not M.is_apart(e):
            for _ in range(3):
                self._pop_slot(Reg.RAX)
            self._emit_stop_diagnostic(M.dict_walk_mutation_message(
                "`d.pop(...)`",
                "REMOVES a pair"))
            self._emit_call_exit(1)
        # return value = value slot at base + 16 + 16*i
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=16, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
        # stash return value in default slot
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 32, Reg.RAX))
        # shift: j = i+1; while j < count: copy pair j -> j-1
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.R11))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))   # j = i+1
        self.asm.label(shift_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, shift_done)
        # src key/value at base+8+16*j / base+16+16*j
        self._emit_elem_addr(Reg.RSI, Reg.RCX, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.R9, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 8))
        # dst index = j-1
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RCX))
        self.asm.emit(encode_sub_r64_imm8(Reg.RDX, 1))
        self._emit_elem_addr(Reg.RSI, Reg.RDX, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.RDI))
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.RCX, 1))
        self._emit_jmp(shift_label)
        self.asm.label(shift_done)
        # decrement count
        self.asm.emit(encode_sub_r64_imm8(Reg.R10, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSI, 0, Reg.R10))
        # return stashed value
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))
        self._emit_jmp(done_label)

        self.asm.label(miss_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))  # default
        self.asm.label(done_label)
        for _ in range(3):
            self._pop_slot(Reg.R11)

    def _emit_dict_setdefault(self, e: F.CallExpr) -> None:
        """`d.setdefault(k, default)` — return existing value or insert default."""
        recv = e.func.obj
        args = list(e.args or [])
        dotted = _dotted(e.func)
        if len(args) != 2:
            raise CodegenError(
                f"{dotted}() takes exactly two arguments (key, default) on this path "
                f"(got {len(args)})")
        if not isinstance(recv, F.IdentExpr):
            raise CodegenError(M.dict_setdefault_receiver_shape_refusal(
                dotted, M.receiver_shape(recv)))
        if not self._is_dict_subscript(recv):
            raise CodegenError(M.dict_setdefault_receiver_refusal(
                dotted, M.receiver_shape(recv)))
        if M.dict_scan_keys_are_containers(self._vkinds, recv):
            raise CodegenError(M.dict_method_container_key_refusal(dotted, "setdefault"))
        name = recv.name
        cap = self._dict_caps_by_name.get(name)
        if cap is None:
            cap = self._update_room.get((self._cur_fn.name, name), 0)
        key_expr, default_expr = args[0], args[1]
        text = self._key_is_compared_by_text(recv, key_expr)
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop_label = f"{fn}_dsd{wid}_loop"
        hit_label = f"{fn}_dsd{wid}_hit"
        miss_label = f"{fn}_dsd{wid}_miss"
        oob_label = f"{fn}_dsd{wid}_oob"
        done_label = f"{fn}_dsd{wid}_done"

        # slots: [RSP+0]=base, [RSP+16]=key, [RSP+32]=default
        self._emit_expr(default_expr)
        self._push_slot(Reg.RAX)
        self._emit_expr(key_expr)
        self._push_slot(Reg.RAX)
        self._emit_expr(recv)
        self._push_slot(Reg.RAX)
        # RSI = base, R10 = count, R11 = i
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._emit_jcc_bool(Reg.R8, COND_NE, miss_label)
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))
        if text:
            self._emit_same_text(Reg.R9, Reg.RDI, hit_label)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RDI))
            self._emit_setcc_bool(Reg.R8, "sete")
            self._emit_jcc_bool(Reg.R8, COND_NE, hit_label)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(loop_label)

        self.asm.label(hit_label)
        # return existing value
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=16, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
        self._emit_jmp(done_label)

        self.asm.label(miss_label)
        if self._for_blob_depth > 0 and not M.is_apart(e):
            for _ in range(3):
                self._pop_slot(Reg.RAX)
            self._emit_stop_diagnostic(M.dict_walk_mutation_message(
                "`d.setdefault(...)`",
                "INSERTS a pair that was not there"))
            self._emit_call_exit(1)
        if cap == 0:
            for _ in range(3):
                self._pop_slot(Reg.RAX)
            self._emit_stop_diagnostic(M.dict_setdefault_no_room_message(name))
            self._emit_call_exit(1)
        else:
            self.asm.emit(encode_cmp_r64_imm32(Reg.R10, cap))
            self._emit_setcc_bool(Reg.R8, "setae")
            self._emit_jcc_bool(Reg.R8, COND_NE, oob_label)
            # insert at end: base + 8 + 16*count
            self._emit_elem_addr(Reg.RSI, Reg.R10, Reg.R9, header=8, scale=4)
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 16))  # key
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.R11))
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 32))  # default
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.R11))
            self.asm.emit(encode_add_r64_imm32(Reg.R10, 1))
            self.asm.emit(encode_mov_rm64_r64(Reg.RSI, 0, Reg.R10))
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 32))  # return default
            self._emit_jmp(done_label)
            self.asm.label(oob_label)
            for _ in range(3):
                self._pop_slot(Reg.RAX)
            self._emit_stop_diagnostic(
                M.dict_store_overflow_message(name, cap))
            self._emit_call_exit(1)

        self.asm.label(done_label)
        for _ in range(3):
            self._pop_slot(Reg.R11)

    def _emit_dict_update(self, e: F.CallExpr) -> None:
        """`d.update(o)` — merge o's pairs into d, one pair at a time.

        The x86-64 twin of `ARM64Codegen._emit_dict_update`, and it answers
        the same questions with the same model readers: the dict store's two
        arms applied to every pair of the argument (a held key takes the
        argument's value, a missing key is INSERTED at the count with the
        store's capacity bargain), the scan `_emit_dict_lookup_addr`'s with
        the same `_emit_same_text`/word-compare decision, the room
        `_dict_caps_by_name` for a local dict or `dict_update_room`'s C for a
        dict this function receives. The two architectures must not diverge
        here — a merge that inserts on one machine and stops (or corrupts) on
        the other is the failure mode this pair exists to prevent — which is
        why every decision below is a model function both ask.

        The argument's blob is walked at RUN time (its count word, then pairs
        at the 16-byte stride), so the argument must be a dict this build can
        establish (`_is_dict_subscript`'s precedence on it, as on the
        receiver); the receiver must be a NAME, because the room is keyed by
        the name the blob was reserved under.

        Stack across the merge loop (four 16-byte SLOTS, so RSP stays aligned
        for the diagnostic's `write` call — the same bargain
        `_emit_stop_diagnostic`'s docstring states):
          [RSP+0]  pair index i,   [RSP+16] the argument's count,
          [RSP+32] the receiver's base, [RSP+48] the argument's base.
        RSI holds the receiver's base and RDI the argument's key across each
        scan, exactly as `_emit_dict_lookup_addr` does; everything else the
        scan touches is reloaded from the slots. RAX exits holding 0, which
        is this model's `None`: `update` returns None."""
        recv = e.func.obj
        args = list(e.args or [])
        dotted = _dotted(e.func)
        if len(args) != 1:
            raise CodegenError(
                f"dict.update() takes exactly one argument on this path "
                f"(got {len(args)})")
        arg = args[0]
        if not isinstance(recv, F.IdentExpr):
            raise CodegenError(M.dict_update_receiver_shape_refusal(
                dotted, M.receiver_shape(recv)))
        # DICT-NESS on both halves, asked through the emitter's one precedence
        # (`_is_dict_subscript` — arm64's twin comment says the same, and the
        # two have to keep agreeing): the dict literal/comprehension shapes,
        # the flow-sensitive `_dict_vars`, then `ValueKinds.is_dict_value` —
        # the note the unit inference puts on the receiver, an annotation, a
        # binding, every call site agreeing.
        if not self._is_dict_subscript(recv):
            raise CodegenError(M.dict_update_receiver_refusal(
                dotted, M.receiver_shape(recv)))
        if not self._is_dict_subscript(arg):
            raise CodegenError(M.dict_update_arg_refusal(
                dotted, M.spelled(arg)))
        if M.dict_scan_keys_are_containers(self._vkinds, recv):
            raise CodegenError(M.dict_update_container_key_refusal(dotted))
        name = recv.name
        # The room: a local dict's own census first, and the call-site minimum
        # for a dict this function receives. 0 is "not established", and the
        # miss arm says so.
        cap = self._dict_caps_by_name.get(name)
        if cap is None:
            cap = self._update_room.get((self._cur_fn.name, name), 0)
        # One compare for the whole argument: TEXT only where every pair's key
        # is established a string against this receiver (`key_comparison`'s own
        # rule, per key), and the word otherwise — arm64's decision, per key,
        # with the same readers.
        if isinstance(arg, F.DictExpr):
            static = [(k, v) for k, v in (arg.pairs or ())
                      if not (isinstance(k, F.UnaryOp)
                              and k.op in ("**", "*")) and v is not None]
            text = all(self._key_is_compared_by_text(recv, k)
                       for k, _v in static)
        else:
            text = self._key_is_compared_by_text(recv, arg)
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop_label = f"{fn}_dup{wid}_loop"
        scan_label = f"{fn}_dup{wid}_scan"
        hit_label = f"{fn}_dup{wid}_hit"
        miss_label = f"{fn}_dup{wid}_miss"
        oob_label = f"{fn}_dup{wid}_oob"
        next_label = f"{fn}_dup{wid}_next"
        done_label = f"{fn}_dup{wid}_done"

        # The argument's blob, then the receiver's: both in slots before the
        # loop so the scan's own registers cannot reach them. The final
        # layout, from the four pushes: [RSP+0] = i, [RSP+16] = nA,
        # [RSP+32] = R, [RSP+48] = A.
        self._emit_expr(arg)                              # RAX = A
        self._push_slot(Reg.RAX)
        self._emit_expr(recv)                             # RAX = R
        self._push_slot(Reg.RAX)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 16))
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.R10, 0))
        self._push_slot(Reg.R11)                          # nA
        self._emit_mov_imm(Reg.RAX, 0)                    # i = 0
        self._push_slot(Reg.RAX)

        self.asm.label(loop_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 16))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R11))
        self._emit_setcc_bool(Reg.R8, "setae")            # R8 = i >= nA
        self._emit_jcc_bool(Reg.R8, COND_NE, done_label)
        # k = [A + 8 + 16*i] — the argument's pair, its key the scan's needle.
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 48))
        self._emit_elem_addr(Reg.RCX, Reg.R10, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.R9, 0))
        # The scan: RSI = R, R10 = the receiver's count, R11 = the scan index,
        # R9 = the candidate, RDI = the needle — `_emit_dict_lookup_addr`'s
        # own registers, so `_emit_same_text`'s save/restore covers them.
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 32))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))
        self._emit_mov_imm(Reg.R11, 0)
        self.asm.label(scan_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R10))
        self._emit_setcc_bool(Reg.R8, "setae")            # R8 = scan i >= count
        self._emit_jcc_bool(Reg.R8, COND_NE, miss_label)
        # key at R + 8 + 16*i
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))
        if text:
            self._emit_same_text(Reg.R9, Reg.RDI, hit_label)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RDI))
            self._emit_setcc_bool(Reg.R8, "sete")
            self._emit_jcc_bool(Reg.R8, COND_NE, hit_label)
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(scan_label)

        self.asm.label(hit_label)
        # RSI = R and R11 = the matched pair's index (`_emit_same_text`
        # restores every register it touched), so R9 = the value slot is
        # arithmetic on them; the value comes from the argument's pair i,
        # recomputed from the slots because the scan owns R10/R11.
        self._emit_elem_addr(Reg.RSI, Reg.R11, Reg.R9, header=16, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 48))
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSP, 0))
        self._emit_elem_addr(Reg.RCX, Reg.R10, Reg.RAX, header=16, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RAX, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.RCX))
        self._emit_jmp(next_label)

        self.asm.label(miss_label)
        if self._for_blob_depth > 0 and not M.is_apart(e):
            # The store arm's rule, for the method that does the same insert:
            # a miss under a walk over the receiver's own blob changes its
            # size, and CPython raises there. Emitted while the depth is known
            # and read at run time only on the arm that inserts.
            self._emit_stop_diagnostic(M.dict_walk_mutation_message(
                "`d.update(...)`",
                "INSERTS a pair that was not there"))
            self._emit_call_exit(1)
        if cap == 0:
            # No call site establishes room behind this blob: the miss is a
            # stop that NAMES that, and the overwrites above are untouched.
            self._emit_stop_diagnostic(M.dict_update_no_room_message(name))
            self._emit_call_exit(1)
        else:
            # THE INSERT, the store arm's bargain: the count is checked
            # against the room before the pair is written at it, so an update
            # in a loop stops loudly instead of writing past the blob.
            self.asm.emit(encode_cmp_r64_imm32(Reg.R10, cap))
            self._emit_setcc_bool(Reg.R8, "setae")        # R8 = count >= cap
            self._emit_jcc_bool(Reg.R8, COND_NE, oob_label)
            # RSI = R, R10 = the count; the pair lands at R + 8 + 16*count.
            self._emit_elem_addr(Reg.RSI, Reg.R10, Reg.R9, header=8, scale=4)
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 48))
            self._emit_elem_addr(Reg.RCX, Reg.R11, Reg.RAX, header=8, scale=4)
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RAX, 0))
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.R11))
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 48))
            self._emit_elem_addr(Reg.RCX, Reg.R11, Reg.RAX,
                                 header=16, scale=4)
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RAX, 0))
            self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.R11))
            self.asm.emit(encode_add_r64_imm32(Reg.R10, 1))
            self.asm.emit(encode_mov_rm64_r64(Reg.RSI, 0, Reg.R10))
            self._emit_jmp(next_label)
            self.asm.label(oob_label)
            self._emit_stop_diagnostic(
                M.dict_update_overflow_message(name, cap))
            self._emit_call_exit(1)

        self.asm.label(next_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RAX))
        self._emit_jmp(loop_label)

        self.asm.label(done_label)
        for _ in range(4):
            self._pop_slot(Reg.RAX)
        self._emit_mov_imm(Reg.RAX, 0)                    # RAX = 0, the None

    def _emit_for_unpack(self, targets: list, blob_reg: Reg, tag: str,
                         stride: int = 0) -> None:
        """Bind a tuple target's elements from the blob pointer in `blob_reg`.

        Each element of the outer blob `[count][e0…]` must itself be a
        `[count][e0…]` blob whose count matches the target's arity; a mismatch
        exits(1), the same signal `a, b = rhs` gives.

        An entry of `targets` is one of three things: a STORE KEY — a name, or a
        `h.<field>` slot key, which `_store_var` dispatches on; a NESTED GROUP, a
        list of entries, which is a second unpack against the element at that
        position; or a `("sub", el)` TAG, a subscript element target whose
        address is computed rather than named.  The first two are needed for one
        construct: arm64's `_tup_slot` answers the same question with
        `("nested", …)` against a name, and a flattening — which is what this
        used to do, counting a nested group's elements into the OUTER arity
        check — made `a, (b, c) = 1, (2, 3)` compare the blob's count of 2
        against a target count of 3 and exit(1) with nothing printed, where arm64
        and CPython both answer a=1 b=2 c=3.  The third is arm64's `("sub", el)`,
        which this backend used to refuse by node type.

        R10 is the blob base across the loop, and all three arms are handled
        rather than assumed about it: a NESTED group is emitted between a
        push/pop of R10 because the recursive call takes R10 for its own base; a
        `("sub", …)` tag is emitted between a push/pop of R10 because
        `_emit_subscript_addr` uses R10 for its own element arithmetic; and a
        STORE KEY cannot disturb R10 at all — every arm of `_store_var` with
        `src == RAX` writes RAX, R11 or memory and never R10 (the one arm that
        does, `src == Reg.R11`, is not reachable from here).

        Both push/pops are 16-byte SLOTS, not bare `push`/`pop`.  The subscript's
        BASE and INDEX are arbitrary expressions and either may contain a call,
        and the System V requirement is 16-byte alignment of RSP at a CALL (see
        `_SLOT`) — an 8-byte push around code that can call puts RSP at 8 mod 16
        there, which `otool -tvV` shows directly on a nested group containing a
        subscript target.  Whether a given callee faults on it is up to the
        callee (nothing measured here did, including `printf` with a `%s`), which
        is exactly why it is worth not emitting.  The nested-group arm had the
        same exposure with no way to reach it; both are the same fix for the same
        reason.
        """
        fn = self.func_name
        # A trailing `*name` leaf binds a REST blob of the element's tail; the
        # arity check then requires `count >= n_fixed` rather than `count ==
        # len(targets)`, and the star's own arm builds the tail blob. This is
        # the x86-64 twin of arm64's `_emit_for_unpack` / its `star_i` branch,
        # and the two must agree or `for a, *rest in [(1,)]` is a build refusal
        # on one machine and a wrong program on the other (the starred
        # for-target defect this arm fixes).
        star_i = -1
        for i, child in enumerate(targets):
            if isinstance(child, str) and child.startswith("*"):
                if i != len(targets) - 1:
                    raise CodegenError(
                        f"starred for-target {child!r} must be last")
                star_i = i
        n_fixed = len(targets) - (1 if star_i >= 0 else 0)
        self.asm.emit(encode_mov_r64_r64(Reg.R10, blob_reg))
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.R10, 0))
        self._if_counter += 1
        uid = self._if_counter
        ok_label = f"{fn}_fu{uid}_ok"
        bad_label = f"{fn}_fu{uid}_bad"
        if star_i >= 0:
            # `count < n_fixed` is the only arity failure a star has — the rest
            # may be empty.
            self.asm.emit(encode_cmp_r64_imm32(Reg.R11, n_fixed))
            self._emit_jcc(COND_L, bad_label)
        else:
            self.asm.emit(encode_cmp_r64_imm32(Reg.R11, len(targets)))
            self._emit_jcc(COND_NE, bad_label)
        self._emit_jmp(ok_label)     # arity matches: skip the exit
        self.asm.label(bad_label)
        self._say_unpacked(Reg.R11, n_fixed if star_i >= 0 else len(targets),
                           star_i >= 0)
        self._emit_call_exit(1)
        self.asm.label(ok_label)
        for i, target in enumerate(targets):
            if isinstance(target, str) and target.startswith("*"):
                self._emit_for_unpack_star_rest(target[1:], tag, n_fixed)
                continue
            # `stride` is 0 for a `[count][e0...]` blob and `M.PAIR_STRIDE` for
            # a dict's `[npairs][k0][v0]...`: a tuple unpack over a dict binds
            # the KEYS, and an element-stride read binds the key and the value.
            # The `0` default is the element stride spelled as "offset 8, then
            # 8 per element" — which is what the dict case is the SAME LINE with
            # a different stride, and both architectures now ask
            # `M.walk_stride` at the one call site that has a container on the
            # right (a `for` over a dict walks at its own stride and hands this
            # function a single already-stepped element, so it does not).
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R10,
                                               8 + (stride or M.ELEM_STRIDE) * i))
            if isinstance(target, list):
                self._push_slot(Reg.R10)
                self._emit_for_unpack(target, Reg.RAX, f"{tag}_n{i}")
                self._pop_slot(Reg.R10)
            elif isinstance(target, tuple):
                self._push_slot(Reg.R10)
                self._emit_subscript_store_reg(target[1], Reg.RAX)
                self._pop_slot(Reg.R10)
            else:
                self._store_var(target, Reg.RAX)

    def _emit_for_unpack_star_rest(self, name: str, tag: str,
                                   n_fixed: int) -> None:
        """Bind `name` to a fresh blob of the tail `[n_fixed, count)`.

        The x86-64 twin of arm64's `_emit_for_unpack_star_rest`, and it has to
        agree with it element for element: the loop runs while `i < rest_count`,
        copies `src[8 + 8*(n_fixed + i)]` to `rest[8 + 8*i]`, and caps the rest
        at 64 elements — the same `rest_cap` arm64 uses — exiting 1 on overflow.
        The bound is a CAP rather than the source's own length so a long tail is
        a loud stop rather than a silent overrun of the reserved blob.

        On entry R10 is the source element's blob base and R11 its count, which
        is what the caller holds across the whole unpack; this routine uses
        RDX/RCX/R8/R9/RAX and leaves R10/R11 alone.
        """
        rest_cap = 64
        offset = self._reserve_blob(8 + 8 * rest_cap,
                                    "a for-star unpacking buffer")
        self._emit_blob_base(offset, Reg.RDX)            # RDX = rest base
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.R11))
        self.asm.emit(encode_sub_r64_imm32(Reg.RCX, n_fixed))  # RCX = rest_count
        self.asm.emit(encode_mov_r64_imm32(Reg.R8, 0))   # R8 = i

        self._while_counter += 1
        w = self._while_counter
        loop = f"{tag}_sl{w}"
        done = f"{tag}_sd{w}"
        oob = f"{tag}_so{w}"
        oob_end = f"{tag}_sx{w}"
        self.asm.label(loop)
        self.asm.emit(encode_cmp_r64_r64(Reg.R8, Reg.RCX))
        self._emit_jcc(COND_AE, done)                    # i >= rest_count
        self.asm.emit(encode_cmp_r64_imm32(Reg.R8, rest_cap))
        self._emit_jcc(COND_AE, oob)                     # i >= cap
        # src address: R9 = R10 + 8 + 8*(n_fixed + i)
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.R8))
        self.asm.emit(encode_add_r64_imm32(Reg.R9, n_fixed))
        self.asm.emit(encode_shift_r64_imm8("<<", Reg.R9, 3))
        self.asm.emit(encode_add_r64_r64(Reg.R9, Reg.R10))
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 8))
        # dst address: R9 = RDX + 8 + 8*i
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.R8))
        self.asm.emit(encode_shift_r64_imm8("<<", Reg.R9, 3))
        self.asm.emit(encode_add_r64_r64(Reg.R9, Reg.RDX))
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.RAX))
        self.asm.emit(encode_add_r64_imm32(Reg.R8, 1))
        self._emit_jmp(loop)
        self.asm.label(done)
        self.asm.emit(encode_mov_rm64_r64(Reg.RDX, 0, Reg.RCX))  # rest[0] = count
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDX))
        self._store_var(name, Reg.RAX)
        self._emit_jmp(oob_end)
        self.asm.label(oob)
        self._emit_call_exit(1)
        self.asm.label(oob_end)

    # ── expressions (result in RAX) ──────────────────────────────────

    def _emit_kept(self, expr, stride: int) -> None:
        """The container `expr` makes, copied out of this frame: RAX. arm64's
        twin says what goes with it."""
        expr._is_kept = None
        try:
            self._emit_expr(expr)
        finally:
            expr._is_kept = stride
        self._materialised.pop(id(expr), None)
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_mov_imm(Reg.RSI, stride)
        self._emit_mov_imm(Reg.RDX, max(self._list_caps.get(id(expr), 0),
                                        self._dict_caps.get(id(expr), 0)))
        self.asm.emit(encode_call_rel32(0))
        self.asm.emit_label_rel32(M.KEEP_BLOCK, here_offset=-4)

    def _emit_expr(self, expr) -> None:
        if M.kept_words(expr):
            self._emit_kept(expr, M.kept_words(expr))
            return
        # An MLIR attribute/type template is refused HERE, at the top of the
        # walk, and for the same reason arm64's twin is: the construct's dotted
        # spelling is a plain member read, so it reaches no subscript and no
        # address computation and used to fall through to a load of a name
        # nothing defines. `is_mlir_template` keys on the base name, so this one
        # call covers the dotted spelling, the single-element bracket and the
        # multi-element bracket, and the text is the shared arch-free one — the
        # two architectures cannot drift on what a template means, which is the
        # failure `limit_mlir_multi_element_template` is pinned against.
        why = M.mlir_template_refusal(expr)
        if why is not None:
            raise CodegenError(why)
        # Likewise a `...`. This one MATTERS here: it used to fall through to
        # `_unsupported_expr_message`, which appends "container and string
        # values are not" — false of a `...`, and a claim that sent the reader
        # looking for a list the file does not contain. Shared text with arm64.
        why = M.ellipsis_refusal(expr)
        if why is not None:
            raise CodegenError(why)
        # The RECEIVER of an inlined `__init__`, and the FIELD of one.  Neither
        # is in the source: they are what `model.init_receiver_rewrite` turned
        # `self` into once the body's stores were decided to run at the
        # construction site, because the block that object is being built in is
        # THIS call site's and its address is what `self` meant.  Asked here, at
        # the top of the walk, so that everything downstream — the argument
        # binder, the outgoing-argument area, the callee's frame-holder contract
        # — is the code a method call has always run on this backend too.
        if isinstance(expr, (M.CtorReceiver, M.CtorField)):
            self._emit_ctor_receiver(expr)
            return
        if isinstance(expr, M.FloatPrintOperand):
            self._emit_float_print_operand(expr)
            return
        if isinstance(expr, M.GuardedPrintOperand):
            self._emit_guarded_print_operand(expr)
            return
        if isinstance(expr, M.TemplatePrintOperand):
            self._emit_template_print_operand(expr)
            return
        if isinstance(expr, M.TemplatePartPrintOperand):
            self._emit_template_part_print_operand(expr)
            return
        if isinstance(expr, F.IntLiteral):
            self._emit_mov_imm(Reg.RAX, expr.value)
            return

        if isinstance(expr, F.BoolLiteral):
            self._emit_mov_imm(Reg.RAX, 1 if expr.value else 0)
            return

        if isinstance(expr, F.NoneLiteral):
            self._emit_mov_imm(Reg.RAX, 0)
            return

        if isinstance(expr, F.IdentExpr):
            # A `comptime NAME = …` binding is a compile-time constant, not a
            # local: no register or slot was ever assigned to it, so the
            # ordinary `_load_var` below would read whatever happens to be in a
            # slot. Materialize the folded value instead. Consulted for EVERY
            # expression context, not just other comptime ones, because a
            # version of this that only looked in comptime contexts read an
            # ordinary use of a `comptime` name as a local and silently
            # emitted 0 (see mojo/middle/comptime.py's rule 3).
            if expr.name in self._comptime_vals:
                self._emit_comptime_read(expr.name)
                return
            # Python singletons parse as bare idents (True/False are
            # BoolLiterals; None stays an IdentExpr). Materialize them as
            # integers so `x is None` compares against 0 rather than against
            # whatever a register happens to hold.
            if expr.name in ("None", "True", "False"):
                self._emit_mov_imm(
                    Reg.RAX, {"None": 0, "True": 1, "False": 0}[expr.name])
                return
            self._load_var(expr.name, Reg.RAX)
            return

        if isinstance(expr, F.FloatLiteral):
            # The literal's IEEE BINARY64 PATTERN as a 64-bit immediate.  It
            # used to be `int(expr.value)` — truncation toward zero, which is
            # what a C cast does and which is exactly wrong here: `1.5` became
            # the integer 1, so `printf("%f", 1.5)` printed `1.000000` and
            # `1.5 + 2.25` was `ADD` of 1 and 2.  `_emit_mov_imm` already picks
            # the ten-byte `MOVABS` form for a pattern with the high bit set,
            # which every negative and every large double has — see
            # `encode_mov_r64_imm64`'s own note on why that form is not optional.
            self._emit_mov_imm(Reg.RAX, M.float_literal_bits(expr.value))
            return

        if isinstance(expr, F.StringLiteral):
            # The literal's ADDRESS is the value: a string is a pointer to
            # bytes appended after the code, materialized with a RIP-relative
            # LEA whose displacement the assembler back-patches once the data
            # label is known. Interned by content, so equal literals share one
            # address. Mirrors the arm64 backend's ADRP+ADD of the same data.
            self.asm.emit(encode_lea_r64_rip(Reg.RAX, 0))
            # -4, not -3: the 7-byte encoding is REX, opcode, ModRM, disp32,
            # so the displacement FIELD starts 4 bytes before the end (and
            # there is no SIB byte in front of it to skip).
            self.asm.emit_label_rip(self._intern_string(expr),
                                    here_offset=-4)
            return

        if isinstance(expr, F.TstringLiteral):
            # A `.mojo` t-string is the language's rendered TString text (a
            # string), not a PEP 750 Template object; a `.py` t-string builds a
            # Template. The source language decides which.
            if not self.python_source:
                self._emit_tstring_rendered(expr)
            else:
                self._emit_tstring(expr)
            return

        # A Template's array-field read (`t.strings[i]`, `t.interpolations[i]
        # .value`), asked before the member and subscript arms below, which
        # would read the Template's struct as a frame slot or a blob. The
        # arm64 twin asks the same question at the same point in its walk.
        if self._emit_template_field(expr):
            return

        if isinstance(expr, F.UnaryOp):
            self._emit_unary(expr)
            return

        if isinstance(expr, F.BinaryOp):
            self._emit_binop(expr)
            return

        if isinstance(expr, F.CompareChain):
            self._emit_compare_chain(expr)
            return

        if isinstance(expr, F.CallExpr):
            self._emit_call(expr)
            return

        if isinstance(expr, F.TernaryExpr):
            # `a if c else b` — same branch shape as if/else, both arms leave
            # their value in RAX, joined at the end.
            self._if_counter += 1
            tid = self._if_counter
            fn = self.func_name
            else_label = f"{fn}_tern{tid}_else"
            end_label = f"{fn}_tern{tid}_end"
            self._emit_truthy_word(expr.condition)
            self._emit_branch_if_false(else_label)
            self._emit_expr(expr.then_val)
            self._emit_jmp(end_label)
            self.asm.label(else_label)
            self._emit_expr(expr.else_val)
            self.asm.label(end_label)
            return

        if isinstance(expr, F.Comprehension):
            self._emit_comprehension(expr)
            return

        if isinstance(expr, F.DictExpr):
            self._emit_dict(expr)
            return

        if isinstance(expr, F.SetExpr):
            # A set lowers as a list blob (see the arm below); its elements are
            # DISTINCT in CPython, so the ones whose word is known at compile
            # time are deduplicated before the list is emitted.
            kept, dropped = M.set_literal_distinct_elements(expr.elements)
            if kept is not None:
                self._emit_deduped_set(expr, kept, dropped)
                return
            self._emit_set_literal(expr)
            return

        if isinstance(expr, (F.ListExpr, F.TupleExpr)):
            # TupleExpr and ListExpr have identical `elements` and one blob
            # layout, so they share an emitter rather than two parallel ones.
            self._emit_list(expr)
            return

        if isinstance(expr, F.SubscriptExpr):
            self._emit_subscript(expr)
            return

        if isinstance(expr, F.SliceExpr):
            # `obj[a:b]` parses as a SliceExpr carrying the object; the other
            # spelling, a subscript whose INDEX is a slice, is handled inside
            # _emit_subscript.
            self._emit_slice_parts(expr.obj, expr.start, expr.stop,
                                   expr.step)
            return

        if isinstance(expr, F.AwaitExpr):
            # No event loop: await e ≡ e.
            self._emit_expr(expr.value)
            return

        if isinstance(expr, F.YieldExpr):
            # Generator lowered as a plain function: yield e leaves e in RAX
            # (the "send" result is not modeled — compile-only).
            if expr.value is not None:
                self._emit_expr(expr.value)
            else:
                self._emit_mov_imm(Reg.RAX, 0)
            return

        if isinstance(expr, F.WalrusExpr):
            self._emit_expr(expr.value)
            self._store_var(expr.name, Reg.RAX)
            self._note_binding(expr.name, expr.value)
            return

        if isinstance(expr, F.LambdaExpr):
            # Lifted by build._lift_lambdas at call/assign sites; a residual
            # bare lambda (argument position) has no address to take without
            # a function-pointer representation, so it reads as 0.
            self._emit_mov_imm(Reg.RAX, 0)
            return

        if isinstance(expr, F.MemberExpr):
            # `DType.<member>` is a VALUE naming a type — `dtype == DType.int32`
            # is how `std/testing/prop/random.mojo:304` asks a question — and
            # the value is the member's tag, the same word the bare `Int32` is.
            # Asked BEFORE the member path below, which would look for a frame
            # slot named `DType.int32`, find none, and read the field as 0 —
            # which is a wrong answer rather than a refusal, and the one this
            # whole path is arranged to avoid.
            tag = M.type_value_tag(expr)
            if tag is not None:
                self._emit_mov_imm(Reg.RAX, tag)
                return
            if M.is_dtype_member_access(expr):
                # `DType.float8_e4m3fn` and its siblings: a real Mojo type whose
                # NAME is in no table on this path, so there is no tag to
                # compute. Refused by name here, because the arm below reads the
                # field as 0 — a wrong answer rather than a refusal.
                raise CodegenError(M.dtype_member_refusal("DType", expr.member))
            if self._expr_str_kind(expr.obj) == M.TEMPLATE_KIND:
                # The arm64 twin's arm, at the same place: the BARE fields
                # (`t.strings`, `t.interpolations`, `t.values`) and the
                # subscripted reads are lowered by `_emit_template_field`,
                # so what reaches here is a member the struct does not
                # carry (`t.foo`, `t.count`) — CPython raises
                # `AttributeError` for it, and this path's non-frame member
                # reads answer 0, which for a Template field would be a
                # plausible wrong answer instead of the refusal the value
                # deserves.
                raise CodegenError(M.template_member_refusal(expr))
            if self._expr_str_kind(expr.obj) == M.TEMPLATE_INTERP_KIND:
                # An Interpolation RECORD — `ys[0]` off an interpolations
                # tuple, the one word the tuple's element kind names. The
                # member reads are the record's own field loads, at the same
                # offsets `_emit_template_field` uses for
                # `<T>.interpolations[i].<member>` (the record the struct
                # walk lands on is the record this word holds), and
                # `.conversion` is the same helper-spelled text the direct
                # shape answers. Any OTHER member is refused by name: CPython
                # raises `AttributeError`, and the slot-key fall-through
                # below would read the record's first word as the field.
                # arm64's twin carries the same arm.
                if expr.member not in ("value", "expression",
                                       "format_spec", "conversion"):
                    raise CodegenError(M.template_member_refusal(expr))
                self._emit_expr(expr.obj)            # RAX = the record
                if expr.member == "conversion":
                    # RAX holds the record, and RDI is where the helper
                    # takes its argument; its `char *` answer comes back in
                    # RAX (the same call the direct shape makes).
                    self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
                    self._emit_extern_call(M.TSTRING_CONVERSION_HELPER)
                else:
                    member_off = {
                        "value": self._TSTR_IVALUE,
                        "expression": self._TSTR_IEXPR,
                        "format_spec": self._TSTR_ISPEC,
                    }[expr.member]
                    self._emit_tstr_word_load(Reg.RAX, member_off, Reg.RAX)
                return
            if isinstance(expr.obj, F.IdentExpr) and expr.member == "length":
                info = M.simd_bound_info(self._cur_fn, expr.obj)
                if info is not None:
                    try:
                        n = int(info[1])
                    except Exception:
                        n = None
                    if n is not None:
                        self._emit_mov_imm(Reg.RAX, n)
                        return
            # A receiver FIELD of a by-reference struct is real memory:
            # `mov rax, [holder + 8*slot]`. Anything else has no object model
            # here — evaluate the base for its side effects, read the field as
            # 0 — which is the same compile-only reading as before, kept
            # because it is what every non-frame member access on this path
            # already does.
            key = _member_slot_key(expr)
            if key is not None and key in self._frame_slots:
                self._load_var(key, Reg.RAX)
                return
            # A NESTED frame slot, which is two loads and is routed through
            # `_load_var` for exactly that reason.  It has to be a SEPARATE
            # branch here rather than a longer key in `_frame_slots`: the
            # guard below refuses any dotted key that is not a one-load slot, so
            # a nested key left to fall through would be refused by the guard
            # rather than read — and the arm64 twin, whose `_emit_expr` defers to
            # `_load_var` for every key, would answer it.  One backend refusing
            # and the other computing is the divergence this pair must not have.
            if key is not None and key in self._frame_nested_slots:
                self._load_var(key, Reg.RAX)
                return
            # …except a chain DEEPER than a frame slot, which is a field of a
            # field and must not be read as the 0 below. arm64's second line at
            # the same shape refuses it too, and both are here because the two
            # backends must not disagree about which programs they can answer:
            # one reading 0 and one reading a scratch register is exactly the
            # kind of split this gate exists to catch, and it is a silent one.
            # A `h.f.m(...)` CALL does not come through here — the call path
            # reads `h.f` as a value receiver and dispatches on the method.
            if key is not None and "." in key \
                    and key not in self._frame_nested_slots \
                    and key.split(".", 1)[0] in self._frame_holders:
                raise CodegenError(
                    f"{key} reads a field of a field through the receiver "
                    f"{key.split('.', 1)[0]} and reached a value position, where "
                    f"a frame slot has no second layout to offer: the word in "
                    f"the slot is a value, and this path will not read a word "
                    f"as though it were a struct's storage")
            # A field read off a call that RETURNS A FRAME: `fwd(r).a`,
            # `r.give().x`.  The base is the block this function reserved for
            # that call's result, so the field is one load at `base + 8*slot` —
            # the same access a named holder gets, with the address arriving
            # from the call rather than from a register.  Checked before the
            # refusal below, which would otherwise report a field access whose
            # base this path cannot name, and which is right about every OTHER
            # non-holder base.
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
                    self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX,
                                                      8 * slot))
                    return
                # …and the same read off a POINTER's `.value()`, which is the
                # other way a frame arrives without a block to copy it into: the
                # address is the pointer's own word, so the field is one
                # `mov` at `(%rax)` straight after the receiver is evaluated.
                # The arm above cannot serve this shape — it reserves and copies,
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
                    self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RAX,
                                                      8 * slot))
                    return
            self._emit_expr(expr.obj)
            # …and a field access whose base is NOT a frame holder is REFUSED,
            # not read as 0.  This is the x86-64 half of
            # `byref_one_name_two_widths_agree` / `one_field_struct_field_read_
            # is_correct_on_arm64`, and it is the same defect the store half
            # above had: `h.v` through a parameter is a real field read with no
            # field layout to read from, and 0 is a plausible-looking wrong
            # number.  Measured on the pre-change tree for ONE program:
            # arm64 exited 1 (right, by accident — `h` is argument 0, so it is
            # X19 and `_load_var`'s fall-through read X19) and x86-64 exited 0
            # (wrong).  Two architectures, one source, two answers.  The words
            # are the shared model's, so both arches print the same line — and
            # both spell the BASE (`a[0]`, not `…`), because the base is what
            # the sentence is about.
            #
            # The base is EMITTED first, for the reason the store arm above
            # gives and `model.member_access_refusal` argues.
            self._emit_expr(M.member_base_node(expr))
            raise CodegenError(M.member_access_refusal(
                expr, self.func_name, self._frame_holders))

        raise CodegenError(self._unsupported_expr_message(expr))

    def _unsupported_expr_message(self, expr) -> str:
        """Why an expression has no lowering, naming the construct.

        The container and string forms need a heap/blob runtime (a list blob
        is [count][elements…], a dict a pair blob, a string an interned
        address) that neither the toy x86-64 path this was ported from nor
        lib/ProofLib.lean's x86-64 model describes. Saying so beats emitting
        something that runs and computes the wrong answer."""
        import fire_compiler as F
        if isinstance(expr, F.DottedLiteral):
            return (f"unsupported expression DottedLiteral on the formal "
                    f"x86-64 path: dot-relative enum variant '{expr.path}' "
                    f"requires type context to resolve. Use the fully qualified "
                    f"name (e.g., EnumName.{expr.path}) or a type annotation.")
        return (f"unsupported expression {type(expr).__name__} on the formal "
                f"x86-64 path: the integer/boolean surface is lowered, "
                f"container and string values are not")

    def _emit_unary(self, expr) -> None:
        # `-s` is negation of an address and `~s` is a bit complement of one,
        # and both are refused with `model.string_unary_refusal`, which holds
        # the message and the measurements; asking here is what makes the two
        # architectures refuse the same thing. `not` is NOT in that table any
        # more: it goes through `_emit_truthy_word` below, so it is the same
        # `strlen` `if s:` makes and not a pointer test — see the arm there and
        # the docstring on `model.string_unary_refusal` for the measurement.
        ureason = M.string_unary_refusal(
            expr.op, self._expr_str_kind(expr.operand),
            M.spelled(expr.operand))
        if ureason is not None:
            raise CodegenError(ureason)
        if expr.op == "not":
            self._emit_truthy_word(expr.operand, Reg.RAX)
            self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
            self._emit_setcc_bool(Reg.RAX, "sete")
            return
        if expr.op == "-":
            if self._expr_str_kind(expr.operand) == M.FLOAT_KIND:
                # `XOR` with the sign mask, and NOT `NEG` on the bit pattern.
                # `NEG` on 0xBFE0000000000000 (`-0.5`) produces the bit
                # pattern of a DENORMAL — a different number that happens to be
                # small, which is why the defect survives a test on ordinary
                # values: `int(-0.5)` answered -8 where CPython answers 0,
                # measured on both architectures before this arm.  Flipping the
                # sign bit is what `-x` means, and it is the only way to get
                # `-0.0` from `+0.0` — `0.0 - 0.0` is `+0.0`.
                #
                # There is no `FSUBPD`-free negation that is one instruction
                # here the way `FNEG` is on arm64, so the mask is materialized:
                # `MOVABS` of 0x8000000000000000 and an `XORPD`.  Two
                # instructions, and `xorpd %xmm0, %xmm0` cannot be it — that
                # XORs the two operands together, which for a mask built by a
                # subtraction would zero it.
                self._emit_expr(expr.operand)
                self._emit_mov_imm(Reg.R11, 0x8000000000000000)
                self.asm.emit(encode_movq_xmm_rm64(1, Reg.R11))
                self.asm.emit(encode_movq_xmm_rm64(0, Reg.RAX))
                self.asm.emit(encode_xorpd_xmm(0, 1))
                self.asm.emit(encode_movq_r64_xmm(Reg.RAX, 0))
                return
            self._emit_expr(expr.operand)
            self.asm.emit(encode_neg_r64(Reg.RAX))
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
            self._emit_expr(expr.operand)
            self.asm.emit(encode_not_r64(Reg.RAX))
            self._emit_trunc(self._ttype(expr.operand))
            return
        if M.is_ownership_transfer(expr):
            # `x^` — see formal/model.py: a compile-time-only marker, so the
            # value flows straight through on every formal path. This branch is
            # what made `^` a REFUSAL on x86-64 for an integer: the arm64
            # `_emit_expr` has had one since wave 5, this file did not, so the
            # two backends answered `var t = a^` differently (arm64 emitted the
            # value, x86-64 raised `unsupported unary operator '^' on the formal
            # x86-64 path`) for a construct with one meaning. It refused correct
            # stdlib Mojo: `std/builtin/swap.mojo` builds on arm64 and is refused
            # here, and `bugs/FORMAL_known_limits.md` §6.5 has carried it as
            # "x86-64-side work of a sitting" since. It is the same shape as the
            # `~` case above, and for the same reason: the ARM side names both
            # operators it lowers rather than falling through to a refusal.
            # `x^` on a STRING is refused above, before this, by the same
            # `string_unary_refusal` the other operators ask.
            self._emit_expr(expr.operand)
            return
        raise CodegenError(
            f"unsupported unary operator {expr.op!r} on the formal x86-64 "
            f"path")

    def _emit_setcc_bool(self, reg: Reg, mnem: str) -> None:
        """reg = 0/1 from the flags: SETcc the low byte, then zero-extend.

        The zero-extension is not optional — a SETcc leaves the rest of the
        register's old bits in place, and a stale high word would make every
        later comparison of the same value wrong."""
        self.asm.emit(_SETCC[mnem](reg))
        self.asm.emit(encode_movzx_r64_r8(reg, reg))

    def _emit_binop(self, e: F.BinaryOp) -> None:
        op = e.op
        # A Template `.conversion` compared with `None` (or with the string
        # `"None"`, its own no-conversion spelling) is refused here, ahead
        # of every compare arm — and in `_emit_compare_chain` too, whose
        # links never reach this method.
        self._refuse_template_conversion_none_compare(op, e.left, e.right)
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
        #
        # A SET ALGEBRA is decided further down, at the one site that asks
        # `set_algebra_refusal` for every two-blob shape (see the `&`/`-`/`^`
        # guard below the union gate), so it is NOT answered here: a second
        # two-set guard at this point would pre-empt that site and let the two
        # spellings of one operator word the refusal differently.
        reason = M.string_binary_refusal(
            op, self._expr_str_kind(e.left), self._expr_str_kind(e.right),
            left=e.left, right=e.right, fn=self._cur_fn,
            untyped_callee=self._untyped_callee,
            left_is_set=self._expr_is_set_like(e.left),
            right_is_set=self._expr_is_set_like(e.right))
        if reason is not None:
            raise CodegenError(reason)
        # `+` on two Templates is LOWERED onto `mojo_template_concat`.
        if (op == "+" and self._expr_str_kind(e.left) == M.TEMPLATE_KIND
                and self._expr_str_kind(e.right) == M.TEMPLATE_KIND):
            self._emit_expr(e.left)
            self._push_slot(Reg.RAX)          # save left
            self._emit_expr(e.right)
            self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RAX))  # right -> RSI
            self._pop_slot(Reg.RDI)           # left -> RDI
            self._emit_extern_call(M.TSTRING_CONCAT_HELPER)
            return
        # `+` on two strings is LOWERED onto the runtime string buffer —
        # the gate above answers None for exactly this shape
        # (`model.string_concat_refusal`), and asking it here, after the
        # gate, keeps one admission rule in the model rather than two in
        # the backends. A pointer operand never reaches this arm (the
        # gate still refuses it); the augmented form keeps its own
        # refusal in its own emitter.
        if self._vkinds.concatenates_strings(e, self._expr_str_kind):
            self._emit_str_concat(e)
            return
        # `|` on a container is a SET UNION only between two SETS, and it has
        # to be asked HERE rather than at the concat branch below: that branch
        # recognises a container by `_is_container_expr`, which on this backend
        # does list `F.DictExpr` but still misses a NAME bound to a dict when
        # nothing else in the function is a container expression, so the two
        # architectures' gates would cover different shapes. `_expr_str_kind`
        # classifies every blob — a dict is a counted blob too — so this is the
        # one site that knows, and `model.container_union_refusal` is the one
        # decision, so a pair of operands cannot get one answer from one
        # architecture and a different one from the other. Measured on this
        # tree, arm64 before the gate: `{"a": 1} | {"b": 2}` reported 1 where
        # CPython reports 2, and `[1, 2] | [3]` reported 3 where CPython raises
        # TypeError. `+` is deliberately not gated: a concatenation is exactly
        # what CPython means by `+` on two lists and two tuples.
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
        # measured bug the gate exists for (`s & {2}` answered 2 on arm64 and
        # 163061056 here; `s - {2}` SIGSEGVed on both).  This backend now has
        # its own `_emit_set_op` (the same per-element membership scan arm64's
        # is), so the two-set case is an ANSWER on both machines rather than
        # an arm64-only lowering, and `backend_has_emitter=True` is the truth
        # for the refusal below: a not-two-sets pair is CPython's `TypeError`.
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
        if op in _CMP_CONDS:
            unsigned, signed = _CMP_CONDS[op]
            # A FRAME ADDRESS has no order, and the compare below would decide
            # one by where the allocator put the two objects.
            self._refuse_frame_order_operand(op, e.left)
            self._refuse_frame_order_operand(op, e.right)
            if op in ("==", "!=") and self._emit_strcmp(e.left, e.right, op):
                return
            if self._emit_float_cmp_or_none(e, op):
                return
            self._emit_cmp(e.left, e.right, unsigned, signed)
            return

        # Python `and`/`or` return the deciding OPERAND, not a bitwise mix
        # of the two, so they branch rather than hitting the ALU table.
        if op in ("and", "or"):
            self._emit_and_or(e.left, e.right, is_or=(op == "or"))
            return

        # IEEE-754 binary64.  Asked HERE, after the comparisons and the
        # short-circuit operators and before the integer ALU, because the three
        # claims overlap and this is the one place that knows both operand kinds
        # before either lowering runs: `*` is a repetition for a blob and an
        # `MULSD` for a double, `+` is a concat for a blob and an `ADDSD`, and
        # `/` is a truncating integer divide for two words and a `DIVSD` for
        # two doubles.  `model.float_binary_refusal` is the one decision both
        # backends ask, and it REFUSES the two shapes that would otherwise be
        # silently wrong: a mixed double/integer pair (there is no promotion
        # here, and picking a side loses either a fraction or a rounding) and
        # `//`/`%`/`**` on two doubles (the integer lowering of each is
        # reachable, and truncating `7.0 // 2` to `3` is not CPython's `3.0`).
        if self._emit_float_binary_or_refuse(e, op):
            return

        # List/set concat, either because we are under a container context (a
        # for-iterable or a membership RHS) or because one side is visibly a
        # container literal / producer.
        if op in ("+", "|") and not M.is_scalar(e) \
                and (self._container_ctx > 0
                     or self._is_container_expr(e.left)
                     or self._is_container_expr(e.right)):
            if op == "|":
                # `container_union_refusal` above has already refused every
                # `|` shape except two SETS, so this IS a set union.  It used
                # to be lowered as a plain CONCATENATION — answering
                # `[1, 2] | [2, 3]` with `[1, 2, 2, 3]`, a list with a repeat,
                # which sums to 8 where CPython says 6 — and then refused on
                # this backend once the gate landed, because there was no
                # union emitter here.  There is now: `_emit_set_union` is the
                # same copy-then-dedup loop arm64 runs, so the operator is an
                # answer on both machines.
                self._emit_set_union(e.left, e.right)
                return
            self._emit_list_concat(e.left, e.right)
            return

        # `xs * n` is a REPETITION and never reached the ALU table before
        # `_emit_list_repeat` existed: both operands were blob addresses there
        # and the multiply scaled one of them. See that method's measurement.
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
                # The shared fold-locals reader (arm64's repetition arm
                # asks the same one): a count over names bound exactly
                # once at top level to literal values is readable here.
                n = M.folded_repetition_count(count_expr, self._cur_fn)
            if n is None:
                raise CodegenError(M.list_repeat_count_refusal(
                    M.spelled(e), M.spelled(count_expr)))
            self._emit_list_repeat(blob, n)
            return

        if op in ("in", "not in"):
            self._emit_membership(e.left, e.right, invert=(op == "not in"))
            return

        if op in _ALU_RR:
            # `p + k` on a POINTER is ELEMENT arithmetic: Mojo's
            # `Pointer[T].__add__` moves `k` elements, so without the scale
            # `p + 1` on a `Pointer[Int64]` reads the second element's address.
            # `model.pointer_offset_scale` is the ONE predicate that says when,
            # and `_offset_scale` makes the same call when the load asks whether
            # the address is already scaled — so this backend, arm64's arm and
            # the dereference that reads the result cannot disagree. A one-byte
            # pointee is the identity scale and emits nothing, so every `char *`
            # program is byte-identical to what it was.
            scale = (M.pointer_offset_scale(self._cur_fn, e)
                     if op in ("+", "-") else None)
            # `model.int_overflow_traps`'s two halves, asked in the order the
            # value exists, with the same shared predicate arm64's ALU arm asks
            # it with: the build-time half — a `+`, `-` or `*` whose operands
            # the build can FOLD is decided now, and a refusal carrying the
            # exact CPython value is a better answer than a wrapped number or
            # a status code — and the run-time half, the same predicate over a
            # value the build CANNOT know, which a plain `ADD`/`SUB`/`IMUL`
            # used to answer with the hardware's modulo-2^64 wrap (on `//`'s
            # neighbour the two machines did not even fail the same way); the
            # integer overflow traps now prevent silent wrap. That
            # half is the flag the ALU leaves plus `_emit_int_overflow_trap`,
            # the branch into the trap block. The build-decidable case that
            # FITS stays on the plain instruction for the reason arm64's arm
            # gives: the branch the run can never take is a bigger proof for
            # the same theorem. "The build knows" is the SAME test
            # `fold_overflow` applies to its own tuple — both operands fold to
            # a NON-BOOL int — because a folded `True` is unknown to IT, and a
            # `True + n` that the build does not refuse must be the one the
            # run checks.
            result_t = common_type(self._ttype(e.left), self._ttype(e.right))
            checked = False
            if M.int_overflow_traps(op, result_t, pointer_arith=bool(scale)):
                reason = M.fold_overflow(op, e.left, e.right, result_t,
                                         pointer_arith=bool(scale))
                if reason:
                    raise CodegenError(reason)
                decided = all(isinstance(v, int) and not isinstance(v, bool)
                              for v in (M.fold_literal_expr(e.left),
                                        M.fold_literal_expr(e.right)))
                checked = not decided
            self._emit_two_sided(e.left, e.right, _ALU_RR[op], Reg.R11,
                                 scale=scale)
            if checked:
                # `scale` is None here by construction: a pointer offset scales
                # its right operand with its own `IMUL`, and
                # `int_overflow_traps` answers False for `pointer_arith`, so
                # the OF the `JO` below reads is the ALU's and not the scaling
                # multiply's.
                self._emit_int_overflow_trap(op)
            if op in ("+", "-", "*"):
                self._emit_trunc(result_t)
            return

        if op in ("/", "//", "%"):
            self._emit_div_mod(e, op)
            return

        if op in ("<<", ">>"):
            self._emit_shift(e, op)
            return

        if op == "**":
            self._emit_pow(e)
            return

        raise CodegenError(
            f"unsupported binary operator {op!r} on the formal x86-64 path")

    def _emit_two_sided(self, left, right, alu, scratch: Reg,
                        scale: int = None) -> None:
        """left OP right, both in RAX on exit.

        The left operand is pushed while the right one is evaluated because
        evaluating an expression clobbers RAX, and a nested call clobbers
        every caller-saved register.

        `scale` multiplies the RIGHT operand by an element width first, and it
        is the pointer-arithmetic scale (`_emit_binop`'s own comment has the
        measurement). It goes through `encode_imul_r64_r64_imm`, the same
        encoder and the same imm8 form `p[i]` uses, so there is one signed
        three-operand multiply in this backend rather than two spellings of it.
        """
        self._emit_expr(left)
        self._push_slot(Reg.RAX)
        self._emit_expr(right)
        self.asm.emit(encode_mov_r64_r64(scratch, Reg.RAX))
        if scale:
            self.asm.emit(encode_imul_r64_r64_imm(scratch, scratch, scale))
        self._pop_slot(Reg.RAX)
        self.asm.emit(alu(Reg.RAX, scratch))

    def _emit_int_overflow_trap(self, op: str) -> None:
        """The `JO` into an inline overflow trap, and the trap itself.

        The instruction-level twin of arm64's `_emit_int_overflow_trap`, and
        one `JO` where arm64's check is a `B.vs` or a `CBNZ`, because here the
        flag IS the test: `ADD` and `SUB` set OF on a signed overflow, and the
        two-operand `IMUL` sets OF and CF when the 64-bit product does not
        fit — the fact `lib/X86.lean`'s flag models carry, and the reason
        arm64 (whose `MUL` writes no flag at all) has to compute the high
        half with `SMULH` and compare it where this reads one flag. The
        caller has just emitted the ALU into RAX with the right operand in
        the scratch, and nothing here preserves a register: the block ends
        in an exit, so the value the operation was computing is not live on
        the far side.

        Not `_record_cond_branch`: no AST condition is behind the branch, and
        recording it would claim a source-level `if` the program never wrote
        — the reading arm64 applies to its own guards, and the one this
        branch's proof consumer needs before it maps recorded branches to
        source conditions.

        Both calls in the block are recorded as compiler traps, the way
        `_emit_stack_floor_guard` records its own: an unrecorded `write` or
        `exit` reads as a call the PROGRAM makes and suppresses every run
        test in the image.
        """
        self._if_counter += 1
        tid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_ovf{tid}_t"
        ok = f"{fn}_ovf{tid}_k"
        self._emit_jcc(COND_O, trap)
        self._emit_jmp(ok)
        self._emit_int_overflow_trap_block(op, trap, ok)

    def _emit_int_overflow_trap_block(self, op: str, trap: str, ok: str) -> None:
        """The overflow trap block every entry shape on this backend branches
        into: the label, the diagnostic call, and the exit call.

        The shared half of `_emit_int_overflow_trap` (the `JO` after a
        `+`/`-`/`*`) and `_emit_int_overflow_precheck` (the sentinel before a
        `//`), which need the block without either of their branches. Both
        calls in it are recorded as compiler traps, the way
        `_emit_stack_floor_guard` records its own: an unrecorded `write` or
        `exit` reads as a call the PROGRAM makes and suppresses every run
        test in the image.
        """
        self.asm.label(trap)
        self._compiler_trap_addrs.append(
            self._emit_overflow_diagnostic_call(M.int_overflow_trap_message(op)))
        self._compiler_trap_addrs.append(
            self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS))
        self.asm.label(ok)

    def _emit_int_overflow_precheck(self, op: str) -> None:
        """The `//` overflow PRE-check, and the trap it falls into.

        The instruction-level twin of `_emit_int_overflow_trap`, but the branch
        PRECEDES the instruction it protects, because here the flag IS the
        death: `IDIV` of `INT64_MIN, -1` raises `#DE` and the image dies on
        SIGFPE (measured on this machine) before any flag exists to read, and
        the arm64 twin measured no flag its `SDIV` sets on the pair either, so
        the check is the sentinel over the two operands — the one division
        whose answer does not fit, and the one exact pair that overflows it —
        and the two machines spell the same sentinel:

            CMP R11, -1            ; the overflow DIVISOR
            JNE ok
            MOV R10, 0x8000000000000000   ; INT64_MIN, the overflow DIVIDEND
            CMP RAX, R10
            JNE ok
            <the trap block>
        ok:
            CQO ; IDIV R11         ; the divide the check protects

        The caller is the divide arm with RAX = dividend and R11 = divisor.
        R10 is the backend's declared scratch and nothing between here and the
        divide reads it, and the taken path ends in an exit, so nothing here
        preserves a register.

        Not `_record_cond_branch`, for the reason `_emit_int_overflow_trap`
        states: no AST condition is behind the branch, and recording it would
        claim a source-level `if` the program never wrote.
        """
        self._if_counter += 1
        tid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_ovf{tid}_t"
        ok = f"{fn}_ovf{tid}_k"
        self.asm.emit(encode_cmp_r64_imm8(Reg.R11, -1))
        self._emit_jcc(COND_NE, ok)
        self.asm.emit(encode_mov_r64_imm64(Reg.R10, M.INT64_MIN))
        self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R10))
        self._emit_jcc(COND_NE, ok)
        self._emit_int_overflow_trap_block(op, trap, ok)

    def _emit_strcmp(self, l, r, op: str) -> bool:
        """`l == r` / `l != r` on two STRINGS as `strcmp(l, r) == 0`.

        True if it emitted, 0/1 in RAX, the same shape `_emit_cmp` produces for
        an integer — so every consumer of a comparison's value works unchanged,
        which is the whole reason this backend needs only one hook where arm64
        needs two (it has a separate flag-consuming branch path).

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
        is shared with the arm64 backend so they cannot come apart there.

        RDI, not RAX, for the second operand: an expression leaves its value in
        RAX and the first ARGUMENT register is RDI, and `strcmp` dereferences
        both. Omitting the move is a fault inside libc rather than a wrong
        answer, which is the same trap `_emit_str_affix` documents.
        """
        if M.string_comparison_lowering(
                op, self._expr_str_kind(l), self._expr_str_kind(r),
                l, r) != M.STRING_COMPARE_CONTENT:
            return False
        # push l, then r  =>  [rsp] = r, [rsp+16] = l. The same two-slot shape
        # `_emit_str_affix` uses, and for the same reason: an expression leaves
        # its value in RAX and a nested call clobbers every caller-saved
        # register, so both operands have to survive the calls.
        self._emit_expr(l)
        self._push_slot(Reg.RAX)
        self._emit_expr(r)
        self._push_slot(Reg.RAX)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))    # r
        self.asm.emit(encode_mov_r64_r64(Reg.RDI, Reg.RAX))
        self._emit_extern_call("strlen")                  # RAX = len(r)
        self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))     # n = len(r) + 1
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))
        self.asm.emit(encode_mov_r64_rm64(Reg.RDI, Reg.RSP, 16))   # l
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.RSP, 0))    # r
        self._emit_extern_call(M.STRING_COMPARE_SYMBOL)
        # The flags must come from the RESULT, not the callee's residue:
        # `_emit_setcc_bool` reads whatever flags are live, and the extern
        # call just made left its own. Measured (lldb, on a 104-char
        # Template repr text): `strncmp` returned 0 in RAX with ZF CLEAR
        # (its vectorized equal path), so `sete` answered 0 and
        # `a == a` printed 0 on this backend — short strings survived by
        # luck, the scalar loop ending with ZF set. `test rax,rax` here
        # makes the setcc read the result on every path.
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._emit_setcc_bool(Reg.RAX, "sete" if op == "==" else "setne")
        # Into R11, never RAX: `_pop_slot` WRITES its target, and popping into
        # RAX would throw away the 0/1 the setcc just produced. Same trap, same
        # fix, as `_emit_str_affix`.
        self._pop_slot(Reg.R11)
        self._pop_slot(Reg.R11)
        return True

    def _emit_float_binary(self, op: str, l, r) -> None:
        """`l op r` on two doubles as one SSE2 operation, RAX = the result.

        Four instructions after the operand separation, and each is
        load-bearing:

        * the two `MOVQ`s put the operands in XMM0/XMM1, because the integer ALU
          would add the PATTERNS — `1.5 + 2.25` was `ADD` of 0x3FF8000000000000
          and 0x4002000000000000, which builds and answers a number CPython
          never wrote.
        * the SSE2 operation is what ROUNDS.  A double's bit pattern is not a
          fixed-point number: `0.1 + 0.2` is not `0.3`'s pattern, and only the
          unit's rounding produces the one CPython prints.
        * the `MOVQ` back to RAX is this backend's contract — an expression
          leaves its value in RAX — so without it every caller downstream reads
          whatever word the last integer operation left there.

        No truncation follows, and that is the difference from the integer ALU's
        tail: a `double` has no declared narrower width to be cut to.
        """
        self._emit_float_operands(l, r)
        self._emit_float_op_on_xmm(op)

    def _emit_float_op_on_xmm(self, op: str) -> None:
        """The FP operation of `op` on XMM0 and XMM1, leaving the result in RAX.

        The shared tail of `_emit_float_binary` and the augmented subscript
        store: the caller has put the left operand in XMM0 and the right in
        XMM1, and R11 holds the right operand's bits, which is what the
        divide-by-zero guard tests. One place for the operator's meaning
        (`FLOAT_BINARY_MNEMONICS`) and its guard on both forms.
        """
        emit = {
            "addsd": encode_addsd_xmm, "subsd": encode_subsd_xmm,
            "mulsd": encode_mulsd_xmm, "divsd": encode_divsd_xmm,
        }[M.FLOAT_BINARY_MNEMONICS[op][1]]
        if op == "/" and M.raise_float_divides_by_zero_is_an_exception():
            self._emit_float_divide_by_zero_guard()
        self.asm.emit(emit(0, 1))
        self.asm.emit(encode_movq_r64_xmm(Reg.RAX, 0))

    def _emit_float_divide_by_zero_guard(self) -> None:
        """Leave with status 1 when the DIVISOR in XMM1 is zero, around a DIVSD.

        The mirror of `formal/arm64_codegen.py`'s method of the same name, and
        `model.raise_float_divides_by_zero_is_an_exception` is what both ask so
        that the two architectures cannot come to disagree about whether the
        LANGUAGE raises here — IEEE-754 does not trap, so `DIVSD` by zero
        answers `+inf` and the program runs on past a line CPython refuses.
        Measured before the guard on both backends: `x = 1.0/0.0` printed `b`
        and exited 0 where CPython prints `a` and exits 1.

        **The test is on the BIT PATTERN, in the integer file, and it is arm64's
        `LSL #1` written as an `ADD r,r`.** A double is zero iff its pattern is
        `+0.0` (0) or `-0.0` (`1 << 63`), and `R11 + R11` is `2 * R11` modulo
        2^64, which is 0 for exactly those two patterns and non-zero for every
        other — including NaN, whose payload is non-zero, which is right:
        `1.0/nan` is `nan` in CPython and raises nothing.

        `_emit_float_operands` leaves the divisor's bits in R11 as well as in
        XMM1 (it copied them there before the pop overwrote RAX with the left
        operand), so the test costs one `ADD` and no second load. Testing in the
        integer file rather than with `UCOMISD` against a zeroed XMM register is
        the same reason arm64 tests in the integer file: `UCOMISD` sets PF on an
        unordered compare, so an `EQ` branch on it needs the model to reason
        about the NaN case, whereas a `TEST`+`JZ` is the shape the integer
        divide-by-zero guard already emits.

        Not `_record_cond_branch`: neither the integer guard nor this one has an
        AST condition behind it, and recording it would claim a source-level
        `if` the program never wrote."""
        self._if_counter += 1
        cid = self._if_counter
        div0_label = f"{self.func_name}_fdv{cid}_z"
        ok_label = f"{self.func_name}_fdv{cid}_ok"
        self.asm.emit(encode_add_r64_r64(Reg.R11, Reg.R11))
        self._emit_jcc_bool(Reg.R11, COND_E, div0_label)
        self._emit_jmp(ok_label)
        self.asm.label(div0_label)
        # The C library's `exit(1)`, which is the shape every other failing
        # check on this backend uses (`_emit_call_exit`), so "the program
        # stopped here" has one shape and its output is flushed.
        self._say(LW.DIVISION)
        self._emit_call_exit(1)
        self.asm.label(ok_label)

    def _emit_float_operands(self, l, r) -> None:
        """Two doubles into XMM0 (left) and XMM1 (right), both surviving a call.

        The same separation the integer compare does — push, evaluate the right
        operand, move it out of the way, pop — and for the same reason: an
        expression leaves its value in RAX and evaluating the right operand can
        be a call that clobbers every caller-saved register, RAX included.

        XMM0/XMM1 are caller-saved on SysV, so this window is as short as the
        operation itself; between statements a double lives in a general
        register like any other word, which is why nothing about this backend's
        frame layout, spill code or register allocator changes.

        ONE of the two words is not always a double: `float_comparison` answers
        "is this pair a double comparison" for a MIXED one too (`2.0 == 2`),
        and an integer's word is a VALUE that `CVTSI2SD` must convert, where a
        double's word is a bit pattern that `MOVQ` moves.  Moving an integer's
        word compares its bits against a double — `2.0 == 2` was FALSE on both
        backends — and `model.float_comparison_promotes` is the one reader of
        which side is which.
        """
        self._emit_expr(l)
        self._push_slot(Reg.RAX)
        self._emit_expr(r)
        # R11 keeps the RIGHT operand's raw word, which is the bit pattern the
        # divide-by-zero guard tests as an integer (`_emit_float_op_on_xmm`);
        # XMM1 gets the CONVERTED value and stays filled across the pop, since
        # a stack pop into RAX does not touch the XMM file.
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._to_xmm_double(1, r)
        self._pop_slot(Reg.RAX)
        self._to_xmm_double(0, l)

    def _to_xmm_double(self, xmm: int, operand) -> None:
        """XMM`xmm` = `operand`, whose word is in RAX, as a double.

        A double's word is its bit pattern and MOVES; an integer's word is a
        value and is CONVERTED.  Which one this is comes from the operand's
        kind, through the same reader the compare itself uses — an integer is
        `CVTSI2SD`, and anything else keeps the bit-pattern move.
        """
        if M.float_comparison_promotes(self._expr_str_kind(operand)):
            self.asm.emit(encode_cvtsi2sd_xmm_r64(xmm, Reg.RAX))
        else:
            self.asm.emit(encode_movq_xmm_rm64(xmm, Reg.RAX))

    def _emit_float_cmp_or_none(self, e: F.BinaryOp, op: str) -> bool:
        """`e` as a floating comparison, or False to leave it to the integer path.

        The narrow question "are these two operands doubles" is asked here and
        nowhere else, so the comparison has exactly one entry point: this
        backend has no separate branch-on-flags path (an `if` condition is
        materialised as a 0/1 word and tested afterwards), so the value path
        IS every path and a second one could only be a second answer.
        """
        if M.float_comparison(op, self._expr_str_kind(e.left),
                              self._expr_str_kind(e.right)) is None:
            return False
        self._emit_float_cmp(op, e.left, e.right)
        return True

    def _emit_float_binary_or_refuse(self, e: F.BinaryOp, op: str) -> bool:
        """`e` as a floating operation, or refuse it; False when it is not one.

        Returns False ONLY when neither operand is a double, which is the
        ordinary answer for every program without a `double` in it and the reason
        the integer path below is untouched.  Every other shape — a mixed pair,
        `//`/`%`/`**` on two doubles, a bitwise operator on a double — is a
        REFUSAL rather than a fall-through, and the reason is that the integer
        lowering of each of those is reachable and wrong: truncating `7.0 // 2`
        to `3` and adding two bit patterns both build, run, and answer a number
        CPython never wrote.
        """
        left_kind = self._expr_str_kind(e.left)
        right_kind = self._expr_str_kind(e.right)
        refusal = M.float_binary_refusal(op, left_kind, right_kind,
                                         M.spelled(e), left=e.left,
                                         right=e.right)
        if refusal is not None:
            raise CodegenError(refusal)
        if not (op in M.FLOAT_BINARY_MNEMONICS
                and left_kind == M.FLOAT_KIND
                and right_kind == M.FLOAT_KIND):
            return False
        self._emit_float_binary(op, e.left, e.right)
        return True

    def _emit_float_cmp(self, op: str, l, r) -> None:
        """`l <op> r` on two doubles as a 0/1 in RAX, CPython's NaN rules.

        The compare is `UCOMISD` and the answer is built from the flags, but the
        two equalities need TWO SETcc each and the two orderings need the
        operands swapped:

        * `==` is `ZF=1 and PF=0` — `sete` and `setnp` and one byte-wise `AND`,
          because a NaN sets ZF as well as PF.  Without the `setnp` half,
          `x == x` would be TRUE for a NaN, which is the single most famous
          fact about IEEE comparisons and is what CPython reports.
        * `!=` is the same conjunction under `OR`: `setne` gives "not equal
          ORDERED" and `setp` adds the unordered case back, so a NaN is unequal
          to everything.
        * `<` and `<=` come off the SWAPPED compare with `seta`/`setae`
          (`CF=0`), which an unordered compare sets — so both are FALSE for a
          NaN, which is CPython's rule and the opposite of `setb`/`setbe`.

        `formal/model.py::float_comparison` decides which reading each operator
        means and in which order the operands are read; this is only how this
        architecture spells a reading.  The whole point of that split is that
        arm64's `FCMP` needs a different condition set for the same six
        operators and the two must not be allowed to disagree about a NaN.
        """
        first_is_left, reading = M.float_comparison(
            op, self._expr_str_kind(l), self._expr_str_kind(r))
        first, second = (l, r) if first_is_left else (r, l)
        mnem, reversed_reading = X86_FLOAT_READINGS[reading]
        # WHICH operand goes in the compare's first slot, and it is not a detail
        # of the encoding.  `UCOMISD dst, src` computes the flags for `dst ? src`
        # and `seta`/`setae` read that as `dst > src`, so for the two orderings
        # the operand the READING is about has to be the compare's SECOND one:
        # `a < b` loads b into XMM0 and a into XMM1, which makes `seta` answer
        # `b > a`.  For the two equalities the order does not matter at all, and
        # the same `first, second` order is kept so that one call site decides it
        # rather than two.
        dst_operand, src_operand = ((second, first) if reversed_reading
                                    else (first, second))
        self._emit_float_operands(dst_operand, src_operand)
        self.asm.emit(encode_ucomisd_xmm(0, 1))
        self.asm.emit(_SETCC[mnem](Reg.RAX))
        if reading in (M.FLOAT_EQ, M.FLOAT_NE):
            # `==` is `ZF=1 and PF=0`: `SETE` alone calls a NaN equal to
            # everything, because an unordered compare SETS ZF.  `!=` is the
            # complement and is written the same shape from the other end —
            # `SETNE` ("not equal ORDERED") OR `SETP` ("unordered") — so the two
            # cannot disagree about a NaN: the `setp` half is what makes
            # `x != x` true for one.
            #
            # **The parity bit is POLARITY-OPPOSITE between the two, and that is
            # the whole subtlety.**  `setnp` is "ordered" and pairs with `setne`
            # under AND; `setp` is "unordered" and pairs with `setne` under OR.
            # Writing `setne` AND `setnp` instead — which is the tempting
            # symmetric mistake — is a comparison that is FALSE for every NaN on
            # both operands, and it builds, and every ordinary value still
            # answers right.  Measured here: `inf - inf != inf - inf` printed 0
            # where CPython prints 1.
            if reading == M.FLOAT_EQ:
                self.asm.emit(encode_setnp(Reg.RCX))
                self.asm.emit(encode_and_r8_r8(Reg.RAX, Reg.RCX))
            else:
                self.asm.emit(encode_setp(Reg.RCX))
                self.asm.emit(encode_or_r8_r8(Reg.RAX, Reg.RCX))
        self.asm.emit(encode_movzx_r64_r8(Reg.RAX, Reg.RAX))

    def _emit_float_to_int_range_trap(self) -> None:
        """Trap if the double in XMM0 does not fit in an `Int64` after truncation.

        The run-time twin of the build's `float_to_int_refusal`, and the
        instruction-level twin of arm64's `_emit_float_to_int_range_trap`: the
        same two constants (`model.FLOAT_TO_INT_HI` / `FLOAT_TO_INT_LO`), the
        same inequality, and the same status as the integer overflow trap, so
        a reader who has seen an overflow stop does not learn a second way a
        program with no answer leaves. The caller has already moved the word
        into XMM0 (the CVTTSD2SI that follows does the same thing), so the
        tests compare against the constants in XMM1; R11 carries each
        constant's bits there. Nothing is preserved: no call happens in the
        sequence, and the only live value at this point in the type-constructor
        path is the double being converted.

        **Both tests read `jae` (CF=0) in a form an UNORDERED compare cannot
        set.** UCOMISD leaves a NaN at `CF=ZF=PF=1`, and `jae` is taken only
        on CF=0, so a NaN falls through to CVTTSD2SI and gets the saturation
        `model.float_int_conversion_note` records rather than a trap — the one
        input CPython raises ValueError for and the range test cannot take. The upper test is the straight `x >= 2^63` CPython's
        OverflowError is: `UCOMISD x, HI ; JAE`. The lower test — `x <= LO`,
        LO being `-2^63 - 2048`, the largest double whose truncation does not
        fit below the range — is written with the operand order reversed,
        `UCOMISD LO, x ; JAE`, which reads `LO >= x`; the forward spelling has
        no NaN-safe flag form, because `x < LO` and the unordered case both
        leave CF=1.
        """
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        trap = f"{fn}_dovf{sid}_t"
        ok = f"{fn}_dovf{sid}_k"
        self._emit_mov_imm(Reg.R11, M.float_literal_bits(M.FLOAT_TO_INT_HI))
        self.asm.emit(encode_movq_xmm_rm64(1, Reg.R11))
        self.asm.emit(encode_ucomisd_xmm(0, 1))
        self._record_cond_branch()
        self._emit_jcc(COND_AE, trap)
        self._emit_mov_imm(Reg.R11, M.float_literal_bits(M.FLOAT_TO_INT_LO))
        self.asm.emit(encode_movq_xmm_rm64(1, Reg.R11))
        self.asm.emit(encode_ucomisd_xmm(1, 0))
        self._record_cond_branch()
        self._emit_jcc(COND_AE, trap)
        # In range: skip the block — without it an in-range value falls into
        # the trap, which is how the first measurement of the arm64 twin
        # answered `OverflowError` for 3.9.
        self._emit_jmp(ok)
        self.asm.label(trap)
        self._emit_stop_diagnostic(M.float_to_int_trap_message())
        self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
        self.asm.label(ok)

    def _emit_cmp(self, l, r, unsigned_mnem: str, signed_mnem: str) -> None:
        """l <op> r as 0/1 in RAX, at the signedness of the operands' type."""
        self._emit_expr(l)
        self._push_slot(Reg.RAX)
        self._emit_expr(r)
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._pop_slot(Reg.RAX)
        self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
        mnem = (signed_mnem if cmp_signed(
            common_type(self._ttype(l), self._ttype(r))) else unsigned_mnem)
        self._emit_setcc_bool(Reg.RAX, mnem)

    def _emit_compare_chain(self, e: F.CompareChain) -> None:
        """`a < b < c` — every operand evaluated once, the links ANDed.

        All operands are evaluated and pushed BEFORE any link is compared: an
        operand appears in two links (as one link's right side and the next
        one's left), and re-evaluating it would run its side effects twice.
        With them all on the stack, each link is two loads, a CMP and a SETcc,
        and the running AND lives in R10 (not a local home, and nothing
        clobbers it — no call happens in this loop)."""
        operands = e.operands
        links = M.compare_chain_links(e, self._expr_str_kind)
        if links is not None:
            self._emit_expr(links)
            return
        ops = e.ops
        if len(operands) != len(ops) + 1:
            raise CodegenError("malformed compare chain")
        for operand in operands:
            self._emit_expr(operand)
            self._push_slot(Reg.RAX)
        n = len(operands)
        # The accumulator starts at 1 — the identity of the AND below — and NOT
        # at the first operand's value, which is what this used to do
        # (`mov R10, [RSP + _SLOT*(n-1)]`, a copy of the operand rather than a
        # constant). The consequence is a chain whose answer is
        # `operands[0] & link0 & link1 & …`, so every chain whose FIRST operand
        # is even answers 0 and every chain whose first operand is odd answers
        # the truth. Measured on this backend with `n = -20, m = 5, w = 243`:
        # `print(1 if n <= m <= w else 0)` printed 0, `print(1 if m <= w <= w
        # else 0)` printed 1, and arm64 printed 1 for both — a silent
        # miscompile, not a refusal, and one that a test with an all-positive
        # first operand passes (the corpus is mostly odd small integers).
        # Found by `tools/formal_fuzz.py`'s CPython-vs-image differential,
        # which named it: the first program it generated whose first operand
        # was even. Pinned by `chain_first_operand_bits` in
        # `test_formal_x86_64_parity.py`.
        #
        # Operand i was pushed i-th, so it sits one _SLOT above RSP per operand
        # pushed after it — which is what the loop below reads, and all it
        # reads: nothing here may consult a slot for any other reason.
        self._emit_mov_imm(Reg.R10, 1)
        for i, op in enumerate(ops):
            if op not in _CMP_CONDS:
                raise CodegenError(
                    f"unsupported compare-chain operator {op!r} on the "
                    f"formal x86-64 path")
            # The CHAIN is a separate emitter that never went through
            # `_emit_binop` — the `s += t` lesson again, one loop over.  Each
            # link compares the same two adjacent operands a plain comparison
            # would, so each link asks the same frame-ordering question.
            self._refuse_frame_order_operand(op, operands[i])
            self._refuse_frame_order_operand(op, operands[i + 1])
            # …and the `.conversion`-against-`None` one, for the same
            # reason: this chain never reaches `_emit_binop`, so a link
            # like `conv == "None"` decided here would answer from the
            # text while the plain comparison refuses.
            self._refuse_template_conversion_none_compare(
                op, operands[i], operands[i + 1])
            unsigned, signed = _CMP_CONDS[op]
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP,
                                              _SLOT * (n - 1 - i)))
            self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP,
                                              _SLOT * (n - 2 - i)))
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
            mnem = (signed if cmp_signed(common_type(
                self._ttype(operands[i]), self._ttype(operands[i + 1])))
                else unsigned)
            self._emit_setcc_bool(Reg.RAX, mnem)
            self.asm.emit(encode_and_r64_r64(Reg.R10, Reg.RAX))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R10))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, _SLOT * n))


    def _emit_and_or(self, left, right, is_or: bool) -> None:
        """Python short-circuit `and`/`or` as a value in RAX.

        `or`: evaluate left; if nonzero keep it, else evaluate right.
        `and`: evaluate left; if zero keep it, else evaluate right."""
        self._if_counter += 1
        aid = self._if_counter
        fn = self.func_name
        end_label = f"{fn}_ao{aid}_end"
        skip_label = f"{fn}_ao{aid}_skip"
        if not self._is_its_own_truthiness(left):
            self._emit_deciding_operand(left, is_or, end_label)
            self._emit_expr(right)
            self.asm.label(end_label)
            return
        self._emit_truthy_word(left)
        self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
        self._record_cond_branch()
        # or: nonzero → done (skip right); and: zero → done.
        self._emit_jcc(COND_NE if is_or else COND_E, skip_label)
        self._emit_expr(right)
        self._emit_jmp(end_label)
        self.asm.label(skip_label)
        self.asm.label(end_label)

    def _emit_div_mod(self, e: F.BinaryOp, op: str) -> None:
        """`/` `//` `%`.

        IDIV/DIV are the one-operand forms: RDX:RAX divided by the operand,
        quotient in RAX and remainder in RDX. RDX is therefore not available
        as general scratch for the right operand, and the left one has to
        reach RAX before the divide. Division by zero is a hardware fault, so
        it is turned into exit(1) — the same signal the arm64 backend uses
        for its own divide-by-zero path.

        `model.division_overflow_refusal` is asked before anything is emitted
        and it is asked HERE, at the top, because on THIS backend the failing
        case is not a wrong number but a CRASH: `INT64_MIN // -1` raises `#DE`
        and the image dies on SIGFPE (measured, exit -8, while arm64 answered
        the dividend — one source, two architectures, one wrong number and one
        signal). The decision and the message are `model.py`'s so the two
        backends cannot word it differently.

        `/` TRUNCATES toward zero here, which is Mojo's `Int / Int`; a Python
        unit's `/` was rewritten by `formal/true_division.py`.  `//` and `%` on a
        SIGNED operand apply the FLOOR correction (`_emit_floor_correction`)
        after the divide, because `IDIV` truncates and the language's `//`
        floors and `%` takes the sign of the divisor. Which of the three that
        is, is `model.division_floors` — the same decision arm64 asks, so the
        two machines cannot answer one dividing program from two notions of
        Python's integer division."""
        result_t = common_type(self._ttype(e.left),
                               self._ttype(e.right))
        signed = cmp_signed(result_t)
        folded_left = M.fold_literal_expr(e.left)
        folded_right = M.fold_literal_expr(e.right)
        reason = M.division_overflow_refusal(
            folded_left, folded_right,
            op if op != "/" else "//", [e.left, e.right])
        if reason:
            raise CodegenError(reason)
        # The divide-by-zero test, when it is emitted at all. A nonzero LITERAL
        # divisor cannot be zero, so the test is dead code and so is the exit
        # that follows it — which on this backend is an extern `exit` call, the
        # same unfollowable-call shape arm64's `bl fflush` is.
        # `model.division_needs_zero_guard` is the shared decision.
        needs_guard = M.division_needs_zero_guard(folded_right)
        # `model.int_overflow_traps`'s run-time half for `//`, the shape the
        # `+`/`-`/`*` ALU arm landed for (2026-11-02): the build-time half is
        # `division_overflow_refusal` above, and when THAT has just decided the
        # pair the plain `IDIV` below stays the byte-identical emission — a
        # folded case never carries the check. The run-time half fires when the
        # build cannot decide, and on THIS machine it is a PRE-check rather
        # than the `JO` the ALU arm reads, for the reason the ALU arm's own
        # refusal comment gives: `IDIV` of `INT64_MIN, -1` raises `#DE` and
        # the image dies on SIGFPE (measured) before any flag exists to read,
        # and arm64's `SDIV` leaves no flag that names the case either, so the
        # one check BOTH backends emit is the sentinel over the two operands,
        # in the trap rather than in a wider word. `model.
        # division_needs_overflow_precheck` adds the sentinel's deadness — the
        # taken arm is the trap's own exit, the same cost the zero guard above
        # refuses to pay for a divisor that cannot be zero, and a `// 4` image
        # carrying a dead sentinel re-puts the universal theorem behind the
        # two-calls rule.
        checked = (M.int_overflow_traps(op, result_t)
                   and M.division_needs_overflow_precheck(
                       folded_left, folded_right))
        self._if_counter += 1
        cid = self._if_counter
        fn = self.func_name
        div0_label = f"{fn}_dv{cid}_z"
        ok_label = f"{fn}_dv{cid}_ok"
        self._emit_expr(e.left)
        self._push_slot(Reg.RAX)
        self._emit_expr(e.right)
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        self._pop_slot(Reg.RAX)
        if needs_guard:
            self.asm.emit(encode_test_r64_r64(Reg.R11, Reg.R11))
            self._record_cond_branch()
            self._emit_jcc(COND_E, div0_label)
        if checked:
            # `checked` implies `signed` (the predicate asks the RESULT type),
            # so the divide below is the `IDIV` the pre-check protects.
            self._emit_int_overflow_precheck(op)
        if signed:
            if (op != "%" and not checked
                    and M.division_needs_overflow_precheck(
                        folded_left, folded_right)):
                # Check for INT64_MIN / -1 overflow (only for division).
                # When `checked` is true the unified pre-check above already
                # guards the pair; when the divisor cannot be -1 the hardware
                # `#DE` is impossible and no sentinel is needed.
                self.asm.emit(encode_cmp_r64_imm32(Reg.R11, -1))
                self._record_cond_branch()
                self._if_counter += 1
                divok1 = f"{fn}_dovkok{self._if_counter}"
                self._emit_jcc(COND_NE, divok1)
                # divisor is -1, check if dividend (in RAX) is INT64_MIN
                self.asm.emit(encode_mov_r64_imm64(Reg.RDX, 0x8000000000000000))
                self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.RDX))
                self._record_cond_branch()
                self._if_counter += 1
                divok1b = f"{fn}_dovkok{self._if_counter}"
                self._emit_jcc(COND_NE, divok1b)
                # overflow - trap
                self._emit_overflow_diagnostic_call(M.int_overflow_trap_message("//"))
                self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
                self.asm.label(divok1b)
                self.asm.label(divok1)
            self.asm.emit(encode_cqo())
            self.asm.emit(encode_idiv_r64(Reg.R11))
        else:
            self.asm.emit(encode_xor_edx_edx())
            self.asm.emit(encode_div_r64(Reg.R11))
        if op == "%":
            if M.division_floors(op, signed):
                self._emit_floor_remainder()
            else:
                self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDX))
        else:
            if M.division_floors(op, signed):
                self._emit_floor_quotient()
        self._emit_trunc(common_type(self._ttype(e.left),
                                     self._ttype(e.right)))
        if needs_guard:
            self._emit_jmp(ok_label)
            self.asm.label(div0_label)
            self._say(LW.DIVISION)
            self._emit_call_exit(1)
            self.asm.label(ok_label)

    def _emit_floor_correction(self) -> None:
        """`R8 = fdiv_correction(r, d)`, the 0-or-1 word `//` and `%` differ by.

        Called with the truncating remainder in RDX and the divisor in R11 —
        what `CQO`/`IDIV` has just produced — and it leaves RDX (`r`), R9 (`c2`)
        and R8 (`c`) written, with RAX (the quotient) and R11 (`d`) untouched.
        Both callers need all three, which is why this is one function and not
        two copies of half the sequence.

        THE SEQUENCE, and why it is the SAME shape arm64 emits
        (`arm64_codegen._emit_floor_correction`):

            MOV  R9, RDX      ; r
            XOR  R9, R11      ; t = r XOR d   — sign(r) XOR sign(d), as a bit
            TEST RDX, RDX ; SETNE R8D        ; c1 = r != 0
            TEST R9, R9   ; SETL  R9D        ; c2 = t reads negative
            AND  R8, R9                        ; c = c1 AND c2

        **`IDIV` leaves the dividend nowhere, and that is why the correction is
        decided from `r` and `d` alone.**  `MSUB` on arm64 has the dividend in a
        register and could recompute `r = n - q*d` for free; here RDX already
        HOLDS `r`, so nothing has to be recomputed at all and the correction is
        six instructions on both machines.

        R8/R9 rather than the two declared scratch registers (`x86_64.SCRATCH_REGS`
        is R10/R11): R11 is the divisor and R10 is this backend's other scratch,
        and the argument registers are dead after the prologue ("then move each
        incoming argument home") — which is the same reason the string-method
        helpers already use RDI/RSI/RCX as temporaries."""
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RDX))
        self.asm.emit(encode_xor_r64_r64(Reg.R9, Reg.R11))
        self.asm.emit(encode_test_r64_r64(Reg.RDX, Reg.RDX))
        self._emit_setcc_bool(Reg.R8, "setne")
        self.asm.emit(encode_test_r64_r64(Reg.R9, Reg.R9))
        self._emit_setcc_bool(Reg.R9, "setl")
        self.asm.emit(encode_and_r64_r64(Reg.R8, Reg.R9))

    def _emit_floor_quotient(self) -> None:
        """`//` on a SIGNED operand: `RAX = q - c`, from `_emit_floor_correction`'s
        `c` in R8 and the truncating quotient still in RAX.

        One `SUB`, and the model's `fdiv64` is `sdiv64 a b - fdiv_correction a b`
        in the same order, so the residual goal needs no associativity lemma."""
        self._emit_floor_correction()
        self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.R8))

    def _emit_floor_remainder(self) -> None:
        """`%` on a SIGNED operand: `RAX = r + d*c`, from `_emit_floor_correction`'s
        `c` in R8, `r` in RDX and `d` in R11.

        `ADD` with the product masked, because x86-64 HAS a two-operand add where
        arm64 does not — but the product is `d*c` and x86-64 has no cheap way to
        multiply a 0/1 by a word without a general `IMUL`, so it is
        `MOV`/`NEG`/`AND`: `-c` is all ones when `c = 1` and zero when `c = 0`,
        so `(-c) AND d` IS `d*c`. arm64 spells the same four words with a mask
        built out of `SUB`/`MVN` (`~(c-1)`), which is the same value by a
        different route.

        **Why this backend masks where arm64 multiplies the corrected quotient.** arm64's
`%` is `n - d*(q - c)` — two instructions, `SUB` and `MSUB` — which is
`a - b * fdiv64 a b` and therefore the same expression
`lib/ProofLib.lean`'s `frem64` is written as, so the terminal value flow closes
on `rfl`. **This backend cannot spell that**: `IDIV` consumes the dividend
(`CQO` sign-extends RAX into RDX and the divide overwrites RAX), so `a` is gone
by the time the product is available and there is nothing left to subtract it
from. `RDX` still holds `r`, which is why the mask of the DIVISOR is the route
here — and the cost is one bit-vector identity in the proof that the arm64 shape
does not need. That asymmetry is a fact about the two divide instructions, not a
preference.

**The `MOV` is load-bearing and was the bug this row found.** Negating
        R9 in place negates `c2`, the second `SETcc`, and `c = c1 AND c2` is
        zero whenever EITHER factor is — so negating `c2` computes `-c2` where
        the answer needs `-c`. The two agree on every row that is not
        `a % d == 0` with `d < 0` (there `c1 = 0`, `c2 = 1`), which is why the
        hand-written floor table passed and a 100-program `--mix signed` sweep
        did not: `0 % -7` answered `-7`, because `r = 0`, `c = 0` and the
        correction added `d` anyway. arm64's `_emit_floor_remainder` masks from
        the `AND`'s own destination, which is `c` itself, and does not have this
        shape to get wrong.

        The model's `frem64` is `a - sdiv64 a b * b + b * c` either way, so the
        residual goal is one proposition over bit-vectors."""
        self._emit_floor_correction()
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.R8))
        self.asm.emit(encode_neg_r64(Reg.R9))
        self.asm.emit(encode_and_r64_r64(Reg.R9, Reg.R11))
        self.asm.emit(encode_add_r64_r64(Reg.RDX, Reg.R9))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDX))

    def _emit_shift(self, e: F.BinaryOp, op: str) -> None:
        """`<<` `>>`. A literal count in 0..63 uses the immediate form;
        anything else moves the count into CL (the only register form)."""
        result_t = common_type(self._ttype(e.left), self._ttype(e.right))
        # `model.shift_overflow_refusal` is asked FIRST, before the immediate
        # form's range test and before the saturation arm, for the same reason
        # arm64 asks it in the same place with the same shared decision: the
        # saturation rule is CPython's for `>>` and a FABRICATION for `<<`
        # (`8 >> 64` is 0; `1 << 64` is 18446744073709551616 and the saturating
        # arm answered 0), and an amount in range can still overflow the RESULT
        # (`1 << 63`), so the `0..63` test is not a safety test. The variable
        # base is now trapped at runtime for overflow cases.
        reason = M.shift_overflow_refusal(
            op, M.fold_literal_expr(e.right), M.fold_literal_expr(e.left),
            [e.left, e.right])
        if reason:
            raise CodegenError(reason)
        # The signedness that picks `sar` over `shr` is the LEFT operand's own,
        # not the promotion's — a shift's right operand is a COUNT, and how
        # far to move says nothing about what to move in. `result_t` is still
        # the answer to "what width is the result", which does involve both
        # operands. See `model.shift_signedness`; the arm64 emitter asks the
        # same question the same way.
        signed = cmp_signed(M.shift_signedness(self._ttype(e.left)))
        lit = self._static_int(e.right)
        if lit is not None and 0 <= lit <= 63:
            self._emit_expr(e.left)
            if op == "<<":
                shamt = lit
                self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
                self.asm.emit(encode_shift_r64_imm8(
                    _SHIFT_IMM[op], Reg.RAX, shamt))
                if shamt != 0:
                    self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RAX))
                    self.asm.emit(encode_shift_r64_imm8(">>signed", Reg.RAX, shamt))
                    self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))
                    self._if_counter += 1
                    ovf = f"{self.func_name}_shovf{self._if_counter}"
                    ok = f"{self.func_name}_shok{self._if_counter}"
                    self._emit_jcc(COND_NE, ovf)
                    self._emit_jmp(ok)
                    self.asm.label(ovf)
                    self._emit_overflow_diagnostic_call(M.int_overflow_trap_message("<<"))
                    self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
                    self.asm.label(ok)
                    self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R10))
                else:
                    pass
            else:
                self.asm.emit(encode_shift_r64_imm8(
                    _SHIFT_CL[op] if signed else _SHIFT_IMM[op], Reg.RAX, lit))
            self._emit_trunc(result_t)
            return
        # A literal amount at or past the word's width, decided HERE with no
        # branch. The immediate form's range check above is what routes it
        # here, and the hardware would mask it back to a shift by zero —
        # `3 >> 64` was `3` on this backend exactly as on arm64, because both
        # were written to the same wrong rule (the rule itself is
        # `model.shift_saturated_is_zero`; the arithmetic `>>` case is not 0,
        # which is why only the SIGN is left to a run-time fact).
        #
        # …and a literal NEGATIVE amount is refused, which is the build-time
        # half of the same rule: the amount is decidable here, and a refusal
        # names the line where the run-time trap in `_emit_shift_reg` can only
        # leave a status behind. It has to come BEFORE the saturation test,
        # because a negative amount is below 64 and would otherwise fall
        # through to the register form and be masked. `model`'s
        # `shift_amount_is_trap` is the decision, so arm64 asks the same
        # question and words it identically.
        #
        # `fold_literal_expr` rather than this backend's `_static_int`: both
        # read a literal, but the shared folder is the one that also answers
        # `0 - 1` and `1 * -1`, and `0 - 1` is the spelling the reproducer in
        # the bug doc used.
        known = M.fold_literal_expr(e.right)
        if M.shift_amount_is_trap(known):
            raise CodegenError(M.negative_shift_refusal(op, known))
        if lit is not None and M.shift_saturates(lit):
            self._emit_expr(e.left)
            self._emit_saturated(op, signed)
            self._emit_trunc(result_t)
            return
        # The register form: put the value in RAX and the amount in RCX, which
        # is what `_emit_shift_reg` takes, and let it carry the saturation
        # rule. The binary form and the `<<=`/`>>=` form both come through
        # here, because they are one operator and a second copy of the rule
        # is how `y <<= 64` kept the hardware's masking while `y = y << 64`
        # did not.
        self._emit_expr(e.left)
        self._push_slot(Reg.RAX)
        self._emit_expr(e.right)
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
        self._pop_slot(Reg.RAX)
        self._emit_shift_reg(op, signed)
        self._emit_trunc(result_t)

    def _emit_shift_reg(self, op: str, signed: bool) -> None:
        """Variable shift RAX = RAX <op> RCX, SATURATING.

        THE ONE register-form shift emitter on this backend; RAX holds the
        value and RCX the amount on entry, and RAX is the result on exit.

        THREE answers for the amount, in this order, and the order is the whole
        content of this function:

        1. **Negative** → `exit(SHIFT_TRAP_STATUS)`. A negative amount is not a
           shift distance, so there is no value to compute; the hardware masks
           `SHL`'s count to 6 bits, so `x << -1` was `x << 63`. Both
           compares are SIGNED, and the negative one runs FIRST for exactly
           the reason `model.shift_amount_is_trap` is a separate rule from
           `shift_saturates`: a negative amount is below 64, so unsigned it
           would take the saturating branch and answer 0 — a third wrong
           answer rather than the one that was there.
        2. **At or past the width** → the saturated value. One comparison
           covers all three x86 shift forms, which do not agree about an
           out-of-range count: `SHR`/`SAR` saturate at 63 (so `x >> 64` would
           be `x >> 63`, which is 1 for a negative operand where Python says
           0), while `SHL` masks the count to 6 bits (so `x << 64` is `x`).
           The saturated value is the same one arm64 computes —
           `model.shift_saturated_is_zero` is the rule and this is only its
           instruction selection.
        3. **In range** → the shift instruction.

        The trap is the same `exit` the divide-by-zero arm of `_emit_div_mod`
        emits, and the same status (`model.SHIFT_TRAP_STATUS`), so "this
        program has no answer" is one answer on this path. A statically
        negative amount never reaches here — `_emit_shift` refuses it at build
        time, which is the half that can name the line.
        """
        self._if_counter += 1
        sid = self._if_counter
        fn = self.func_name
        neg_label = f"{fn}_sh{sid}_neg"
        sat_label = f"{fn}_sh{sid}_sat"
        end_label = f"{fn}_sh{sid}_end"
        self.asm.emit(encode_cmp_r64_imm32(Reg.RCX, 0))
        self._record_cond_branch()
        self._emit_jcc(COND_L, neg_label)
        self.asm.emit(encode_cmp_r64_imm32(Reg.RCX, M.SHIFT_WIDTH))
        self._record_cond_branch()
        self._emit_jcc(COND_GE, sat_label)
        if op == "<<":
            self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))  # orig
            # R9, NOT R12: R12 is a register-allocated LOCAL on this backend, and
            # saving the amount in it overwrote a live variable (in `le64`'s
            # `1 << (8 * k)` loop it corrupted the loop state, so every `stat`
            # field read came back wrong on x86-64). R9 is a caller-saved temp.
            self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RCX))  # amount
            self.asm.emit(encode_shift_r64_cl(_SHIFT_IMM[op], Reg.RAX))  # RAX = orig << amt
            self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RAX))  # save result
            # Undo the shift with an ARITHMETIC right shift, always. (This line
            # used `_SHIFT_CL[op] if signed else ">>signed"`; `_SHIFT_CL["<<"]`
            # is `"<<"`, so for a signed operand the "undo" was a second LEFT
            # shift, `(x << n) << n != x`, and every ordinary `x <<= n` /
            # `x << n` with a non-literal count trapped as an overflow.)
            self.asm.emit(encode_shift_r64_cl(">>signed", Reg.RAX))  # RAX = result >> amt
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R11))  # compare with orig
            self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.R9))
            ovf = f"{fn}_sh{sid}_ovf"
            ok = f"{fn}_sh{sid}_ok"
            self._emit_jcc(COND_NE, ovf)
            self._emit_jmp(ok)
            self.asm.label(ovf)
            self._emit_overflow_diagnostic_call(M.int_overflow_trap_message("<<"))
            self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
            self.asm.label(ok)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R10))
        else:
            self.asm.emit(encode_shift_r64_cl(
                _SHIFT_CL[op] if signed else _SHIFT_IMM[op], Reg.RAX))
        self._emit_jmp(end_label)
        self.asm.label(sat_label)
        self._emit_saturated(op, signed)
        self._emit_jmp(end_label)
        # The negative-amount trap, laid out after the saturating arm so both
        # arms are reached by one short forward branch and neither falls into
        # the other. The same `exit` (and the same status) the divide-by-zero
        # arm of `_emit_div_mod` emits.
        self.asm.label(neg_label)
        self._say(LW.NEGATIVE_SHIFT)
        self._emit_call_exit(M.SHIFT_TRAP_STATUS)
        self.asm.label(end_label)

    def _emit_saturated(self, op: str, signed: bool) -> None:
        """Materialise the answer a SATURATING shift gives, in RAX.

        The decision is `model.shift_saturated_is_zero` — shared with arm64,
        so the two architectures cannot answer it differently — and this is
        only its instruction selection. Two cases, and the second is the one
        a `return 0` saturation gets wrong: `sar rax, 63` is exactly "the
        sign-extended word", 0 for a non-negative operand and -1 for a
        negative one, which is what Python's arithmetic `>>` gives at any
        amount at or past 64. `RAX` holds the value on entry, so the sign is
        read from it rather than recomputed."""
        if M.shift_saturated_is_zero(op, signed):
            self._emit_mov_imm(Reg.RAX, 0)
        else:
            self.asm.emit(encode_shift_r64_imm8(">>signed", Reg.RAX, 63))

    def _emit_pow(self, e: F.BinaryOp) -> None:
        """`**`.

        A small literal exponent unrolls into that many multiplies (the common
        `x ** 2`); anything else is binary exponentiation over a loop, which
        needs scratch the register allocator does not hand out, so the base
        and the accumulator live on the stack for the duration."""
        result_t = common_type(self._ttype(e.left), self._ttype(e.right))
        # `model.power_overflow_refusal` is asked before anything is emitted and
        # it is the whole of the three defects `**` had here, in one place:
        # `2 ** 64` overflows the unroller (measured 0), `2 ** -1` is `0.5` in
        # CPython — a FLOAT, which this path has no division to compute — and
        # the negative arm answered a materialised `0`. The decision and the
        # message are `model.py`'s so the two backends cannot word it
        # differently; the variable base is the bug doc's subject.
        reason = M.power_overflow_refusal(
            M.fold_literal_expr(e.left), M.fold_literal_expr(e.right),
            [e.left, e.right])
        if reason:
            raise CodegenError(reason)
        lit = self._static_int(e.right)
        if lit is not None and 0 <= lit <= 8:
            if lit == 0:
                self._emit_mov_imm(Reg.RAX, 1)
                return
            self._emit_expr(e.left)
            if lit == 1:
                self._emit_trunc(result_t)
                return
            if lit == 2:
                self.asm.emit(encode_imul_r64_r64(Reg.RAX, Reg.RAX))
            else:
                # The BASE has to survive every step of the unroll and the
                # ACCUMULATOR has to change, and this had them as one word: the
                # loop copied the accumulator into R11 and popped the
                # accumulator straight back into RAX, so both registers held
                # the same value and each step computed `acc * acc`. The answer
                # was `base ** (2 ** (lit - 1))` — measured, `3 ** 3` answered
                # 81 where the source says 27, `3 ** 4` answered 3**8 and `3 **
                # 8` answered 3**128, all built and all ran, while arm64
                # answered 27, 81 and 6561 for the same three sources. It is
                # the one place in this backend where a wrong answer was
                # reachable from ordinary Python, and no case caught it because
                # every `**` case in the suite used exponent 2, the one value
                # the squaring happened to get right.
                #
                # R11 holds the base for the whole unroll. It is caller-saved
                # and nothing in the loop can clobber it (there is no call and
                # no `imul` destination is R11), so the stack round trip the old
                # shape needed is not needed at all.
                self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
                for _ in range(lit - 1):
                    self.asm.emit(encode_imul_r64_r64(Reg.RAX, Reg.R11))
            self._emit_trunc(result_t)
            return
        if lit is not None and lit < 0:
            # Integer ** negative → trap (no integer answer)
            self._emit_stop_diagnostic(M.int_overflow_trap_message("**"))
            self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
            return

        # Binary exponentiation. Stack layout: [rsp] is the accumulator,
        # [rsp+8] the base. The exponent stays in RAX for the whole loop — it
        # is the loop counter — so the body only touches RCX/R11.
        self._if_counter += 1
        pid = self._if_counter
        fn = self.func_name
        loop_label = f"{fn}_pow{pid}_l"
        body_label = f"{fn}_pow{pid}_b"
        done_label = f"{fn}_pow{pid}_d"
        neg_label = f"{fn}_pow{pid}_n"
        end_label = f"{fn}_pow{pid}_end"
        self._emit_expr(e.left)
        self._push_slot(Reg.RAX)                          # base
        self._emit_expr(e.right)                          # exponent -> RAX
        self._emit_mov_imm(Reg.R11, 1)
        self._push_slot(Reg.R11)                           # accumulator = 1
        # A negative exponent yields 0.
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._record_cond_branch()
        self._emit_jcc(COND_L, neg_label)

        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_imm8(Reg.RAX, 0))
        self._record_cond_branch()
        self._emit_jcc(COND_E, done_label)
        self.asm.label(body_label)
        # if exp & 1: acc *= base
        self._emit_mov_imm(Reg.R11, 1)
        self.asm.emit(encode_and_r64_r64(Reg.R11, Reg.RAX))
        skip_label = f"{fn}_pow{pid}_so"
        self._emit_jcc(COND_E, skip_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, 0))     # acc
        self.asm.emit(encode_mov_r64_rm64(Reg.R11, Reg.RSP, _SLOT))  # base
        self.asm.emit(encode_imul_r64_r64(Reg.RCX, Reg.R11))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, 0, Reg.RCX))
        self.asm.label(skip_label)
        # base *= base
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.RSP, _SLOT))
        self.asm.emit(encode_imul_r64_r64(Reg.RCX, Reg.RCX))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSP, _SLOT, Reg.RCX))
        # exp >>= 1
        self.asm.emit(encode_shift_r64_imm8(">>", Reg.RAX, 1))
        self._emit_jmp(loop_label)
        self.asm.label(done_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0))
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, 2 * _SLOT))  # drop both
        self._emit_trunc(result_t)
        self._emit_jmp(end_label)
        self.asm.label(neg_label)
        self.asm.emit(encode_add_r64_imm32(Reg.RSP, 2 * _SLOT))
        self._emit_stop_diagnostic(M.int_overflow_trap_message("**"))
        self._emit_call_exit(M.INT_OVERFLOW_TRAP_STATUS)
        self.asm.label(end_label)

    def _emit_subscript_store(self, target: F.SubscriptExpr, value) -> None:
        """`obj[index] = value` — the address is computed once, then stored.

        The index expression is evaluated exactly once (it can contain calls),
        and the value after it, so the two evaluate in source order.

        A STORE through a FLOAT pointee's element is answered only when the
        value's kind agrees with the pointee (`pointer_store_lowering`, the same
        check `p.value() = v` makes): arm64's `_emit_subscript_store` is the twin."""
        if M.subscript_float_element(self._cur_fn, target.obj, self._structs,
                                     self._functions):
            how, why = M.pointer_store_lowering(
                self._cur_fn, target, self._structs, self._functions,
                self._structs, value=value,
                class_of=self._printf_arg_conversion_class)
            if how is None:
                raise CodegenError(why)
            self._emit_expr(value)                 # RAX = value
            self._emit_subscript_store_reg(target, Reg.RAX,
                                           element_kind_ok=True)
            return
        self._emit_expr(value)                     # RAX = value
        self._emit_subscript_store_reg(target, Reg.RAX)

    def _emit_subscript_store_reg(self, target: F.SubscriptExpr,
                                  src: Reg, element_kind_ok: bool = False) -> None:
        """Store the value already in `src` into `target[index]`.

        Split out of `_emit_subscript_store` so a caller that already HAS the
        value in a register — the tuple unpack, which loads each element out of
        the RHS blob and stores it straight into its target — does not have to
        invent an AST node to carry it. It is arm64's `_emit_subscript_store_reg`
        and its `_store_tup_slot`'s `("sub", …)` arm under one name, because the
        two questions ("what is the address" and "which register holds the
        value") are the same on both machines and a second answer is a second
        thing to keep right.

        `src` is spilled across the address computation in a 16-byte slot rather
        than left in place, because `_emit_subscript_addr` builds its answer in
        RAX out of RAX, R10 and R11 — with `src == RAX`, which is the only value
        both callers pass, the value is destroyed before the store and the
        ADDRESS is what gets written. That failure is invisible in any program
        that does not read the element back.
        """
        # A STORE INTO A TUPLE is a TypeError in CPython and this gate is what
        # stops it being one here.  Asked FIRST, before the value is pushed and
        # before the address is computed, because the refusal costs nothing and
        # the push is not free.  The question is about the BASE, so it is asked
        # before the dict/sequence split rather than inside the sequence arm: a
        # dict store is correct and a dict is not a tuple.
        self._refuse_tuple_store(target)
        self._push_slot(src)                       # value
        if self._is_dict_subscript(target.obj):
            # The one subscript whose store is not "compute an address and
            # store through it": `d[k] = v` INSERTS on a miss, so there is no
            # address to return and the value is written inside the lookup's own
            # arms (`_emit_dict_lookup_addr`). The refusals still run, because it
            # goes through `_emit_subscript_addr` like every other subscript.
            self._emit_subscript_addr(target, for_store=True)
            self._pop_slot(Reg.R11)                # the value, discarded
            self._emit_mov_imm(src, 0)            # the assignment's None
            return
        self._emit_subscript_addr(target, for_store=True,
                                  element_kind_ok=element_kind_ok)  # RAX = address
        self._pop_slot(Reg.R11)                    # R11 = value
        # A width-aware store, and the two-branch form it replaces had one bug
        # twice: both branches of the old `if` were a 64-bit `MOV` for anything
        # but a one-BYTE element, so `p[0] = 65` on a `Pointer[UInt8]` and
        # `q[0] += 5` on a `Pointer[Int32]` both overwrote the bytes after the
        # element. It was unreachable over a POINTER until `_sub_width` followed
        # the pointee, so the overwrite became a silent corruption of a
        # `malloc`'d buffer rather than a fault on a read-only `__TEXT` page.
        self._emit_subscript_store_at(Reg.RAX, Reg.R11)

    def _emit_float_subscript_aug(self, stmt, op: str) -> None:
        """`p[i] <op>= v` on a FLOAT pointee: the element's own double operation.

        The mirror of arm64's `_emit_float_subscript_aug` and it has the same
        contract: the element is read as its bits, combined with the value on
        SSE2 (`_emit_float_op_on_xmm`), and stored back at the same address,
        never through the integer ALU, which would add the patterns. The
        address is computed once and held in a slot across both evaluations,
        exactly as the integer form holds it.
        """
        target = stmt.target
        spelled_expr = (f"{M.spelled(target)} {stmt.op} "
                        f"{M.spelled(stmt.value)}")
        reason = M.float_binary_refusal(
            op, M.FLOAT_KIND, self._expr_str_kind(stmt.value), spelled_expr,
            left=target, right=stmt.value)
        if reason is not None:
            raise CodegenError(reason)
        self._emit_subscript_addr(target, element_kind_ok=True)  # RAX = address
        # The element's width, captured before the RHS can overwrite it, and
        # restored for the store — the same discipline the integer form keeps.
        width = self._sub_width
        self._push_slot(Reg.RAX)                      # [rsp] = address
        self._emit_subscript_load(Reg.RAX)            # old element bits
        self._push_slot(Reg.RAX)                      # [rsp] = old, [rsp+16] = addr
        self._emit_expr(stmt.value)                   # RAX = value bits
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))  # R11 = value
        self._pop_slot(Reg.RAX)                       # RAX = old
        self.asm.emit(encode_movq_xmm_rm64(0, Reg.RAX))      # XMM0 = old
        self.asm.emit(encode_movq_xmm_rm64(1, Reg.R11))      # XMM1 = value
        self._emit_float_op_on_xmm(op)                # RAX = old op value
        self._pop_slot(Reg.R10)                       # R10 = address
        self._sub_width = width
        self._emit_subscript_store_at(Reg.R10, Reg.RAX)

    def _emit_subscript_aug(self, stmt, op: str) -> None:
        """`obj[index] <op>= value` — one address, one read, one write.

        arm64's `_emit_subscript_aug` is the same algorithm; what differs is
        the register discipline, and it is the same discipline the rest of this
        backend already uses rather than a second one. Two 16-byte slots, in
        this order:

            [rsp]      old element, at the element's width
            [rsp+16]   the address

        The address is computed FIRST and survives the evaluation of both the
        element load and the right-hand side in slot 2. It has to: the index
        expression can contain a call, and an index re-evaluated after that
        call would name a different element of a list the call may have grown
        — a read-modify-write through a different address than it read.

        The element is loaded at the WIDTH `_emit_subscript_addr` established
        for this base (`_sub_width`), through the same pair of instructions
        `_emit_subscript` uses — including the byte load, because a `UInt8`
        element is a byte and a formal value is one 64-bit word, so `200` has
        to read back as 200 and not as the low byte of a neighbour.

        The operators are THIS backend's `_ALU_RR` and `_emit_shift_reg`, the
        same two tables `_emit_binop` and the plain-name `_emit_aug_assign`
        dispatch through. There is deliberately no operator list here: a second
        one is how `q[0] += 5` and `q[0] = q[0] + 5` come to answer differently
        about the same source.
        """
        if M.is_template_list_kind(self._expr_str_kind(stmt.target.obj)):
            # An augmented store writes THROUGH the address, and a Template
            # FIELD TUPLE is immutable in CPython (`TypeError` for item
            # assignment) — the address arm refuses `for_store`, but this
            # statement reaches the address without it and stores on its own,
            # so it asks here. Same shared text as the store's refusal, and
            # arm64's twin asks the same question at the same point.
            raise CodegenError(M.template_list_refusal(
                stmt.target, "augmented in place"))
        if M.subscript_float_element(self._cur_fn, stmt.target.obj,
                                     self._structs, self._functions):
            self._emit_float_subscript_aug(stmt, op)
            return
        reason = M.string_binary_refusal(
            op, self._expr_str_kind(stmt.target),
            self._expr_str_kind(stmt.value), spelled_op=stmt.op)
        if reason is not None:
            # A `char *` base has no element type to add to, and the store at
            # the end would write into the literal's own bytes: measured on both
            # architectures, `s[0] += 1` over a string literal built and died on
            # SIGBUS writing a read-only __TEXT page. arm64's subscript-aug path
            # asked no such question and so built the crash, which is why the
            # same refusal now sits on both sides of the pair rather than only
            # on this one.
            raise CodegenError(reason)
        target = stmt.target
        # `&`/`-`/`^` between two BLOBS are set algebra and the shared gate now
        # DEFERS them, but a subscript TARGET is an element, not a whole set
        # variable, and this backend has no fresh-blob lowering to store back
        # here either: without this the deferral would let `a[0] &= b` reach the
        # ALU as two blob addresses.
        if op in M.SET_ALGEBRA_OPS and (
                M.container_operand_is_blob(self._expr_str_kind(target))
                or M.container_operand_is_blob(self._expr_str_kind(stmt.value))):
            raise CodegenError(M.set_algebra_refusal(
                op, M.spelled(target), M.spelled(stmt.value),
                self._expr_is_set_like(target),
                self._expr_is_set_like(stmt.value), backend_has_emitter=False))
        self._emit_subscript_addr(target)             # RAX = address
        # The element's width belongs to the TARGET, and the RHS below can
        # itself be a subscript (`q[0] += r[1]`) whose address computation
        # overwrites `_sub_width`. The store at the end would then write at the
        # RHS's width — eight bytes into a `Pointer[Int32]` — so it is captured
        # here, after the target's address is decided and before anything else
        # can run, and restored before the store.
        width = self._sub_width
        self._push_slot(Reg.RAX)                      # [rsp] = address
        self._emit_subscript_load(Reg.RAX)            # old element, at its width
        self._push_slot(Reg.RAX)                      # [rsp] = old, [rsp+16] = addr
        self._emit_expr(stmt.value)                   # RAX = value
        self._pop_slot(Reg.R11)                       # R11 = old
        if op in _ALU_RR:
            # R11 is written as the LEFT operand so the operation reads in
            # source order — for `-` and `>>` the old value is the left one and
            # the assigned expression the right, and RAX is holding the right.
            self.asm.emit(_ALU_RR[op](Reg.R11, Reg.RAX))   # R11 = old op value
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
        elif op in ("<<", ">>"):
            # The count has to be in CL and the value in RAX, which is what
            # `_emit_shift_reg` takes. The signedness is the ELEMENT's own —
            # `model.shift_signedness` on the target, the same rule the
            # plain-name case uses on its name and `_emit_shift` uses on the
            # binary form, so `p[0] >>= n` and `p[0] = p[0] >> n` cannot
            # disagree about whether the result is signed.
            self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))
            self._emit_shift_reg(op, cmp_signed(
                M.shift_signedness(self._ttype(target))))
        else:
            raise CodegenError(
                f"unsupported augmented operator {stmt.op!r} on the formal "
                f"x86-64 path (supports + - * & | ^ << >>)")
        self._emit_trunc(common_type(self._ttype(target),
                                     self._ttype(stmt.value)))
        # The ADDRESS goes into a register that is not the one holding the
        # result. `mov [rax], rax` — the shape this had for one revision — is a
        # store of the element's own address into the element, and it is
        # invisible in every test that does not read the element back: the write
        # happens, the function returns, and the damage only shows up as a
        # number that is a pointer. arm64's twin uses X9 for the same reason.
        self._pop_slot(Reg.R10)                       # R10 = address
        self._sub_width = width                       # the TARGET's, not the RHS's
        self._emit_subscript_store_at(Reg.R10, Reg.RAX)

    def _emit_slice_store(self, target: F.SliceExpr, value) -> None:
        # The same construct arm64 lowers as a SAME-LENGTH in-place replace,
        # and the reason is the same one stated there: a formal blob cannot
        # change length without a compaction pass, so there is nowhere for the
        # difference between the range and the replacement to go.  This backend
        # refuses the WHOLE construct rather than the half it cannot implement,
        # because a slice here is a materialised copy and writing through one
        # would have to write back into its source blob — so the refusal is
        # wider, the reason is one sentence, and `model.slice_store_static_
        # length_refusal` is the narrower arm arm64 asks for the decidable
        # cases of the same question.  Measured on this tree, arm64 before that
        # narrower arm: `a = [3, 1, 2]` then `a[0:1] = [9, 9, 9]` exited 1 with
        # no output at all.
        raise CodegenError(M.slice_store_refusal())

    # ── `del` ───────────────────────────────────────────────────────────────
    #
    # The same three shapes arm64 lowers, in the same order and against the
    # same shared refusals, and the reason is the whole point of this group:
    # `DelStmt` was NOT in this backend's statement dispatch, so `del lst[0]`
    # built on arm64 (where it removed nothing, see
    # `FORMAL_del_of_a_subscript_is_a_silent_no_op_on_arm64`) and did
    # not build here, with "unsupported statement DelStmt" as the whole
    # diagnostic. One architecture silently wrong and the other refusing is the
    # shape that must not survive, so the vocabularies are shared
    # (`model.del_refusal`) and the algorithms are twins.

    def _emit_del(self, stmt) -> None:
        """`del target…` — list index/slice remove, dict key shift-delete.

        Bare Ident/Member del is a no-op (no GC; SRA slots persist), which is
        arm64's reading and the only one that can be true of a slot: there is
        no allocator to give the bytes back to.

        The multi-element index and the MLIR template are refused before the
        branches, through the same `multi_index_refusal_for` arm64 asks, and
        the four shapes this cannot lower come from `model.del_refusal` — so
        both architectures print the same words about the same source.
        """
        for target in stmt.targets:
            if isinstance(target, (F.IdentExpr, F.MemberExpr)):
                continue
            if isinstance(target, (F.SubscriptExpr, F.SliceExpr)) \
                    and M.is_template_list_kind(
                        self._expr_str_kind(target.obj)):
                # `del` from a Template FIELD TUPLE: CPython's tuple is
                # immutable (a delete raises `TypeError`), and the
                # shift-delete below walks a frame blob — count at offset 0,
                # elements inline — while the tuple's count is at offset 8
                # and its elements off the `data` pointer. Refused by name
                # with the same text the store and the slice ask, and
                # arm64's twin asks the same question at the same point.
                raise CodegenError(M.template_list_refusal(
                    target, "deleted from"))
            if isinstance(target, F.SubscriptExpr) and (
                    M.is_multi_index(target.index)
                    or M.is_mlir_template(target)):
                # The dict-known container key falls through to
                # `_emit_del_dict_key`, which compares element-wise at run
                # time — the same admission placement and the dict scan ask,
                # so `del` cannot disagree with a read of the same key.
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
                        "on the formal x86-64 path")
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
                    0 if M.is_apart(target) else self._for_blob_depth)
                if walk is not None:
                    raise CodegenError(walk)
            _del_obj = getattr(target, "obj", None)
            why = M.del_refusal(
                target,
                self._is_string_subscript(target.obj)
                if isinstance(target, F.SubscriptExpr) else False,
                self._del_base_is_pointer(target),
                self._expr_is_tuple_like(_del_obj)
                if isinstance(target, (F.SubscriptExpr, F.SliceExpr)) else False,
                self._expr_is_range_like(_del_obj)
                if isinstance(target, (F.SubscriptExpr, F.SliceExpr)) else False)
            if why is not None:
                raise CodegenError(why)
            if isinstance(target, F.SliceExpr):
                self._emit_del_list_range(
                    self._del_base_key(target.obj), target.start, target.stop,
                    target.step)
                continue
            if isinstance(target, F.SubscriptExpr):
                if self._is_dict_subscript(target.obj):
                    self._emit_del_dict_key(target)
                    continue
                if isinstance(target.index, F.SliceExpr):
                    self._emit_del_list_range(
                        self._del_base_key(target.obj),
                        target.index.start, target.index.stop,
                        target.index.step)
                    continue
                self._emit_del_list_index(target)
                continue
            raise CodegenError(
                f"unsupported del target on the formal x86-64 path "
                f"(got {type(target).__name__})")

    def _del_base_key(self, obj) -> str:
        """The local-slot key `del` reads the blob out of.

        An IdentExpr names the slot; an IdentExpr-rooted MemberExpr chain is an
        SRA slot (`a.b.c` → `"a.b.c"`), which is the same table `_store_var`
        and `_tuple_target_key` use. arm64's twin is `_member_slot_key` too.
        """
        key = (obj.name if isinstance(obj, F.IdentExpr)
               else _member_slot_key(obj))
        if key is None:
            raise CodegenError(M.del_refusal(obj, False, False) or "")
        return key

    def _del_base_is_pointer(self, target) -> bool:
        """Whether `target`'s base is a POINTER rather than a container.

        The READ path's own question — `subscript_base_lowering` answers
        `"load"` for a pointer whose pointee width this module established —
        asked here so `del p[0]` is refused rather than taking the buffer's
        first word for a count. arm64's twin asks the same predicate.
        """
        obj = getattr(target, "obj", None)
        if obj is None:
            return False
        shape, _width, _signed, _why = M.subscript_base_lowering(
            self._cur_fn, obj, self._structs, self._functions, self._structs)
        return shape == "load"

    def _emit_del_list_index(self, target) -> None:
        """`del lst[i]` — shift left, count-- (out of range → exit 1).

        The bounds check and the negative-index wrap are `_emit_subscript_addr`'s
        — the element ADDRESS comes out of the same computation the read path
        uses, so `del lst[9]` and `printf(lst[9])` fail the same way — and the
        index is recovered from that address rather than re-evaluated, which is
        what keeps a `del lst[f()]` from calling `f` twice.
        """
        self._storing_at = True
        self._emit_subscript_addr(target)             # RAX = &elem
        self._storing_at = False
        self._push_slot(Reg.RAX)                      # [rsp] = elem address
        # The base is read straight into R11 and NOT pushed: the one slot on
        # the stack has to be the element address, and a second push here put
        # the base where the pop expected the address — `del a[0]` then
        # recovered index 2 out of `&elem[0]`, shifted nothing and printed
        # `2 10`, which is the pre-fix arm64 answer on this architecture.
        self._emit_expr(target.obj)                   # RAX = base
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))       # R11 = base
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # R10 = count
        self._pop_slot(Reg.R9)                        # R9 = element address
        # i = (elem - (base + 8)) >> 3
        self.asm.emit(encode_mov_r64_r64(Reg.R8, Reg.R11))
        self.asm.emit(encode_add_r64_imm8(Reg.R8, 8))
        self.asm.emit(encode_sub_r64_r64(Reg.R9, Reg.R8))
        self.asm.emit(encode_shift_r64_imm8(">>", Reg.R9, 3))
        self.asm.emit(encode_add_r64_imm8(Reg.R9, 1))              # R9 = j = i+1
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop_label = f"{fn}_dlsi{wid}"
        end_label = f"{fn}_dlse{wid}"
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R10))
        self._emit_jcc(COND_AE, end_label)            # j >= count → done
        self._emit_elem_addr(Reg.R11, Reg.R9, Reg.R8)              # R8 = &elem[j]
        # TWO registers, because the address and the value are different words:
        # loading the value into the address register and then subtracting 8
        # from IT produced `&elem[j-1] - (elem[j] - 8)` as the store address,
        # which for `xs = [10, 11]; del xs[0]` is 3 — a store to address 3 and
        # a SIGSEGV (measured on x86-64 after the register remap below; arm64
        # has one register fewer to spare here and never had the shape).
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R8, 0))      # elem[j]
        self.asm.emit(encode_sub_r64_imm8(Reg.R8, 8))              # &elem[j-1]
        self.asm.emit(encode_mov_rm64_r64(Reg.R8, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R9, 1))
        self._emit_jmp(loop_label)
        self.asm.label(end_label)
        self.asm.emit(encode_sub_r64_imm8(Reg.R10, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))

    def _emit_del_dict_key(self, target) -> None:
        """`del d[k]` — scan for the key, then shift the pairs over it.

        A missing key exits 1, the same signal the dict READ path gives
        (`_emit_dict_lookup_addr` has no exception runtime to raise KeyError
        with) — one convention for both directions through the same blob, so
        `del d["nope"]` and `printf("%d", d["nope"])` agree.
        """
        base_key = self._del_base_key(target.obj)
        self._emit_expr(target.index)                 # RAX = key
        self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RAX))   # R10 = key
        self._load_var(base_key, Reg.R11)             # R11 = blob
        self.asm.emit(encode_mov_r64_rm64(Reg.RCX, Reg.R11, 0))   # RCX = count
        self._emit_mov_imm(Reg.RDX, 0)                # RDX = i
        self._if_counter += 1
        iid = self._if_counter
        fn = self.func_name
        loop_label = f"{fn}_ddk{iid}_loop"
        miss_label = f"{fn}_ddk{iid}_miss"
        found_label = f"{fn}_ddk{iid}_found"
        next_label = f"{fn}_ddk{iid}_next"
        shift_label = f"{fn}_ddk{iid}_shift"
        shd_label = f"{fn}_ddk{iid}_shd"
        end_label = f"{fn}_ddk{iid}_end"
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.RDX, Reg.RCX))
        self._emit_jcc(COND_AE, miss_label)           # i >= count → not found
        self._emit_elem_addr(Reg.R11, Reg.RDX, Reg.R9, header=8, scale=4)
        self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.R9, 0))       # key_i
        _del_elems = M.container_key_elements(target.index)
        if self._key_is_compared_by_text(target.obj, target.index):
            self._emit_same_text(Reg.R9, Reg.R10, found_label)
        elif _del_elems is not None:
            # Container key: element-wise at run time against the
            # materialised needle in R10, the dict scan's own compare. R9
            # keeps the candidate pointer; RAX/RSI are scratch (RSI is this
            # lowering's own scratch in the shift loop below, dead here);
            # a mismatch goes to `next_label`, a full match to `found`.
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
            self.asm.emit(encode_cmp_r64_imm32(Reg.RAX, len(_del_elems)))
            self._emit_jcc(COND_NE, next_label)
            for j in range(len(_del_elems)):
                self.asm.emit(encode_mov_r64_rm64(
                    Reg.RAX, Reg.R9, M.element_offset(j)))
                self.asm.emit(encode_mov_r64_rm64(
                    Reg.RSI, Reg.R10, M.element_offset(j)))
                if M.key_element_is_text(
                        self._expr_str_kind(_del_elems[j]), _del_elems[j]) \
                        and M.dict_key_element_string_compare_safe(
                            self._vkinds, target.obj, j):
                    # CONTENT compare at this position (see the lookup
                    # scan's string arm): RAX/RSI become the cursors,
                    # R9/R8 the byte temps (R9 is reloaded per
                    # candidate; R10 keeps the needle).
                    sloop = f"{fn}_ddks{iid}_{j}_loop"
                    sdone = f"{fn}_ddks{iid}_{j}_done"
                    self.asm.label(sloop)
                    self.asm.emit(encode_movzx_r64_rm8(Reg.R9, Reg.RAX, 0))
                    self.asm.emit(encode_movzx_r64_rm8(Reg.R8, Reg.RSI, 0))
                    self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R8))
                    self._emit_jcc(COND_NE, next_label)
                    self.asm.emit(encode_cmp_r64_imm8(Reg.R9, 0))
                    self._emit_jcc(COND_E, sdone)
                    self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))
                    self.asm.emit(encode_add_r64_imm8(Reg.RSI, 1))
                    self._emit_jmp(sloop)
                    self.asm.label(sdone)
                    continue
                self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.RSI))
                self._emit_jcc(COND_NE, next_label)
            self._emit_jmp(found_label)
        elif (M.dict_scan_keys_are_containers(self._vkinds, target.obj)
                and M.container_name_needle_is_blob(self._vkinds,
                                                    target.index)):
            # A name-bound blob needle: the run-time-count form of the
            # static compare above (arm64 `_emit_key_blob_eq_dyn`'s
            # shape). RAX/RSI are the candidate/needle cursors and R8
            # the remaining count; R9/R10 are the element temps once
            # the cursors hold the pointers (the shift loop below
            # rewrites R10 as a pair half either way).
            dyn_loop = f"{fn}_ddkd{iid}_loop"
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R9, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.R10, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R8))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R9))
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.R10))
            self.asm.emit(encode_add_r64_imm8(Reg.RSI, 8))
            self.asm.label(dyn_loop)
            self.asm.emit(encode_cmp_r64_imm8(Reg.R8, 0))
            self._emit_jcc(COND_E, found_label)
            self.asm.emit(encode_mov_r64_rm64(Reg.R9, Reg.RAX, 0))
            self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RSI, 0))
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R10))
            self._emit_jcc(COND_NE, next_label)
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 8))
            self.asm.emit(encode_add_r64_imm8(Reg.RSI, 8))
            self.asm.emit(encode_sub_r64_imm8(Reg.R8, 1))
            self._emit_jmp(dyn_loop)
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R10))
            # SETcc then a TEST before the Jcc: a bare Jcc after a SETcc reads
            # the flags the CMP left, which is a second run of the comparison
            # rather than its result — `_emit_jcc_bool`'s whole reason.
            self._emit_setcc_bool(Reg.R8, "sete")
            # COND_E, and not the COND_NE `_emit_dict_lookup_addr` uses on the same
            # `sete`: there the branch IS the hit, here the fall-through is. With
            # COND_NE the scan skipped the pair it had just matched and removed
            # the NEXT one — `del d["a"]` took "a" out of the count and left "a"
            # in the blob, so `d["b"]` then missed and the program exited 1 with
            # its output still in the stdio buffer.
            self._emit_jcc_bool(Reg.R8, COND_E, next_label)
            self._emit_jmp(found_label)
        self.asm.label(next_label)
        self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))
        self._emit_jmp(loop_label)
        self.asm.label(found_label)
        self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))            # j = i + 1
        self.asm.label(shift_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.RDX, Reg.RCX))
        self._emit_jcc(COND_AE, shd_label)            # j >= count → done
        self._emit_elem_addr(Reg.R11, Reg.RDX, Reg.R9, header=8, scale=4)
        # R10 and RSI as the two halves of pair `j`: R10 held the NEEDLE, which
        # the scan has already matched, and RSI is this lowering's own scratch.
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R9, 0))     # key_j
        self.asm.emit(encode_mov_r64_rm64(Reg.RSI, Reg.R9, 8))     # value_j
        self.asm.emit(encode_sub_r64_imm8(Reg.R9, 16))             # pair j-1
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 0, Reg.R10))
        self.asm.emit(encode_mov_rm64_r64(Reg.R9, 8, Reg.RSI))
        self.asm.emit(encode_add_r64_imm8(Reg.RDX, 1))
        self._emit_jmp(shift_label)
        self.asm.label(shd_label)
        self.asm.emit(encode_sub_r64_imm8(Reg.RCX, 1))
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.RCX))
        self._emit_jmp(end_label)
        self.asm.label(miss_label)
        # LOUD, for the same reason the READ's miss is: one rule ("that key is
        # not in that dict") said in one place, at both sites.  Measured on this
        # tree, both backends, `del d["a"]` twice — the second of which misses —
        # exited 1 with nothing on stdout and nothing on stderr.
        self._emit_stop_diagnostic(M.dict_lookup_miss_message(
            M.spelled(target.obj), M.spelled(target.index)), saving=Reg.R10)
        self._say_key(target.index, Reg.RBX)
        self._emit_call_exit(1)
        self.asm.label(end_label)

    def _emit_del_list_range(self, name: str, start, stop, step) -> None:
        """Remove [start, stop) from list `name` (memmove the tail, count).

        Python's bound rules, in arm64's order and for arm64's reasons: a
        negative bound gains the count, one still negative after that clamps
        to 0, `stop` clamps to [start, count], and start >= stop removes
        nothing. A `step` is refused by `model.del_refusal` before this runs.

        THE BOUNDS ARE EVALUATED WITH THE COUNT ON THE STACK, because a bound
        is where a call, a nested subscript or a blob materialization runs and
        any of them writes RAX — which is where the base and the count live
        when they are loaded. Two pushes, and the copy loop reloads the base
        and the count from the stack rather than trusting the registers across
        the two bound expressions.
        """
        if step is not None:
            raise CodegenError(
                "del slice with step is not supported on the formal x86-64 "
                "path")
        self._load_var(name, Reg.R11)                 # R11 = blob
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # count
        self._push_slot(Reg.R10)                      # [rsp] = count
        if start is None:
            self._emit_mov_imm(Reg.RCX, 0)            # RCX = start
        else:
            self._emit_expr(start)                    # RAX = start
            self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RAX))
            self._emit_slice_bound_normalize(Reg.RCX, 0)
        self._push_slot(Reg.RCX)                      # [rsp] = start
        # TWO pushes above, so TWO pops here — the omitted `stop` included.
        # Popping only one of them left `start` where the count was, so
        # `del lst[-2:]` removed [2, 2) and printed the list unchanged; and a
        # third pop underflows the frame and leaves RSP 16 bytes high for the
        # rest of the function, which is its own silent corruption.
        if stop is None:
            self._pop_slot(Reg.RCX)                   # start
            self._pop_slot(Reg.R10)                   # count
            self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.R10))  # stop = count
        else:
            self._emit_expr(stop)                     # RAX = stop
            self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))  # RDX = stop
            self._emit_slice_bound_normalize(Reg.RDX, 16)
            self._pop_slot(Reg.RCX)                   # start
            self._pop_slot(Reg.R10)                   # count
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        keep_hi = f"{fn}_dlkh{wid}"
        keep_lo = f"{fn}_dlkl{wid}"
        loop_label = f"{fn}_dlrm{wid}"
        mend_label = f"{fn}_dlre{wid}"
        skip_label = f"{fn}_dlrs{wid}"
        # stop = min(stop, count): keep the bound when count is ABOVE it.
        # `cmp R15, R13` is count - stop, so `ja` (count > stop) is the keep
        # and the fall-through is the clamp — the other polarity turns
        # `del b[1:3]` on a four-element list into `del b[1:4]`, which removes
        # three elements and then reads the fourth out of a three-element
        # blob.
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.RDX))
        self._emit_jcc(COND_A, keep_hi)
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.R10))       # stop = count
        self.asm.label(keep_hi)
        # stop = max(stop, start)  (empty when stop <= start)
        self.asm.emit(encode_cmp_r64_r64(Reg.RDX, Reg.RCX))
        self._emit_jcc(COND_AE, keep_lo)              # stop >= start → keep
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RCX))       # stop = start
        self.asm.label(keep_lo)
        # n_del = stop - start; nothing to do when it is 0
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.RDX))
        self.asm.emit(encode_sub_r64_r64(Reg.RSI, Reg.RCX))
        self._emit_jcc_bool(Reg.RSI, COND_E, skip_label)
        # The bound EXPRESSIONS may have written the base and the count, so
        # both come back from the name rather than from the registers. `stop`
        # is in RDX through all of this and the count moves to R10, which is
        # why the copy loop below does not reload it into RDX and lose it.
        self._load_var(name, Reg.R11)                 # base
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # count
        # copy [stop, count) → [start, start + (count - stop))
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RDX))        # j = stop
        self.asm.label(loop_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.R10))
        self._emit_jcc(COND_AE, mend_label)            # j >= count → done
        self._emit_elem_addr(Reg.R11, Reg.R9, Reg.RAX)
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RAX, 0))    # elem[j]
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R9))
        self.asm.emit(encode_sub_r64_r64(Reg.RAX, Reg.RDX))       # j - stop
        self.asm.emit(encode_add_r64_r64(Reg.RAX, Reg.RCX))       # + start
        self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RAX)
        self.asm.emit(encode_mov_rm64_r64(Reg.RAX, 0, Reg.R8))
        self.asm.emit(encode_add_r64_imm8(Reg.R9, 1))
        self._emit_jmp(loop_label)
        self.asm.label(mend_label)
        self.asm.emit(encode_sub_r64_r64(Reg.R10, Reg.RSI))       # count -= n
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        self.asm.label(skip_label)

    def _emit_slice_bound_normalize(self, reg: Reg, count_off: int) -> None:
        """Python's negative-index rule for one slice bound, in `reg`.

        A negative bound gains the count; one still negative after that clamps
        to 0, because `del lst[-99:2]` on a four-element list removes two
        elements and not the whole list. `count_off` is the byte offset from
        RSP of the count pushed by the caller, so this is safe to run between
        two bound EXPRESSIONS — either of which writes RAX and anything else
        it likes.

        The signed compare against zero is the one `_emit_bounds_check` uses
        for the same question (a negative subscript index), so `del lst[-1]`
        and `printf("%d", lst[-1])` agree on which element that is.
        """
        self._if_counter += 1
        bid = self._if_counter
        fn = self.func_name
        wrapped = f"{fn}_dlw{bid}"
        done = f"{fn}_dlc{bid}"
        self.asm.emit(encode_cmp_r64_imm8(reg, 0))
        self._emit_jcc(COND_GE, wrapped)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RSP, count_off))
        self.asm.emit(encode_add_r64_r64(reg, Reg.RAX))          # += count
        self.asm.label(wrapped)
        self.asm.emit(encode_cmp_r64_imm8(reg, 0))
        self._emit_jcc(COND_GE, done)
        self._emit_mov_imm(reg, 0)
        self.asm.label(done)

    def _tuple_target_key(self, el):
        """One element of a tuple-assignment target, as something `_store_var`
        can store into — a name, a frame-slot key, or a nested list of either.

        The three shapes of `a, b = …` / `h.x, h.y = …` / `a, (b, c) = …`, and
        one function deciding all three so a shape cannot be handled in one and
        missed in the other.  arm64's `_tup_slot` is the same table with the
        same three answers.

        A `MemberExpr` whose key the slot tables do not name is REFUSED, and
        through the same `model.field_access_refusal` the single-assignment
        branch uses, because it is the same shape and not a tuple-specific one:
        a field of an object formal has no model for.  arm64 would have reached
        `_store_var` and fallen through into a register nobody allocated (the
        `mov x19, src` the single-assignment branch's comment records), so
        refusing here is the SHARED answer and not an x86-64-only one.

        A `SubscriptExpr` is the FOURTH shape, and it is the one that is not a
        `_store_var` key at all: an element of a blob has no frame home to name,
        its address is computed.  So it becomes a `("sub", el)` tag — the one
        entry of this table that is a tuple rather than a string — and
        `_emit_for_unpack` routes it to `_emit_subscript_store_reg`, the same
        bounds-checked store `a[i] = v` emits, reached with the value already in
        a register.  That is arm64's `("sub", el)` and its `_store_tup_slot`,
        under the same names, so `a[0], b = 1, 2` is lowered rather than refused
        by node type on one architecture and answered on the other — and, as on
        arm64, an out-of-range index in a tuple target exits(1) exactly as it
        does in a plain store, because it is the same store.
        """
        if isinstance(el, F.IdentExpr):
            return el.name
        if isinstance(el, F.MemberExpr):
            key = self._frame_member_slot(el)
            if key is None:
                # No base emitted first: a tuple target is not part of a
                # program the way a store's own target is, and the refusal's
                # base is the same one the sentence names.
                raise CodegenError(M.member_access_refusal(
                    el, self.func_name, self._frame_holders))
            return key
        if isinstance(el, (F.ListExpr, F.TupleExpr)):
            return [self._tuple_target_key(e) for e in el.elements]
        if isinstance(el, F.SubscriptExpr):
            return ("sub", el)
        raise CodegenError(
            "tuple assignment targets must be plain names or fields on the "
            f"formal x86-64 path (got {type(el).__name__})")

    def _emit_tuple_assign(self, stmt) -> None:
        """`a, b = rhs` — the RHS must be a `[count][e0…]` blob.

        The count is checked against the target arity and a mismatch
        exits(1), the same signal an out-of-range subscript gives.

        A target element is whatever `_store_var` can store into, which is the
        WHOLE of what makes the two architectures one implementation here: a
        plain name gets its register or spill slot, and a `h.<field>` target
        gets the frame-slot store the single-assignment branch above already
        emits (`mov [holder + 8*slot], value`) — the same store, through the same
        `_store_var`, so a tuple unpack and a plain store cannot disagree about
        where a field's value lands.  arm64's `_store_tup_slot` reaches the same
        two shapes and its `_store_var` does the same dispatch, which is why
        this needs no new instruction and no new rule: it needed the TARGET
        SHAPE to be passed through instead of refused.

        A NESTED target group is a second unpack against the element at its
        position, and `_emit_for_unpack` takes one as a nested list.  It used to
        be flattened — `names.extend(...)` per element — which is what the arity
        check then counted, so `a, (b, c) = 1, (2, 3)` compared a blob count of
        2 against a target count of 3 and exited(1) with nothing printed, while
        arm64 answered `a=1 b=2 c=3` and CPython agrees with arm64.

        A SUBSCRIPT target (`a[0], b = 1, 2`) is the fourth shape and the one
        that is not a `_store_var` key, which is why `_tuple_target_key` used to
        reach its `raise` for it and refuse the whole statement: it builds the
        list of keys here, and a node it could not name stopped the statement
        before a single instruction was emitted.  It now becomes a
        `("sub", el)` tag and lands in the same `a[i] = v` store, so this
        construct is lowered on both architectures and its out-of-range index
        exits(1) on both.
        """
        keys = []
        for el in stmt.target.elements:
            keys.append(self._tuple_target_key(el))
        if not keys:
            raise CodegenError("tuple assignment needs at least one target")
        # The container family's refusal, asked before the RHS is emitted so a
        # frame address cannot reach `_emit_for_unpack`'s arity check — which
        # reads offset 0 of the operand and calls it a count, so on a frame it
        # compares the target arity against a FIELD's value. Measured here and
        # on arm64: `p = P(2, 99); a, b = p` printed `a=99 b=171778048` on
        # x86-64 and `a=99 b=0` on arm64, and with `x = 1` the same program
        # exited 1 printing nothing, where CPython prints `a=2 b=99` and
        # `a=1 b=2`.
        self._refuse_frame_unpack_operand(stmt.value)
        self._emit_expr(stmt.value)
        # The stride is the DICT question, asked at the one call site with a
        # container on the right. arm64's `_emit_tuple_assign` reads the same
        # `M.walk_stride` for the same statement, so the two architectures
        # cannot answer differently about what `k, v = d` binds.
        self._emit_for_unpack(keys, Reg.RAX,
                              f"{self.func_name}_ta{self._while_counter}",
                              stride=M.walk_stride(
                                  self._is_dict_subscript(stmt.value)))

    def _emit_slice_parts(self, obj, start, stop, step) -> None:
        """`obj[start:stop:step]` → a NEW blob holding the selected elements.

        Python slice semantics over a blob: a missing bound defaults per side
        (0 / len going up, -1 / len-1 coming down), a negative bound counts
        from the end, and the result is empty when the range runs the wrong
        way. The result is a copy — a blob has no spare capacity, and the
        source may be shared with another name.

        A non-literal step has no compile-time value, so the element stride
        the copy loop folds into its address arithmetic is unknown here; that
        raises rather than emitting a wrong stride.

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
        if M.is_template_list_kind(self._expr_str_kind(obj)):
            # A Template FIELD TUPLE: the loop below reads the base's count
            # from offset 0, which for the runtime `MojoList` is the element
            # array's ADDRESS — the walk would start at the struct with a
            # length taken from a pointer. CPython slices the tuple (a new
            # tuple), and building one is a runtime-tuple construction this
            # path does not have; refused by name with the shared text.
            # arm64's twin carries the same guard.
            raise CodegenError(M.template_list_refusal(obj, "sliced"))
        sreason = M.string_slice_refusal(
            self._expr_str_kind(obj), M.spelled(obj))
        if sreason is not None:
            raise CodegenError(sreason)
        lit_step = self._static_int(step) if step is not None else 1
        if lit_step is None:
            raise CodegenError(
                "a slice with a non-literal step is not lowered on the formal "
                "x86-64 path: the copy loop's stride is fixed at emit time")
        if lit_step == 0:
            raise CodegenError(
                "a slice step of 0 is a ValueError in Python and has no "
                "meaning on the formal x86-64 path")
        ascending = lit_step > 0
        stride = 8 * abs(lit_step)

        self._emit_expr(obj)
        self._push_slot(Reg.RAX)                   # source blob
        cap = 64
        static_len = self._static_int(stop)
        if static_len is not None and static_len > 0:
            cap = static_len
        offset = self._reserve_blob(8 + 8 * cap, "a slice view")
        self._pop_slot(Reg.RSI)                    # source
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RSI, 0))   # n

        def bound(expr, default):
            return expr if expr is not None else F.IntLiteral(default)

        self._emit_expr(bound(start, 0 if ascending else -1))
        self._push_slot(Reg.RAX)
        fn = self.func_name
        # The per-SLICE id, allocated before the first label below rather than
        # after it: every other label this emitter defines carries a per-site
        # counter (`assert{aid}`, `rok{rid}`, `bnds{bid}`, `sl{sid}`), and the
        # three clamp labels used to be the exception — `f_s4a`/`_z`/`_c`, named
        # after the REGISTER alone. `Assembler.label` keeps the LAST address for
        # a name, so a second slice in the same function rebound the first
        # slice's `jge` to the second's clamp block, which is a branch into the
        # middle of another instruction sequence: the first slice's copy loop
        # then ran with the second's `r8`/`r9`, and `xs[1:3]` followed by
        # `xs[2:6]` either faulted or answered the wrong number silently
        # (fixed 2026-10-03 in 68671a62).
        self._if_counter += 1
        sid = self._if_counter
        if stop is None and ascending:
            # `xs[3:]` runs to the END of the sequence, so the default stop
            # is the element count — a runtime value, not a literal. Using 0
            # here instead makes every open-ended slice empty (stop <= start)
            # and every read of the result a bounds failure.
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
        else:
            self._emit_expr(bound(stop, -1))
        self.asm.emit(encode_mov_r64_r64(Reg.RDX, Reg.RAX))    # stop
        self._pop_slot(Reg.RCX)                                 # start
        # Clamp each bound into [0, n]; a negative one counts from the end.
        #
        # …EXCEPT the descending stop default, which is Python's sentinel for
        # "one before the first element" and is not an index into the list at
        # all. Wrapping it adds n, which makes it `n - 1` — the same word as
        # the descending start default — so `xs[::-1]` and `xs[5::-1]`
        # counted zero elements and read as empty lists. The count below is
        # `|stop - start| / |step|` and it wants the sentinel as it stands.
        wrap = ([Reg.RCX] if not ascending and stop is None
                else [Reg.RCX, Reg.RDX])
        for reg in wrap:
            tag = f"{fn}_sl{sid}_c{reg.value}"
            self.asm.emit(encode_cmp_r64_imm8(reg, 0))
            self._emit_jcc(COND_GE, f"{tag}a")
            self.asm.emit(encode_add_r64_r64(reg, Reg.R8))
            self.asm.label(f"{tag}a")
            self.asm.emit(encode_cmp_r64_imm8(reg, 0))
            self._emit_jcc(COND_GE, f"{tag}z")
            self._emit_mov_imm(reg, 0)
            self.asm.label(f"{tag}z")
            self.asm.emit(encode_cmp_r64_r64(reg, Reg.R8))
            self._emit_jcc(COND_LE, f"{tag}c")
            self.asm.emit(encode_mov_r64_r64(reg, Reg.R8))
            self.asm.label(f"{tag}c")
        # n has done its work; R8 now carries the clamped start, which the
        # copy loop needs and RCX does not have room for.
        self.asm.emit(encode_mov_r64_r64(Reg.R8, Reg.RCX))

        empty_label = f"{fn}_sl{sid}_empty"
        go_label = f"{fn}_sl{sid}_go"
        # count = ceil(|stop - start| / |step|) when the range runs the right
        # way, else 0. The divide is the unsigned DIV form, so RDX is zeroed
        # first and the quotient comes back in RAX.
        if ascending:
            self.asm.emit(encode_cmp_r64_r64(Reg.RDX, Reg.RCX))
        else:
            self.asm.emit(encode_cmp_r64_r64(Reg.RCX, Reg.RDX))
        self._emit_jcc(COND_LE, empty_label)
        # Two-operand SUB writes the difference into its FIRST operand, so
        # the subtraction happens in RDX and the result moves to R9.
        self.asm.emit(encode_sub_r64_r64(Reg.RDX, Reg.RCX))
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RDX))
        if not ascending:
            self.asm.emit(encode_neg_r64(Reg.R9))
        self._emit_mov_imm(Reg.R10, abs(lit_step))
        self.asm.emit(encode_add_r64_r64(Reg.R9, Reg.R10))
        self.asm.emit(encode_sub_r64_imm32(Reg.R9, 1))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R9))
        self.asm.emit(encode_xor_edx_edx())
        self.asm.emit(encode_div_r64(Reg.R10))
        self.asm.emit(encode_mov_r64_r64(Reg.R9, Reg.RAX))     # count
        self._emit_jmp(go_label)
        self.asm.label(empty_label)
        self._emit_mov_imm(Reg.R9, 0)
        self.asm.label(go_label)

        self._emit_blob_base(offset, Reg.RDI)
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R9))
        # src = blob + 8 + 8*start  (the element area, at the clamped start)
        self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RSI))
        self.asm.emit(encode_add_r64_imm32(Reg.R10, 8))
        self.asm.emit(encode_shift_r64_imm8("<<", Reg.R8, 3))
        self.asm.emit(encode_add_r64_r64(Reg.R10, Reg.R8))
        self.asm.emit(encode_mov_r64_r64(Reg.RCX, Reg.RDI))
        self.asm.emit(encode_add_r64_imm32(Reg.RCX, 8))
        self._emit_mov_imm(Reg.R11, 0)
        copy_label = f"{fn}_sl{sid}_copy"
        done_label = f"{fn}_sl{sid}_done"
        self.asm.label(copy_label)
        self.asm.emit(encode_cmp_r64_r64(Reg.R11, Reg.R9))
        self._emit_jcc(COND_AE, done_label)
        self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.R10, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.RCX, 0, Reg.R8))
        if ascending:
            self.asm.emit(encode_add_r64_imm32(Reg.R10, stride))
        else:
            self.asm.emit(encode_sub_r64_imm32(Reg.R10, stride))
        self.asm.emit(encode_add_r64_imm32(Reg.RCX, 8))
        self.asm.emit(encode_add_r64_imm8(Reg.R11, 1))
        self._emit_jmp(copy_label)
        self.asm.label(done_label)
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.RDI))

    def _emit_comprehension(self, expr: F.Comprehension) -> None:
        """Lower a list/set/dict/generator comprehension to a frame blob.

        The result layout is the list/dict one (`[count][element…]`), built by
        APPENDING: the blob is reserved with a capacity up front (a blob has
        no way to grow), the count starts at 0 and is incremented per element,
        and appending past the reserved capacity exits(1) rather than writing
        past the blob area. Nested generators recurse, each with its own
        `_ci{d}`/`_cb{d}` temps, so a comprehension inside a for (or the
        reverse) cannot alias a loop's.

        A dict comprehension stores its KEY in `.element` and its VALUE in
        `.value` — the parser's swap, which the arm64 backend also relies on."""
        is_dict = (getattr(expr, "kind", "list") == "dict")
        gens = expr.generators or []
        elem_size = 16 if is_dict else 8
        if not gens:
            offset = self._reserve_blob(8, "a comprehension")
            self._emit_blob_base(offset, Reg.RAX)
            self._emit_mov_imm(Reg.R11, 0)
            self.asm.emit(encode_mov_rm64_r64(Reg.RAX, 0, Reg.R11))
            self._emit_blob_base(offset, Reg.RAX)
            return

        cap = self._compr_cap(expr)
        avail = self._blob_available() - self._blob_used()
        if avail < 8:
            raise CodegenError(M.frame_blob_refusal(
                "a comprehension", 8, avail))
        max_cap = (avail - 8) // elem_size
        cap = max(0, min(cap, max_cap))
        offset = self._reserve_blob(8 + elem_size * cap, "a comprehension")
        self._emit_blob_base(offset, Reg.R11)
        self._emit_mov_imm(Reg.R10, 0)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))

        d0 = self._compr_depth
        self._compr_depth = d0 + len(gens)
        # `_container_ctx` is AMBIENT — `_emit_binop` reads it at whatever depth
        # it finds itself — so a comprehension reached from a container position
        # (here, a parent generator's iterable; also a for-iterable and a
        # membership RHS) lowered its OWN body under that position: `[x + i for
        # x in [10, 20]]` inside a parent generator's iterable took the concat
        # path, copied the integer 10 as a blob base and faulted (SIGSEGV,
        # `movq (%rsi), %r8` with rsi = 10). Inside a comprehension `+` is
        # arithmetic and the operands decide on their own
        # (`_is_container_expr`), so the body is emitted outside the context and
        # each generator's iterable re-establishes it below. arm64's twin.
        saved_ctx = self._container_ctx
        self._container_ctx = 0
        try:
            self._emit_compr_gen(expr, 0, offset, is_dict, cap, d0)
        finally:
            self._container_ctx = saved_ctx
            self._compr_depth = d0
        self._emit_blob_base(offset, Reg.RAX)
        self._emit_pairs_once(expr)



    def _take_element_copy(self, node, region):
        """`(src offset, nbytes, dst region base, dst stride)` for the append,
        or None when this element needs no storage of its own.

        The x86-64 twin of arm64's, for arm64's reasons: the record is what the
        element's own emission reserved and the region is what the prediction
        sized, so a blob one of them saw and the other did not is a refusal
        rather than the aliasing bug the region exists to remove."""
        made = self._materialised.pop(id(node), None)
        if made is None:
            return None
        if region is None:
            raise CodegenError(M.comprehension_element_not_sized(
                M.spelled(node)))
        return (made[0], made[1], region[0], region[1])

    def _emit_compr_gen(self, expr: F.Comprehension, gi: int, res_offset: int,
                        is_dict: bool, cap: int, d0: int) -> None:
        """Recursive generator walk: gen[gi] … gen[-1], then append.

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
            # the arm64 backend's leaf is the same shape.
            _before = self._list_cursor
            if is_dict:
                self._emit_expr(expr.element)          # KEY
                self._push_slot(Reg.RAX)
                self._emit_expr(expr.value)            # VALUE
                self._refuse_an_element_blob(expr.element, cap,
                                             self._list_cursor - _before)
                self._compr_append_pair(res_offset, cap)
            else:
                # An element the relocation accepts builds each container it
                # opens in the slot its own iteration owns (see
                # `_emit_relocated_blob_base`): the context tells the literal
                # emitters that this element is that shape, and the decision
                # is `model.comprehension_element_is_relocatable`'s so both
                # backends relocate the same elements.
                is_set = expr.kind == "set"
                if is_set:
                    self._require_set_comprehension_element(expr.element, expr)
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
                self._compr_append_elem(
                    res_offset, cap, distinct=is_set,
                    text=self._key_is_compared_by_text(expr, expr.element))
            return

        gen = gens[gi]
        di = d0 + gi
        ci_name, cb_name = f"_ci{di}", f"_cb{di}"

        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        start_label = f"{fn}_cg{wid}_start"
        step_label = f"{fn}_cg{wid}_step"
        false_label = f"{fn}_cg{wid}_false"
        end_label = f"{fn}_cg{wid}_end"

        # Same walk as a for-in, so the same two operands it refuses: a
        # `char *` has no count word to read at offset 0, and one here exits
        # 1 from the capacity guard instead of walking the text.
        self._refuse_string_iteration("a comprehension iterable",
                                      gen.iterable)
        if M.is_template_list_kind(self._expr_str_kind(gen.iterable)):
            # The same walk reads the count at offset 0 — for the runtime
            # `MojoList` that is the element array's ADDRESS — so the
            # generator would loop over the struct's words. CPython iterates
            # the tuple; this walk has no stride over it, and the for-in's
            # own refusal is the shared text this asks too (arm64's twin
            # carries the same guard).
            raise CodegenError(M.template_list_refusal(
                gen.iterable, "iterated"))
        # Under container context so a BinaryOp `+` iterable means concat —
        # `[x for x in a + b]` walks the concatenation. Bounded to this
        # expression because the context is ambient and a nested comprehension's
        # body is not a container position (`_emit_comprehension`).
        self._container_ctx += 1
        try:
            self._emit_expr(gen.iterable)
        finally:
            self._container_ctx -= 1
        self._store_var(cb_name, Reg.RAX)
        self._emit_mov_imm(Reg.RAX, 0)
        self._store_var(ci_name, Reg.RAX)

        self._loops.append({"start": start_label, "step": step_label,
                            "break": end_label})
        try:
            self.asm.label(start_label)
            self._load_var(cb_name, Reg.R11)
            self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # count
            self._load_var(ci_name, Reg.RAX)
            self.asm.emit(encode_cmp_r64_r64(Reg.RAX, Reg.R10))
            # R8, not R11: R11 holds the blob base, and the element
            # address computed next is relative to it.
            self._emit_setcc_bool(Reg.R8, "setae")
            self._emit_jcc_bool(Reg.R8, COND_NE, false_label)
            self._emit_elem_addr(Reg.R11, Reg.RAX, Reg.RDI,
                                 header=M.BLOB_HEADER_BYTES,
                                 scale=M.walk_shift(
                                     self._is_dict_subscript(gen.iterable)))
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDI, 0))

            # The SHAPE, not the flattened names, for the same reason the
            # for-loop asks for it — arm64's `_emit_compr_gen` reads the same
            # `M.for_target_tree`.
            ttree = M.for_target_tree(gen.target) \
                if isinstance(gen.target, str) else None
            # The SHAPE's leaves, for the same reason the `for` site asks for
            # them: a star leaf keeps its `*`, so a starred comprehension
            # target is refused HERE with the same sentence arm64 gives it.
            leaves = M.for_target_leaves(ttree) if ttree is not None else []
            if not leaves or any(not n.isidentifier() for n in leaves):
                raise CodegenError(
                    f"comprehension target must be a plain name or tuple of "
                    f"plain names (got {gen.target!r})")
            if isinstance(ttree, str):
                self._store_var(ttree, Reg.RAX)
            else:
                self._emit_for_unpack(ttree, Reg.RAX, f"{fn}_cgu{wid}")

            # From here down this generator's target is in scope: the
            # conditions, the element/key, and the recursion into the next
            # generator (whose own ITERABLE is evaluated one level up, which is
            # why the push is here and not at the top of the frame). See the
            # method's docstring.
            self._compr_scopes.append(
                self._vkinds.comprehension_generator_scopes(expr)[gi])
            try:
                for cond in gen.conditions or []:
                    self._emit_truthy_word(cond)
                    self.asm.emit(encode_test_r64_r64(Reg.RAX, Reg.RAX))
                    self._record_cond_branch()
                    self._emit_jcc(COND_E, step_label)

                self._emit_compr_gen(expr, gi + 1, res_offset, is_dict, cap, d0)
            finally:
                self._compr_scopes.pop()

            self.asm.label(step_label)
            self._load_var(ci_name, Reg.RAX)
            self.asm.emit(encode_add_r64_imm8(Reg.RAX, 1))
            self._store_var(ci_name, Reg.RAX)
            self._emit_jmp(start_label)

            self.asm.label(false_label)
            self.asm.label(end_label)
        finally:
            self._loops.pop()

    def _emit_compr_element(self, element, cap: int):
        """RAX = the element's value, and `(base, span)` when it needs a COPY.

        The x86-64 twin of arm64's `_emit_compr_element`, over the same two
        shared decisions (`model.comprehension_element_borrowes_inner_container`
        for the refusal and the frame ledger for the span) and the same
        `container_returned_blob_sites` blocks, so one source decides what is
        copied on both machines rather than two emitters each answering.

        THE element site is reserved ONCE, at the element's own place in the
        source, so a container the element BUILDS is rewritten in place on every
        iteration of the generator — and the append copies the ADDRESS, which is
        the same address every time. Every element of the result is then one
        container holding the LAST iteration's contents:
        `for v in [[x + y for x in [1, 2]] for y in [10, 20, 30]]` answered 93
        where CPython answers 63, on both architectures, with exit 0 and nothing
        on stderr.

        **So the question is not "is the element a container" but "did the
        element reserve anything here"**, and the frame ledger already answers
        it: `_list_cursor` moves only when something was reserved, and a name, an
        arithmetic expression and the generator's own target all reserve nothing.
        That distinction is the language's, not a convenience: `[one for y in
        ys]` is three references to ONE list in CPython too, so aliasing a name's
        container is right and only a container the element BUILDS is the bug.
        """
        if M.comprehension_element_borrowes_inner_container(element):
            raise CodegenError(M.comprehension_element_shared_inner_message(element))
        before = self._list_cursor
        self._emit_expr(element)
        # A container the element BUILDS moved the blob cursor; one a CALL
        # handed back did not, because `container_returned_blob_sites` parks
        # those blocks above the blob region up front. Same per-site aliasing
        # (`[mk(y) for y in ys]` answered 90 where CPython answers 60), so the
        # span is the sum of the two and RAX is the block either way.
        span = self._list_cursor - before
        ret = self._ret_blob_sites.get(id(element))
        if ret is not None:
            span += ret[0]
        if not span:
            return None
        return (self._reserve_blob(span * cap, "a comprehension's own copy of "
                                   "its element"), span)

    def _emit_compr_element_copy(self, base: int, nbytes: int) -> None:
        """RAX = THIS iteration's own copy of the element blob, in slot R10.

        The x86-64 twin of arm64's `_emit_compr_element_copy`. R10 is the result
        blob's count — the index the append is about to write at — so the copy
        lands in the slot the append fills, and the capacity guard that ran
        before this has already answered an out-of-range iteration with
        `exit(1)` rather than with a write one slot past the reservation.

        The copy is over the element's whole RESERVED SPAN, not over its blob
        alone: a nested comprehension also reserves its iterable and a display's
        capacity scan can enlarge its own, so the element's blob is only ever a
        PART of what `span` words. The count word at a blob's head is what every
        reader goes by, so the words past the live elements are never read.

        R10 (count), RDI (the destination address `_emit_elem_addr` already
        built) and RSP are live across this, and R12-R15 are callee-saved and
        hold locals, so the loop's own registers are R8/R9/RCX/RSI/RDX/RAX/R11.
        """
        nwords = nbytes // 8
        self._emit_mov_imm(Reg.R9, nbytes)                # R9 = the span
        self._emit_blob_base(base, Reg.R11)               # R11 = copies base
        self.asm.emit(encode_mov_r64_r64(Reg.RSI, Reg.R11))
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.R10))
        self.asm.emit(encode_imul_r64_r64(Reg.R11, Reg.R9))   # R11 = count*span
        self.asm.emit(encode_add_r64_r64(Reg.R11, Reg.RSI))   # R11 = this slot
        self.asm.emit(encode_mov_r64_r64(Reg.R8, Reg.RAX))    # R8 = the element
        self.asm.emit(encode_mov_r64_imm32(Reg.R9, 0))        # R9 = i = 0
        self._emit_mov_imm(Reg.RCX, nwords)
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        loop = f"{fn}_cecp{wid}"
        self.asm.label(loop)
        self._emit_elem_addr(Reg.R11, Reg.R9, Reg.RSI, header=0, scale=3)
        self._emit_elem_addr(Reg.R8, Reg.R9, Reg.RDX, header=0, scale=3)
        self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.RDX, 0))
        self.asm.emit(encode_mov_rm64_r64(Reg.RSI, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R9, 1))
        self.asm.emit(encode_cmp_r64_r64(Reg.R9, Reg.RCX))
        self._emit_jcc(COND_B, loop)
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))   # RAX = the copy

    def _require_set_comprehension_element(self, el, held) -> None:
        """Twin of the arm64 method: containers refused (unhashable / not a
        word compare), floats and non-literal strings refused, computed
        integer expressions accepted."""
        if M.set_element_is_container(el):
            raise CodegenError(M.set_comprehension_element_refusal(M.spelled(el)))
        if isinstance(el, F.FloatLiteral):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "float"))
        if self._expr_str_kind(el) == "str" \
                and not M.element_word_is_settled(
                    held, el, self._expr_str_kind(el)):
            raise CodegenError(M.set_runtime_element_refusal(M.spelled(el), "str"))

    def _compr_append_elem(self, res_offset: int, cap: int,
                           copies=None, *, distinct: bool = False,
                           text: bool = False) -> None:
        """Append RAX to the list result; exit(1) past the reserved capacity.

        `distinct=True` (a set comprehension) scans the result so far first
        (`_emit_set_contains`) and appends nothing when the word is there; the
        capacity bounds appends, so skipping is always safe.

        `copies` is `_emit_compr_element`'s `(base, span)` for an element that
        reserved a container of its own; `None` for every other caller and for
        every element that reserved nothing, which is what keeps `[one for y in
        ys]` aliasing, as CPython does.

        Registers: R11 the result blob, R10 the count, RDI the element's
        address. RDI rather than R11 because `_emit_elem_addr` builds the
        destination FROM the index first, so the base register has to survive
        that first move — passing the same register for both computes
        base+8*base.

        `copy` is None for every element that is not a fresh blob, and then the
        instructions below are byte for byte the ones this emitted before the
        element region existed — which is the point: a comprehension of integers
        produces exactly the code it always did.
        """
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        if distinct:
            self._emit_blob_base(res_offset, Reg.RDI)
            self.asm.emit(encode_mov_r64_rm64(Reg.R8, Reg.RDI, 0))    # count
            self._emit_set_contains(Reg.RDI, Reg.R8, Reg.RAX, Reg.R9, text)
            self.asm.emit(encode_test_r64_r64(Reg.R9, Reg.R9))
            self._emit_jcc(COND_NE, f"{fn}_cgskip{wid}")
        self._push_slot(Reg.RAX)                     # the element
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # count
        self.asm.emit(encode_cmp_r64_imm32(Reg.R10, cap))
        self._emit_setcc_bool(Reg.R8, "setae")
        oob = f"{fn}_cgoob{wid}"
        ok = f"{fn}_cgok{wid}"
        self._emit_jcc_bool(Reg.R8, COND_NE, oob)
        self._emit_jmp(ok)          # in range: skip the exit
        self.asm.label(oob)
        self._emit_call_exit(1)
        self.asm.label(ok)
        self._emit_elem_addr(Reg.R11, Reg.R10, Reg.RDI)
        self._pop_slot(Reg.RAX)
        if copies is not None:
            self._emit_compr_element_copy(*copies)
        self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.RAX))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))
        if distinct:
            self.asm.label(f"{fn}_cgskip{wid}")

    def _compr_append_pair(self, res_offset: int, cap: int,
                           key_copies=None, val_copies=None) -> None:
        """Append a (key, value) pair to a dict result.

        The caller leaves the KEY in a pushed slot and the VALUE in RAX, so
        the VALUE is pushed here to complete the pair; the pop order below
        unwinds it in the opposite order.

        `key_copies`/`val_copies` are `_emit_compr_element`'s `(base, span)` for
        a key or a value that reserved a container of its own; a dict
        comprehension's key and value are two independent element positions and
        each gets its own region. Both copies are emitted after BOTH pops, so
        each reads the word its own pop just put in RAX.
        """
        self._push_slot(Reg.RAX)                     # VALUE above KEY
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.R11, 0))   # npairs
        self.asm.emit(encode_cmp_r64_imm32(Reg.R10, cap))
        self._emit_setcc_bool(Reg.R8, "setae")
        self._while_counter += 1
        wid = self._while_counter
        fn = self.func_name
        oob = f"{fn}_cpoob{wid}"
        ok = f"{fn}_cpok{wid}"
        self._emit_jcc_bool(Reg.R8, COND_NE, oob)
        self._emit_jmp(ok)          # in range: skip the exit
        self.asm.label(oob)
        self._emit_call_exit(1)
        self.asm.label(ok)
        self._emit_elem_addr(Reg.R11, Reg.R10, Reg.RDI, header=8, scale=4)
        self._pop_slot(Reg.R8)                       # VALUE
        if val_copies is not None:
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
            self._emit_compr_element_copy(*val_copies)
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 8, Reg.RAX))
        else:
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 8, Reg.R8))
        self._pop_slot(Reg.R8)                       # KEY
        if key_copies is not None:
            self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R8))
            self._emit_compr_element_copy(*key_copies)
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.RAX))
        else:
            self.asm.emit(encode_mov_rm64_r64(Reg.RDI, 0, Reg.R8))
        self.asm.emit(encode_add_r64_imm8(Reg.R10, 1))
        self._emit_blob_base(res_offset, Reg.R11)
        self.asm.emit(encode_mov_rm64_r64(Reg.R11, 0, Reg.R10))

    # ── calls ────────────────────────────────────────────────────────

    def _scan_value_kinds(self, fn) -> M.ValueKinds:
        """What every local of `fn` holds, from its source alone.

        The decision is model.ValueKinds' (it has to come out the same on both
        backends); this supplies the hooks that are this backend's: the
        annotation vocabularies from formal.type_vocab, a callee's kind from its
        declared return type or its return statements, the local-slot key
        for a field chain, and — since a field's DECLARED type is a fact about
        the struct rather than about this function — `_declared_kind` below."""
        return self._vkinds_for(fn.name, fn, frozenset())

    def _vkinds_for(self, name, fn, stack) -> M.ValueKinds:
        """A ValueKinds for `fn`, memoized across the whole module.

        `_functions` is fixed for a compile, so the answer for a callee does
        not change between call sites; the `stack` is what stops
        `def a(): return b()` / `def b(): return a()` from recursing forever
        (a cycle is a word, like every other undecidable answer)."""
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
            callee_handed_back=self._callee_handed_back,
            python_source=self.python_source,
            dict_names=DICT_TYPE_NAMES,
            deref_kind=lambda e: M.pointer_deref_kind(
                fn, e, self._structs, self._functions),
            functions=self._functions,
            param_kind=self._param_kinds.for_function(name))
        self._vkinds_cache[name] = vk
        return vk

    def _pointee_kind_for(self, fn):
        """`pointee_kind` bound to `fn`, for `ValueKinds`.

        arm64's hook over the same shared `model.pointee_kind_of`, so the two
        machines cannot disagree about what `p.value()` over a `Pointer[Float64]`
        yields — the kind is what makes `Int(p.value())` an `FCVTZS`/
        `CVTTSD2SI` rather than a bit move, and a disagreement would be one
        machine converting and the other moving.  The tables are BOUND for
        `_declared_kind_for`'s reason: `_vkinds_cache` outlives the function
        that was emitting when the hook was built.
        """
        structs = self._structs
        fdefs = self._functions

        def kind_of_deref(expr):
            return M.pointee_kind_of(fn, expr, structs, fdefs,
                                     int_names=TYPE_NAMES,
                                     string_names=STRING_TYPE_NAMES,
                                     float_names=FLOAT_TYPE_NAMES)
        return kind_of_deref

    def _stored_members(self):
        """`model.members_stored_outside_init` for Python, None for Mojo."""
        if not self.python_source:
            return None
        if self._stored_members_memo is None:
            self._stored_members_memo = M.members_stored_outside_init(
                self._functions.values())
        return self._stored_members_memo

    def _declared_is_dict_for(self, fn_name):
        """`declared_is_dict` bound to the function `fn_name`, for `ValueKinds`.

        arm64's `_declared_is_dict_for` over the same shared function, and the
        same three shapes: a method's receiver is the struct whose field
        `self.<f>` is (`model.method_owner_struct` from the lifted name), a frame
        slot's candidates are `self._frame_candidates`, and `None` is "this path
        cannot say" everywhere else. One reader per architecture is the point —
        a dict-ness answer that differed between them would be a program that
        reads a key on one machine and an element offset on the other.
        """
        owner = M.method_owner_struct(self._structs, fn_name)
        frame_candidates = dict(self._frame_candidates)
        structs = self._structs
        returned = self._image_returns_frame

        return lambda expr: M.frame_slot_field_is_dict(
            M.member_base_structs(expr, owner, frame_candidates, returned)
            if isinstance(expr, F.MemberExpr) else None,
            getattr(expr, "member", None), DICT_TYPE_NAMES, structs)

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
        returned = self._image_returns_frame
        stored = self._stored_members()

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
                cands = M.member_base_structs(expr, owner, frame_candidates,
                                              returned)
                if not cands:
                    return None
                return M.frame_slot_field_kind(
                    cands, expr.member, TYPE_NAMES, STRING_TYPE_NAMES,
                    structs, DTYPE_TYPE_NAMES, FLOAT_TYPE_NAMES) \
                    or M.constructed_scalar_field_kind(
                        cands, expr.member, TYPE_NAMES, STRING_TYPE_NAMES,
                        FLOAT_TYPE_NAMES, stored)
            if isinstance(expr, F.CallExpr) and isinstance(expr.func,
                                                            F.IdentExpr):
                return M.one_word_receiver_kind(
                    structs.get(expr.func.name), TYPE_NAMES,
                    STRING_TYPE_NAMES, structs, DTYPE_TYPE_NAMES,
                    FLOAT_TYPE_NAMES)
            return None

        return kind_of_slot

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
            # No framed gate (arm64's twin carries the same removal and
            # the same reason): a one-word METHOD receiver is answered
            # by `_declared_kind_for` from the declaration, but a plain
            # LOCAL bound to a one-word construction has no declaration
            # answer -- its construction argument, unanimity-enforced
            # upstream in `_constructed_field_kind`, is the evidence.
            if M.struct_field_written_outside_init(st, field):
                return None
            return M.struct_ctor_field_value(st, call, field, structs)

        return ctor_field_value

    def _optional_receiver_annotation(self, expr):
        """The `Optional[...]` annotation a method RECEIVER is declared with.

        arm64's `_optional_receiver_annotation`, word for word and for the same
        reasons: the word an `Optional` is empty at is a fact about the payload
        TYPE and nothing about the value says which type it is, so this reads
        the DECLARATION (a receiver field, a parameter's annotation, a local's
        own `var`, a frame slot's field). The two copies have to agree because
        the representation is shared and the wrong answer is a silent one: an
        x86-64 that read `Optional[Bool]`'s niche as an arm64 that read
        `Optional[Int]`'s would compile, run, and disagree about whether the
        value was empty.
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

        arm64's `_emit_optional_unwrap` lowered, from the SAME representation
        (`formal/model.py`'s `optional_none_word`), and the shape here is a
        BRANCH rather than arm64's CSEL because this backend already has the
        branch-and-label machinery `_emit_ternary` uses and a branch does not
        evaluate the default when the value is present. That is a difference of
        instruction, not of meaning: `or_else`'s default is an argument, so both
        forms agree with the source.

        The niche goes through `_emit_mov_imm` because it is not always a small
        constant — `Optional[Int32]`'s empty word is `1 << 32`, which is past
        `cmp`'s imm32 field, and a `cmp` truncated to 32 bits would compare a
        different word from the one the value carries.
        """
        recv = e.func.obj
        if how == M.OPTIONAL_UNWRAP_PAYLOAD:
            if e.args or e.kwargs:
                raise CodegenError(
                    f"{_dotted(e.func)}() takes no argument on the formal "
                    f"x86-64 path (got {len(e.args) + len(e.kwargs)})")
            self._emit_expr(recv)
            return
        if len(e.args) != 1 or e.kwargs:
            raise CodegenError(
                f"{_dotted(e.func)}() takes exactly one argument on the formal "
                f"x86-64 path — the default (got {len(e.args) + len(e.kwargs)})")
        self._if_counter += 1
        some_label = f"{self.func_name}_opt{self._if_counter}_some"
        self._emit_expr(recv)
        self.asm.emit(encode_mov_r64_r64(Reg.R10, Reg.RAX))
        self._emit_mov_imm(Reg.R11, niche)
        self.asm.emit(encode_cmp_r64_r64(Reg.R10, Reg.R11))
        self._emit_jcc(COND_NE, some_label)
        self._emit_expr(e.args[0])
        self.asm.label(some_label)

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
        with the arm64 emitter: a bare name (`from mod import f`) is answered by
        the flat map; a bare name bound by an IMPORT ALIAS (`from mod import f
        as g`) is answered by the export table of the module it came from,
        because the flat map is keyed by the DEFINING name and `g` misses it
        (see `_aliased_export`); and a dotted one (`import mod`, spelled
        `mod.f`) only by the library built for that module or by what that
        module forwards, so `mod.f` can never bind some other library's `f`.
        A name that cannot be bound — a bare alias whose module publishes
        neither name, or a dotted name whose module IS linked but does not
        publish it — is refused here, naming both halves, rather than emitted
        as a BL against a symbol nothing defines.

        Then `model.target_libc_symbol`, which is the OTHER half of what the
        emitted symbol has to be right about and is the whole of this
        backend's own answer: a name no module answers for is the C library's
        own, and on x86_64 several of those names bind a different function than
        they do on arm64 — `readdir` is the 32-bit-inode `readdir(3)` here and
        the 64-bit-inode one is `readdir$INODE64`, so binding the bare name
        loads an image that runs and returns `cc.txt` where CPython returns
        `ccc.txt`. The `sym == name` guard is what keeps a LINKED MODULE's export
        out of a rewrite meant for the C library's spellings: a module's
        mangled symbol carries its module name and a hash
        (`formal.build._abi_symbol`), so it can never equal the bare C name.

        The module is identified by `model.dylib_export_module`, which knows
        that a manifest keys a package submodule by its ABI prefix
        (`os.path` → `os_path`) — which is what makes `os.path.join(...)`, the
        spelling 532 measured call sites in this tree are written with, resolve
        at all — and which is why the same call answers an alias whose module
        was spelled RELATIVELY (`._syscalls` is filed as `__syscalls`).
        """
        sym = M.dylib_extern_symbol(name, self._dylib_syms,
                                    self._dylib_by_name,
                                    self._dylib_by_module,
                                    self._dylib_forwarded,
                                    self._import_aliases)
        if sym == name:
            sym = M.target_libc_symbol(sym, "x86_64", self._target_fmt)
        return sym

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
            reads the flat `{defining name: entry}` table and a call site spells
            the local name, which is exactly the lookup that misses;
          * and an UNBOUND EXTERN is NOT in this set at all. `memcmp(a, b, n)
            == 0` is in every `os` function on this path and is correct on
            every one of them; `getenv(name) == 0` is a NULL check. A C
            library function has no Mojo return annotation to be missing.
        """
        fn = self._functions.get(name)
        if fn is not None:
            return getattr(fn, "return_type", None) is None
        entry = M.dylib_callee_export(self._dylib_by_name,
                                      self._dylib_by_module,
                                      self._dylib_forwarded,
                                      self._import_aliases, name)
        if entry is None:
            return False
        return M.signature_return_type(
            entry.get("signature") or "").strip() == "void"

    def _callee_is_dict(self, name, stack):
        """Whether a call to this unit's function `name` produces a DICT, or
        None when the source does not say.

        `_callee_kind`'s evidence read on the other axis, and arm64's twin. A
        dict and a list are one word pointing at a blob with the same 8-byte
        count header on this path, so `return_kind` says "a blob" for both and
        `d["a"]` on the result of either took the SEQUENCE subscript — a load
        at the key's interned address, and an exit 1 from a green build. The
        declared return type says it outright (`-> Dict[String, Int]`), and a
        callee that annotates nothing says it by unanimous agreement over its
        return statements (`def mk(): … return d`).
        """
        fn = self._functions.get(name)
        if fn is None:
            return M.imported_callee_is_dict(M.callee_declaration(
                {}, self._dylib_by_name, self._dylib_by_module,
                self._dylib_forwarded, self._import_aliases,
                self._extern_decls, name), DICT_TYPE_NAMES)
        if name in stack or len(stack) >= 3:
            return None
        if M.declared_type_is_dict(getattr(fn, "return_type", None),
                                   DICT_TYPE_NAMES):
            return True
        return self._vkinds_for(name, fn, stack).return_is_dict

    def _callee_returns_value(self, name):
        fn = self._functions.get(name)
        if fn is None:
            return True
        if self._returnless is None:
            self._returnless = M.returnless_function_names(
                self._functions.values())
        return name not in self._returnless

    def _callee_returns_none(self, name):
        """Whether EVERY path out of the local function `name` answers `None`.

        arm64's `_callee_returns_none`, over the same shared reader for the same
        reason `_callee_returns_value` is: a construct rendered on one machine
        and read as a word on the other is the divergence these two backends
        exist not to have. `model.function_returns_none_resolver` is the whole
        of the transitive half — `def h(a): return g(a)` with a return-less `g`
        is `None` one hop out — and it is built once over `self._functions`,
        which is fixed for a compile.
        """
        if self._returns_none is None:
            self._returns_none = M.function_returns_none_resolver(
                self._functions)
        return self._returns_none(name) or self._imported_answers(name)[1]

    def _imported_answers(self, name) -> tuple:
        """`model.imported_callee_answers` of a function of another unit."""
        if name in self._functions:
            return False, False, False
        return M.imported_callee_answers(self._callee_decl(name),
                                         BOOL_TYPE_NAMES)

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

    def _callee_handed_back(self, name):
        """`model.handed_back_arguments` of an undeclared local function."""
        if name not in self._handed_back:
            fn = self._functions.get(name)
            self._handed_back[name] = (
                None if fn is None or getattr(fn, "return_type", None)
                else M.handed_back_arguments(fn, self._functions.get))
        return self._handed_back[name]

    def _callee_kind(self, name, stack):
        """What a call to the local function `name` produces, or None."""
        fn = self._functions.get(name)
        if fn is not None and fn.return_type in FLOAT_TYPE_NAMES:
            return M.FLOAT_KIND              # at any depth, as declared
        if fn is None or name in stack or len(stack) >= 3:
            if fn is not None:
                return M.INT_KIND
            # Not a function of this unit: it is a linked module's export, and
            # the manifest entry says what it returns. Without this the result
            # was unclassified, and `print(mod.name())` formatted a `char *` as
            # an integer — the pointer's own value.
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

    def _callee_is_bool(self, name, stack):
        """Whether a call to this unit's function `name` produces a BOOL.

        `_callee_is_dict`'s twin on the bool axis, and it is the same method for
        the same reason: a `Bool` result is `INT_KIND` here (a word holding 0 or
        1), so the KIND cannot say it, and what is observable about it is that
        CPython prints `True`/`False` where `is_number_kind` says `%lld` — so
        `b = flag(); print(b)` printed `1` where CPython prints `True`, on both
        architectures.

        The DECLARED return type decides when there is one. Without one, the
        RETURN STATEMENTS do (`ValueKinds.return_is_bool`): `def small(n):
        return n < 10` returns a bool, and `print(small(3))` printed `1`.

        The stack is `_callee_kind`'s, for the reason `_callee_is_dict`'s is: a
        `def a(): return b()` / `def b(): return a()` cycle must stop rather
        than recurse.
        """
        fn = self._functions.get(name)
        if fn is None:
            return self._imported_answers(name)[0] or None
        if name in stack or len(stack) >= 3:
            return None
        ann = getattr(fn, "return_type", None)
        if ann:
            return M.annotation_is_bool(ann, BOOL_TYPE_NAMES) or None
        return self._vkinds_for(name, fn, stack).return_is_bool or None

    def _scan_list_caps(self, fn, vkinds: M.ValueKinds):
        """({ListExpr node: slots}, {name: slots}) for `fn`'s appendable lists.

        A list blob is `[count][elem0]…` carved out of the frame, so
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
        `_emit_list` allocates and has only the literal NODE (an expression
        carries no name); `_emit_list_append` stores and has only the
        receiver's NAME. Both are computed from one pass so they cannot
        disagree. A name bound to more than one literal takes the smallest of
        their capacities, so the bound holds whichever blob is live."""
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
        # A list the function appends to must also BE a list: if the name is
        # bound to something else anywhere, the capacity would be a promise
        # about the wrong blob, so the entry is dropped and the append site
        # refuses instead. The alias-aware reservation itself is shared with
        # arm64 in the model so both backends agree on it.
        return M.list_append_capacities(
            fn, appends, lambda name: M.is_list_kind(vkinds.name_kind(name)))

    def _note_global_kinds(self, fn) -> None:
        """Mark the module globals `fn` mentions, from their SLOTS.

        The counterpart of `_note_binding` for a name this function does not
        bind, and the x86-64 twin of arm64's copy of this method — same
        `model` predicates, so the two architectures cannot disagree about what
        a module global holds. See that copy for what goes wrong without it (a
        dict global's `D["a"]` emitted as a sequence subscript, so the key's
        interned address became an element offset and the image exited 1)."""
        for node in M.iter_nodes(getattr(fn, "body", None) or []):
            if not isinstance(node, F.IdentExpr):
                continue
            if M.global_slot_is_dict(node.name):
                self._dict_vars.add(node.name)
            elif M.global_slot_is_string(node.name):
                self._string_vars.add(node.name)

    def _note_binding(self, name: str, value) -> None:
        """Record that `name` now holds a string address (or stop saying so).

        A subscript on a string address is a byte load rather than a list
        index, and nothing else in the value distinguishes the two, so the
        binding has to be tracked at each store. An assignment of anything
        else clears the mark."""
        # A dict is checked FIRST: it is a pair-blob too, but its subscript is
        # a key lookup, so it must not be recorded as a plain blob (which
        # would make `d[k]` take the index path and read the key as data).
        #
        # The descriptor mark is separate and not mutually exclusive: a
        # descriptor IS an int, so a name bound to one is correctly an int too,
        # but it must not be handed to `write(2)`/`close(2)` as an arbitrary
        # number. See model.VALUE_METHOD_RECEIVERS.
        if M.is_open_call(value):
            self._fd_vars.add(name)
        elif isinstance(value, F.IdentExpr) and value.name in self._fd_vars:
            self._fd_vars.add(name)          # an alias keeps it: `g = f`
        else:
            self._fd_vars.discard(name)
        # The CONVERSION mark, beside the descriptor one and for the same
        # reason, and arm64's twin: a name bound to a `.conversion` read
        # holds its `char *` text, which classifies as a string — but the
        # None-sensitive questions must refuse for it as they refuse for
        # the direct read, and nothing else in the word says where the
        # text came from. An alias of a marked name keeps the mark;
        # anything else clears it.
        if self._is_template_conversion_read(value):
            self._conversion_vars.add(name)
        elif isinstance(value, F.IdentExpr) \
                and value.name in self._conversion_vars:
            self._conversion_vars.add(name)
        else:
            self._conversion_vars.discard(name)
        # The PART mark, cleared by every ordinary binding: a name rebound
        # here is no longer a Template part variable, whatever bound it
        # before (`part = 5` after `for part in t` prints the integer 5, not
        # a runtime word spelling). The for-in walk SETS the mark directly —
        # a loop target never reaches `_note_binding` — and clears it for the
        # same reason when the new iterable is not a Template. arm64's twin
        # carries the same rule.
        self._template_part_vars.discard(name)
        if M.is_dict_expr(value) or (
                isinstance(value, F.IdentExpr)
                and value.name in self._dict_vars):
            self._dict_vars.add(name)
        elif isinstance(value, F.CallExpr) and self._callee_is_dict(
                M.subscript_callee_name(value) or M._flat_callee(value),
                frozenset()):
            # `d = mk()` where `mk` returns a dict. arm64's twin, and the same
            # consequence when it is missing: the binding holds no literal, so
            # every later arm fell through and cleared `_dict_vars`, and
            # `d["a"]` was emitted as a load at the key's interned ADDRESS.
            # Measured on both architectures. See
            # “FORMAL_container_from_a_call_has_no_shape_so_a_string_subscript_faults”.
            self._dict_vars.add(name)
        elif self._is_container_expr(value) or (
                isinstance(value, F.IdentExpr)
                and value.name in self._blob_vars):
            self._blob_vars.add(name)
            self._blob_var_est[name] = self._blob_est(value, exact=True)
        elif isinstance(value, F.StringLiteral) or (
                isinstance(value, F.IdentExpr)
                and M.string_operand_is_string(self._expr_str_kind(value))):
            # `value.name in self._string_vars` OR a `comptime` binding whose
            # folded value is the text: `var t = OS` binds exactly the `char *`
            # `t = s` binds, and asking `_expr_str_kind` rather than
            # re-deriving the test here is what keeps the two paths from
            # disagreeing about the same read.
            self._string_vars.add(name)
            # NOT recorded in `_comptime_vals` (see the arm64 twin): a string
            # VARIABLE is mutable, that table is for `comptime` constants, and
            # `_check_comptime_target` refuses any later store to a name in it.
        elif isinstance(value, F.CallExpr) and M.string_method_yields_string(
                value, M.string_operand_is_string(self._expr_str_kind(
                    value.func.obj if isinstance(value.func, F.MemberExpr)
                    else None))):
            # A lowered string method that yields a string: `m = s.lstrip()`
            # binds a `char *` exactly as `m = s` does. Without this the name
            # fell through to the clearing `else` below, and the consequence
            # was not a refusal — it was a WRONG ANSWER, because the things
            # that consult `_string_vars` (a string `==`, and `print`) then
            # treated the pointer as a number. `"  hi".lstrip() == "hi"`
            # compared a pointer against an integer and said False.
            self._string_vars.add(name)
        elif isinstance(value, F.CallExpr) \
                and isinstance(value.func, F.IdentExpr) \
                and value.func.name in ("str", "repr", "String") \
                and len(value.args) == 1 and not value.kwargs \
                and self._expr_str_kind(value.args[0]) in (
                    M.TEMPLATE_KIND, M.FLOAT_KIND):
            # arm64's twin arm: `s = str(t)` / `s = str(x)` over a float binds
            # the repr helper's fresh
            # `char *` as a string name, mirroring the `_emit_call`
            # intercept that lowers the call.
            self._string_vars.add(name)
        else:
            self._string_vars.discard(name)
            self._dict_vars.discard(name)
            self._blob_vars.discard(name)
            self._blob_var_est.pop(name, None)
        # SET-NESS is its OWN block rather than a fourth arm of the chain above,
        # because it is not one of the mutually exclusive kinds: a set lowers as
        # a list here (`model.is_set_expr`'s docstring says why), so
        # `_blob_vars` holds a set and a list alike and this is the only record
        # of which one a name is.  arm64's twin carries the same table and the
        # same reader — `model.container_union_refusal` — so the two
        # architectures cannot disagree about whether `a | b` is a union.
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
        # And RANGE-NESS.  A range materialises as a [count][ints] blob like a
        # list of ints, so only this table distinguishes `r = range(3)` from a
        # mutable list; `del` on a range is a TypeError in CPython.
        if self._expr_is_range_like(value):
            self._range_vars.add(name)
        else:
            self._range_vars.discard(name)

    def _seed_set_like_params(self, fn) -> None:
        """Mark params that call sites pass a set to as set-like.

        A parameter has no binding in the body, so `_note_binding` never marks
        it; but when a visible call site passes a set literal / set
        comprehension for a position, the parameter is a set.  Conservative:
        any clearly-non-set container arg at that position opts out.
        """
        params = list(getattr(fn, "params", None) or [])
        if not params:
            return
        fn_name = getattr(fn, "name", None)
        if not fn_name:
            return
        candidates = {}
        for i, p in enumerate(params):
            name = p[0] if isinstance(p, tuple) else getattr(p, "name", p)
            if isinstance(name, str) and name not in self._set_vars:
                candidates[i] = name
        if not candidates:
            return
        saw = {i: False for i in candidates}
        bad = set()
        for other in (self._functions or {}).values():
            for node in M.iter_nodes(getattr(other, "body", None) or []):
                if not isinstance(node, F.CallExpr):
                    continue
                func = node.func
                if isinstance(func, F.IdentExpr):
                    callee = func.name
                else:
                    continue
                if callee != fn_name:
                    continue
                for i, name in list(candidates.items()):
                    if i in bad or i >= len(node.args):
                        continue
                    arg = node.args[i]
                    if M.is_set_expr(arg):
                        saw[i] = True
                    elif isinstance(arg, (F.ListExpr, F.TupleExpr, F.DictExpr)):
                        bad.add(i)
                    elif isinstance(arg, F.Comprehension) and getattr(arg, "kind", "list") != "set":
                        bad.add(i)
        for i, name in candidates.items():
            if saw[i] and i not in bad:
                self._set_vars.add(name)

    def _set_like_param_fallback(self, e) -> bool:
        """Conservative fallback: a list-kind param with no local list/tuple
        binding may be a set passed from another module (cross-module call
        sites are not visible to `_seed_set_like_params`)."""
        if not isinstance(e, F.IdentExpr):
            return False
        fn = self._cur_fn
        if fn is None:
            return False
        params = {p[0] if isinstance(p, tuple) else getattr(p, "name", p)
                  for p in getattr(fn, "params", [])}
        if e.name not in params:
            return False
        if e.name in self._tuple_vars:
            return False
        if not M.is_list_kind(self._vkinds.name_kind(e.name)):
            return False
        for node in M.iter_nodes(getattr(fn, "body", None) or []):
            if isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
                tgt = getattr(node, "target", None)
                if isinstance(tgt, F.IdentExpr) and tgt.name == e.name:
                    val = getattr(node, "value", None)
                    if isinstance(val, (F.ListExpr, F.TupleExpr)):
                        return False
        return True

    def _expr_is_set_like(self, e) -> bool:
        """True when `e` is a set literal, a set comprehension, or a NAME this
        function has bound to one.

        The flow-sensitive half of `model.is_set_expr`, beside `_dict_vars` and
        for the reason `_note_binding`'s docstring gives for that one: a name
        gets its kind from the assignment it is bound by, and the assignment is
        not at the use.  `_blob_vars` cannot answer it — a set and a list are
        the same blob on this path, which is exactly why `|` needs this and `+`
        does not.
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
            # `c = a & b` must make `c` a set for `c - d` to be recognised —
            # this backend then refuses that pair by name.
            return (self._expr_is_set_like(e.left)
                    or self._expr_is_set_like(e.right))
        if isinstance(e, F.BinaryOp) and e.op in M.SET_ALGEBRA_OPS:
            # `&`, `^` and `-` leave a SET only when BOTH sides are sets:
            # `s & [1]` is a CPython `TypeError`, so it is left for the refusal
            # the operator gate already owns rather than marked set-like here.
            return (self._expr_is_set_like(e.left)
                    and self._expr_is_set_like(e.right))
        return False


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

    def _expr_is_range_like(self, e) -> bool:
        """True when `e` is a range() call or a NAME this function has bound
        to one.

        The flow-sensitive half of `model.is_range_expr`, beside
        `_tuple_vars`: a range materialises as a [count][ints] blob like a
        list of ints, so only this table distinguishes `r = range(3)` from a
        mutable list.  `del` on a range is a TypeError in CPython.
        """
        if M.is_range_expr(e):
            return True
        if isinstance(e, F.IdentExpr):
            return e.name in self._range_vars
        return False

    def _refuse_tuple_store(self, target) -> None:
        """Raise when `target`'s base is a TUPLE — a write CPython forbids.

        The emitter half of `model.container_store_refusal`, which holds the
        message and the measurement; asked from this one site on both
        architectures so a subscript store gets the same answer from each.  A
        dict subscript is not a tuple and is not refused, which is why this is
        asked before the dict/sequence split rather than inside the sequence arm
        — the question is about the BASE, and the base is what carries the kind.
        """
        base = getattr(target, "obj", None)
        reason = M.container_store_refusal(
            M.spelled(base), self._expr_is_tuple_like(base),
            M.spelled(getattr(target, "index", None)))
        if reason is not None:
            raise CodegenError(reason)

    def _is_container_expr(self, e) -> bool:
        """True when `e` is known to lower to a blob pointer rather than an
        integer — the test that decides whether `+` concatenates."""
        if M.is_noted_container(e):
            return True
        if isinstance(e, (F.ListExpr, F.TupleExpr, F.SetExpr, F.DictExpr,
                          F.Comprehension, F.SliceExpr)):
            return True
        if isinstance(e, F.CallExpr) and isinstance(e.func, F.IdentExpr):
            return e.func.name in ("range", "list", "sorted", "set",
                                   "reversed")
        if isinstance(e, F.BinaryOp) and e.op in ("+", "|", "*", "or", "and"):
            return (self._is_container_expr(e.left)
                    or self._is_container_expr(e.right))
        if isinstance(e, F.IdentExpr):
            return e.name in self._blob_vars
        return False

    def _receiver_argument(self, e, name):
        """Which of this call's arguments is a by-reference RECEIVER, or None.

        arm64's `_receiver_argument`, and the same shared readers, so the two
        architectures cannot disagree about one call: `model.declared_receiver_writeback`
        over the callee's own DECLARATION (which covers a callee this image did
        not compile, via `formal/imports.py`'s `external_declarations`),
        `model.statement_call_ids` for the position, and
        `model.declared_returns_a_value` for whether there is a value to put in
        it. A generic method's comptime parameters are leading arguments, so the
        receiver is not always slot 0.
        """
        recv = M.declared_receiver_writeback(self._callee_decl(name))
        if recv is None:
            return None
        decl = self._callee_decl(name)
        if id(e) not in self._statement_calls \
                and not M.declared_returns_a_value(decl):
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

        arm64's `_address_taken_for`, same reader and same reason: the build
        pass runs before the imports resolve, so the cross-module hand-offs have
        no declaration to ask there and are added here from
        `self._extern_decls`. Published back onto `f._address_taken` because
        `var_register_map` reads that attribute for the same allocation.
        """
        names = list(getattr(f, "_address_taken", ()) or ())
        seen = set(names)
        for node in M.iter_nodes(getattr(f, "body", None)):
            if not isinstance(node, F.CallExpr) or not node.args:
                continue
            callee = _callee_symbol(node.func)
            if callee is None:
                continue
            idx = self._receiver_argument(node, callee)
            if idx is None:
                continue
            recv = node.args[idx]
            if isinstance(recv, F.IdentExpr) and recv.name not in seen:
                seen.add(recv.name)
                names.append(recv.name)
        f._address_taken = tuple(names)
        return f._address_taken

    def _emit_receiver_argument(self, recv, name) -> None:
        """RAX = the ADDRESS of the local `recv`, for a by-reference receiver.

        `lea` off the frame pointer, which is what makes the local's home BE the
        storage the callee writes through: `_allocation_split` removed the name
        from the register-eligible half for exactly this. A local with no spill
        slot has no address to hand over, and passing its VALUE would be the old
        defect under a new name — so it is refused rather than emitted.
        """
        if not isinstance(recv, F.IdentExpr) or recv.name not in self._var_spills:
            raise CodegenError(M.receiver_address_refusal(
                name, recv.name if isinstance(recv, F.IdentExpr)
                else type(recv).__name__))
        self.asm.emit(encode_lea_r64_rm64(Reg.RAX, Reg.RBP,
                                          self._spill_off(recv.name)))

    def _emit_call(self, e: F.CallExpr) -> None:
        # `external_call["sym", RetType](args…)` — a direct call to the C symbol
        # the bracket names, with `RetType` marshalling the result.  arm64's
        # twin, and the same two decisions from the same two shared functions in
        # `M`, so the architectures cannot disagree about what the bracket means
        # or about which shape of it is not lowerable.  Intercepted BEFORE
        # `_callee_symbol` because this backend's reader has no branch for a
        # bracketed callee at all and would refuse the whole construct.
        ext_return = None
        is_extern_call = M.is_external_call_template(e.func)
        # `debug_assert` — a builtin of the LANGUAGE, intercepted before
        # `_callee_symbol` for arm64's reason: it is not a symbol on this link
        # line, and left to the extern path it became a `BL debug_assert` that
        # nothing defines. BEFORE `_callee_symbol` and not beside the `print`
        # arm because THIS backend's reader has no `SubscriptExpr` arm at all,
        # so the bracketed spelling would reach the `name is None` refusal
        # below and never reach an arm placed after it — which is exactly the
        # two-architectures-one-construct split the comment above complains
        # about. One shared predicate, two arms.
        if not is_extern_call and M.debug_assert_is_call(e):
            self._emit_debug_assert(e)
            return
        if not is_extern_call and M.unsafe_dangling_is_call(e):
            # The x86-64 twin of arm64's: `Pointer.unsafe_dangling()` is
            # the well-aligned dangling word 0 by contract
            # (`model.unsafe_dangling_is_call`), not a call.
            self.asm.emit(encode_mov_r64_imm32(Reg.RAX, 0))
            return
        if is_extern_call:
            symbol, ext_return, why = M.external_call_spec(e.func)
            if why is not None:
                raise CodegenError(M.external_call_refusal(
                    M.external_call_spelling(e.func), why))
            name = symbol
        else:
            name = _callee_symbol(e.func)
        if name is None:
            # A SUBSCRIPT callee, `List[Int]()`. arm64's `_callee_symbol` has
            # carried a `SubscriptExpr` arm for a long time and this copy has
            # not, so a bracketed call target reaches the refusal below on this
            # architecture alone — a pre-existing x86-64 gap, listed in
            # `FORMAL_wide_receiver_by_reference.md` (deleted; fixed) §5.1 among the
            # architecture gaps, and NOT closed here: closing it means teaching
            # this backend a comptime-specialization call convention it does not
            # have, which is a change of far more than this construct.
            #
            # What IS closed here is the one bracketed callee this path can
            # answer, and it is closed by asking the SAME shared predicates
            # arm64 asks rather than by copying its decision: the base name
            # (`model.subscript_callee_name`) and whether this construction
            # lowers (`model.blob_constructor_lowering`, which covers the
            # zero-operand form and a `capacity=` reservation and refuses
            # everything else). So the two architectures reach the same answer
            # for `List[Int]()` and for `List[Int](capacity=n)` by the same
            # rule, and the residual gap stays a gap instead of becoming a
            # third private copy of the flattening.
            base = M.subscript_callee_name(e)
            lowering = (M.blob_constructor_lowering(base, e.args, e.kwargs)
                        if base is not None else None)
            if lowering is not None:
                self._emit_empty_blob(
                    count=lowering.elem_count,
                    stride=M.blob_ctor_elem_stride(base),
                    what=f"a {base} of {lowering.elem_count} element(s)",
                    node=e)
                return
            if base is not None and M.empty_blob_constructor(base):
                operands = list(e.args) + [v for _n, v in (e.kwargs or [])]
                raise CodegenError(
                    M.blob_constructor_with_operands_refusal(
                        base, len(operands)))
            # …and a BRACKETED callee this unit does not compile, asked about
            # by the ONE shared reader arm64 asks too, so the two
            # architectures cannot give different answers about one construct —
            # measured, arm64 named the specialization while x86-64 said "got
            # SubscriptExpr", which is a symptom naming an AST node the author
            # never wrote.
            #
            # AFTER the empty-blob constructor above, because that is the one
            # bracketed callee this path CAN answer, and reusing `base` rather
            # than re-deriving `e.func.obj.name` so there is one recogniser of
            # the shape in this file and not two. Scoped to a base name with no
            # declaration in hand, because a LOCAL generic's specialization is a
            # different question and this backend still answers that one where it
            # always has — the residual gap the comment above declines to close.
            if base is not None and base not in self._functions:
                raise CodegenError(M.specialization_call_refusal(base))
            # NO local `import fire_compiler as F` here: `F` is imported at
            # module scope, and a function-local binding makes `F` local for
            # the WHOLE function, so every earlier `F.MemberExpr` / `F.IdentExpr`
            # check in this one raised `UnboundLocalError: cannot access local
            # variable 'F'` — which took down `formal-link-accounting`'s
            # `raise builds on x86_64` / `return builds on x86_64` checks (and
            # every other x86-64 codegen path through this arm).
            if isinstance(e.func, F.DottedLiteral):
                raise CodegenError(
                    f"unsupported call target on the formal x86-64 path: "
                    f"dot-relative enum variant '{e.func.path}' used as a "
                    f"constructor requires type context to resolve. Use the "
                    f"fully qualified name (e.g., EnumName.{e.func.path}) or "
                    f"a type annotation.")
            raise CodegenError(
                "unsupported call target on the formal x86-64 path "
                f"(got {type(e.func).__name__})")
        # A CALLEE THIS FUNCTION BINDS — arm64's rule, its reason and its
        # message, from the one shared pair (`model.callee_is_a_bound_value` /
        # `model.callee_value_refusal`).  `func(i)` where `func` arrived as a
        # parameter is a call through a VALUE, and "a name this unit does not
        # compile" cannot tell it from a C symbol, so the extern path emitted a
        # call against a symbol spelled `func` and the bind audit reported a
        # missing symbol instead of the construct that is missing.
        #
        # IT LOWERS NOW, on arm64's terms and beside the BUILTIN intercepts on
        # purpose: a parameter or local spelled `len` or `print` is the
        # function the source wrote, and `M.emitter_lowers` asks about the NAME
        # alone, so deciding this after those arms would compile somebody
        # else's function.  `is_extern` is FALSE for a call through a word,
        # which is what keeps every arm below — all of them about calling a C
        # symbol — out of it; the argument loop, the SysV split and the call
        # itself are the same code either way, and the call is `CALL r64`
        # through R11 instead of `CALL rel32` through a label.
        through_value = (not is_extern_call and name not in self._functions
                         and (M.callee_is_a_bound_value(self._cur_fn, name)
                              or M.callee_is_a_module_slot_function(
                                  name, self._functions)))
        # …and the name has to be a BARE one. `_callee_symbol` flattens a
        # subscript callee to its base, so `a.b[3](x)` arrives here as `a.b`
        # and `a[i](x)` as `a`; only the first of those is a name the function
        # binds as a callable, and `comptime.specialization_name` is the one
        # recogniser of the bare spelling.
        through_value = through_value and (
            e.func.name == name if isinstance(e.func, F.IdentExpr)
            else comptime_eval.specialization_name(e.func) == name)
        if through_value:
            ann = M.param_annotation(self._cur_fn, name)
            if e.kwargs:
                raise CodegenError(M.value_call_keyword_refusal(
                    M.member_chain_text(e.func), "a keyword argument in"))
            if not M.value_callee_can_hold_a_function(ann):
                raise CodegenError(M.callee_value_refusal(
                    name, self._cur_fn, M.member_chain_text(e.func), ann))
            # The FLOW half of the same decision arm64 asks here, from the same
            # two shared readers, because this function's own statements saying
            # `f` is an integer or a container is not something
            # `value_callee_can_hold_a_function`'s DECLARATION can see. The
            # two architectures must refuse the same call with the same words,
            # so both spell it through `model.not_a_code_address_refusal`.
            holds = M.callee_word_is_not_an_address(
                self._cur_fn, name, self._vkinds)
            if holds is not None:
                raise CodegenError(M.not_a_code_address_refusal(
                    M.receiver_shape_text(e.func), holds,
                    where=self._cur_fn.name))
            if isinstance(e.func, F.SubscriptExpr):
                # A bracketed callee through a value: a specialization, or an
                # index into a container. Only the parameter's declared type
                # can say — see `model.value_call_bracket_reading`.
                if M.value_call_bracket_reading(self._cur_fn, name, ann) \
                        != "specialization":
                    raise CodegenError(M.value_bracket_reading_refusal(
                        name, self._cur_fn, ann))
        # `external_call["sym", T]` names a C SYMBOL, and `std/os/env.mojo`
        # defines Mojo functions called `getenv`/`setenv`/`unsetenv` over the
        # same three C symbols — so a bare name would branch to the module's OWN
        # `getenv`, read an `Int` where it asked for a `char *`, and fault.
        # arm64's comment says the whole of this; the rule is the language's,
        # not one architecture's.
        if not is_extern_call and name == "range":
            # A range() used as a VALUE rather than as a for-loop iterable:
            # materialize it as a list blob, which is what makes
            # `[i for i in range(n)]` and `for i in list(range(n))` work.
            self._emit_range_list(list(e.args))
            return
        # …and the other two, read out of `model.EMITTER_BUILTINS` rather than
        # spelled here: see arm64's chain for why, and `range` above is already
        # spelled rather than dispatched because its emitter takes the args
        # list. `M` is the model import under the same name as on arm64 — the
        # two files are the same function in two architectures, and a dispatch
        # that can only be read on one of them is a dispatch that will drift.
        # `str(<integer literal>)` / `repr(<integer literal>)` folds in
        # `_emit_text_conversion_literal`; every other shape declines there
        # and is refused downstream for the run-time value it is.
        if not is_extern_call and name in ("str", "repr") \
                and self._emit_text_conversion_literal(e):
            return
        # A NAME THIS UNIT DEFINES WINS OVER THE BUILTIN TABLE. `self._functions`
        # is every function this image compiles, and `formal/examples/sum.mojo`
        # is a real program whose `def sum(n)` recurses — the arm below refused
        # its own `sum(n - 1)` as "a fold over a sequence" and the corpus
        # example stopped building. `not_lowered_builtin_refusal` has always
        # subtracted the unit's own definitions (`compiled`); the emitters did
        # not, so the pre-pass and the backend disagreed about which names are
        # builtins. `len`/`print`/`str`/`repr` are covered by the same guard for
        # the same reason: a `def len` is this unit's own function.
        if (not is_extern_call and M.emitter_lowers(name)
                and not through_value
                and name not in self._functions):
            if name == "len":
                self._emit_len(e)
                return
            if name == "print":
                self._emit_print(e)
                return
            # `str` is deliberately NOT lowered here (as on arm64): the lowering
            # this arm used to call copied an integer into a stack buffer and
            # returned its address after releasing the buffer, or passed the
            # integer through as a pointer, so `printf("[%s]", str(n))` built and
            # died of SIGSEGV. `str(...)` goes to the type-constructor path, whose
            # shared `model.string_conversion_refusal` refuses it on both
            # architectures.
            # `repr` is deliberately NOT lowered here (as on arm64): the lowering
            # this arm used to call passed an integer literal through as the
            # "string" (`printf("%s", repr(42))` built and died of SIGSEGV) and
            # formatted text into a stack buffer whose address it returned after
            # releasing it, and a long string overflowed the buffer.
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
        # A BUILTIN WHOSE C NAMESAKE IS A DIFFERENT FUNCTION — arm64's rule, its
        # reason, its measurement and its table, from the one shared function
        # (`model.builtin_binding_refusal`).  It is asked HERE, beside the
        # intercepts above, because this is the last point where a bare name is
        # still a name and the next one binds whatever the C library exports
        # under it: `pow` and `round` are `double`-returning there and this
        # architecture's SysV varargs area is not even the memory arm64 leaves
        # a result in, which is why `round(7)` answered 7 on arm64 and 0 here.
        refusal = (M.builtin_binding_refusal(name)
                   if (not is_extern_call and not through_value
                       and name not in self._functions) else None)
        if refusal:
            raise CodegenError(refusal)
        # A FORMAT STRING THIS CALL CANNOT USE — a `%s` conversion handed something
        # that is not text, or a conversion with no argument behind it.  Asked
        # here for the same reason `print` is intercepted two lines above: the
        # format string is the SOURCE's, and this is the last place both the
        # format and the varargs are in hand together.  `print` builds its own
        # format and so cannot get it wrong; `printf` takes one unchecked all
        # the way to C, where `%s` walks bytes at the address it is handed
        # looking for a NUL and every conversion is a request for one more
        # argument.  Measured with these refusals lifted, on both architectures:
        # `a = 5; printf("[%s]", a)` builds, runs, prints nothing and dies of
        # SIGSEGV, exit 139; and `printf("50% done")` prints `50143074168one`
        # here and `50 0one` on arm64, because `% d` is a conversion and SysV
        # passes varargs in the caller-saved argument registers the previous
        # call left full — so the digits are not even the same twice.  The
        # decisions and the messages are `model.printf_format_refusal`, shared
        # with arm64; it gates on the resolved CALLEE rather than on
        # `is_extern_call`, so `external_call["printf", Int32](fmt, n)` is asked
        # the same question.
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
                                    t2 = M.string_literal_text(self._text_vals()[nm])
                                    if t2 is not None:
                                        return t2
                                    t2 = self._printf_arg_text(self._text_vals()[nm])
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
        # is the model's, asked at the same line in both emitters (arm64's
        # copy carries the same note), so the two architectures cannot render
        # one call differently.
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
        # types. Beside the line above for the same reason — this is the last
        # point where the resolved callee and its arguments are both in hand —
        # and a different rule: that one reads the FORMAT, this one reads the
        # DECLARATION. `model.call_argument_kind_refusal`, shared with arm64.
        self._refuse_word_position_kind_mismatch(name, e)
        # …and a KERNEL-BYTES argument reaching a parameter the callee measures
        # as TEXT. Beside the check above and for the same reason — this is the
        # last point where the resolved callee and its arguments are both in
        # hand — and a different rule: that one reads the DECLARATION, this one
        # reads the callee's own BODY (`model.
        # foreign_bytes_into_text_parameter_refusal`, shared with arm64).
        self._refuse_foreign_bytes_into_text_parameter(name, e)
        # A DEREFERENCE.  Intercepted HERE rather than left to the value-method
        # table below for two reasons, and both are about the RESULT rather than
        # about the receiver.  A dereference is an EXPRESSION: `return
        # pointer.unsafe_value()`, `s._ptr = p.value()` — the corpus puts it in
        # argument, store and return positions, and `_emit_value_method` is a
        # statement emitter with no result register, so the only place its answer
        # can land is RAX.  And the decision has to be
        # `model.dereference_lowering` and not `model.value_method_refusal`,
        # because the refusal cannot see the function and so cannot see a
        # declared pointee — which is the whole of the pointer value model.
        # The `Optional` exception, asked BEFORE the dereference intercept
        # because `unsafe_value` is in BOTH tables and it reads the receiver's
        # WORD rather than an address. arm64's copy of this arm carries the same
        # note, and the two must agree: an arch that answers `unsafe_value` on
        # an `Optional` and the other that refuses it is the two-machines-one-
        # language failure this backend exists to prevent.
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
        # this, `items.append(4)` became a call to a symbol spelled
        # `items.append` — an image that built and then died in the loader.
        if isinstance(e.func, F.MemberExpr) and \
                self._is_value_receiver(e.func.obj):
            self._emit_value_method(e, e.func.member)
            return
        # …and a METHOD call on a MODULE GLOBAL is neither: the name is not a
        # local, so `_is_value_receiver` answers False, and nothing on the link
        # line provides `H.append`, so the extern path would emit a call against
        # a dotted symbol and the build would die four stages later with the
        # LINK AUDIT's sentence about a symbol. The model's shared reader owns
        # the words so the two architectures cannot describe one call
        # differently; arm64's copy carries the same measurement.
        if isinstance(e.func, F.MemberExpr):
            reason = M.module_global_method_refusal(
                e.func.obj, e.func.member, self._fn_local_names,
                getattr(self._cur_fn, "name", None))
            if reason:
                raise CodegenError(reason)
        # `mod.S(...)` — a CONSTRUCTION of a struct the module publishes. The
        # decision and its reasons are `model.dotted_struct_construction`, read
        # from the same three tables arm64 reads, and placed immediately after
        # the value-receiver arm for the reason that arm gives: a base that is a
        # MODULE is the only thing left, and only for it is a dotted call a
        # construction rather than an extern.
        if not is_extern_call and M.dotted_struct_construction(
                e.func, self._structs, self._import_aliases):
            self._emit_struct_constructor(e, e.func.member,
                                          self._structs[e.func.member])
            return
        # A TYPE is not a function. Intercepted before the extern path, which
        # would emit a `call _S` against a symbol named after the type —
        # nothing defines it, so the image builds and then cannot be loaded.
        # arm64 has always made this decision (and has always read the same two
        # shared tables); x86-64 did not, so the same source either refused on
        # one architecture and produced an unloadable binary on the other, or
        # silently agreed to something neither backend meant.
        #
        # The one exception, and it is arm64's rule read from the same shared
        # predicate: a name in `UNREPRESENTABLE_TYPE_CTORS` that this module
        # also declares as a struct, called with that struct's field count, is
        # a construction of that struct.  `model.type_constructor_prefers_local
        # _struct` is where the arity rule and the two exclusions live.
        if M.call_is_string_frame_reading(e):
            self._emit_struct_constructor(e, name, self._structs[name])
            return
        if not is_extern_call and name not in self._functions:
            # arm64's twin: `str(t)` / `repr(t)` / `String(t)` over a
            # TEMPLATE take the runtime repr helper (the `print(t)` arm's
            # call) instead of the identity conversion arm, which refuses
            # a Template word as non-text, or of `repr`'s extern fall-through,
            # which the bind audit refused. Asked on the operand kind, so
            # every other operand keeps its existing arm on both backends.
            if name in ("str", "repr", "String") and len(e.args) == 1 \
                    and not e.kwargs \
                    and self._expr_str_kind(e.args[0]) == M.TEMPLATE_KIND:
                self._emit_template_print_operand(
                    M.TemplatePrintOperand(e.args[0]))
                return
            # arm64's FLOAT twin of the same question: `str(x)` over a double
            # is the conversion this path CAN answer — the identity arm's
            # refusal stands for every other kind, but a float has the
            # validated CPython spelling in the `FLOAT_REPR_SYMBOL` helper
            # `print` already renders through. `_emit_float_text_operand` is
            # that arm: the bits to the helper over a `malloc`ed buffer,
            # whose address is the call's word. Asked on the operand kind, so
            # every other operand keeps its existing arm on both backends.
            if name in ("str", "repr", "String") and len(e.args) == 1 \
                    and not e.kwargs \
                    and self._expr_str_kind(e.args[0]) == M.FLOAT_KIND:
                self._emit_float_text_operand(e.args[0])
                return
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
        # The gimple backend's C runtime is a library of a DIFFERENT target, not
        # an external dependency of this one, and the source spells its ABI as
        # bare `mojo_*` names. Everything a call to one of those could bind to
        # has been ruled out above (not a function of this module, not a struct,
        # not a type constructor, and a linked dylib supplies its own spelling
        # below). What is left is decided by the runtime's ABI rather than by
        # the name, in the one shared function arm64 also reads, so the two
        # architectures cannot come to different verdicts about one construct:
        # a call is answerable when every type crossing the boundary is one
        # 64-bit word — which is what a value IS here — AND the symbol is on the
        # link line, which `_dylib_syms` is and `_aliased_export` is for a name
        # bound by `from m import f as g`. A `MojoList *` argument is a box no
        # link line can answer
        # and is refused even when a dylib provides the symbol; `mojo_print`,
        # whose every type is a word, is refused only because nothing here
        # provides it. Same decision, same words, from the one place.
        if is_extern and not M.gimple_runtime_callable(
                name, name in self._dylib_syms
                or self._aliased_export(name) is not None):
            raise CodegenError(M.gimple_runtime_refusal(name))
        # A callee that a linked formal dylib provides is emitted against the
        # spelling that dylib exports, not the name the source used.
        symbol = self._extern_symbol(name)
        if is_extern and id(e) not in self._ret_frame_sites:
            refusal = M.imported_frame_return_refusal(
                name, M.dylib_callee_export(
                    self._dylib_by_name, self._dylib_by_module,
                    self._dylib_forwarded, self._import_aliases, name),
                getattr(self._cur_fn, "_imported_frame_whys", None))
            if refusal:
                raise CodegenError(refusal)
        # An unknown signature has no place for keyword arguments on a raw
        # call, so an extern call passes positionals only; those kwargs are
        # almost always literals like `flush=True`. A known callee gets them
        # bound to their parameters' registers.
        # An extern callee whose DECLARATION is known goes through the same
        # binder as a local one — that is the whole fix for a default argument
        # that arrives as a stack address — and one whose declaration is not
        # known keeps the old positional-only behaviour.
        # A callee reached through a word has NO declaration in this image, so
        # the binder has nothing to bind against and every argument is passed
        # exactly as the call site wrote it — in position, with the
        # specialization's brackets AHEAD of them. That is the same rule the
        # direct path applies to a generic's comptime parameters
        # (`comptime.param_names`: they are ordinary leading arguments), read
        # through the one bracket reader
        # `formal/monomorph.py::supplied_bracket_args`, so there is one answer
        # to "what does `f[a, b](x)` pass" rather than one per backend and one
        # per callee kind.
        dropped: list = []
        if through_value:
            args = monomorph.supplied_bracket_args(e) + list(e.args)
        elif is_extern and self._callee_decl(name) is None:
            # Unknown signature: kwargs have no slot on a raw call and are
            # dropped, but their VALUES are still evaluated by CPython, so they
            # are kept in `dropped` (the same rule `bind_call_arguments` applies
            # to a variadic tail).
            args = list(e.args)
            dropped = [v for _k, v in (e.kwargs or [])]
        else:
            args, dropped = self._bind_call_args(name, e)
        if is_extern and self._callee_decl(name) is None:
            # …and the count is checked against what the MANIFEST publishes,
            # because "no declaration to read" must not mean "no contract to
            # obey". `extern_call_count_refusal` is the shared rule arm64 asks
            # here, and returns "" for every case it cannot decide, which is
            # most of them (the runtime dylib publishes no contract at all).
            # Before it, a call whose library shipped without its sources
            # dropped its extra arguments and read its missing ones out of an
            # uninitialized register — measured, `two(1, 2, 3)` printing 12 and
            # `two(1)` printing a number no source wrote, where CPython refuses
            # both.
            refusal = M.extern_call_count_refusal(
                name, len(args),
                M.dylib_callee_export(self._dylib_by_name,
                                      self._dylib_by_module,
                                      self._dylib_forwarded,
                                      self._import_aliases, name))
            if refusal:
                raise CodegenError(refusal)
        if is_extern and not is_extern_call \
                and isinstance(e.func, F.SubscriptExpr):
            # A BRACKETED callee this unit does not compile, refused with the
            # SAME shared text arm64 asks (`model.specialization_call_refusal`)
            # so the two architectures cannot answer differently about one
            # construct. Without it the brackets are dropped on the extern path
            # too, and `plain[3](5)` is emitted as `plain(5)`.
            #
            # `and not is_extern_call`, for arm64's reason and because the two
            # would otherwise disagree: `is_extern` is `is_extern_call or …` on
            # this backend too, so without the guard this arm refuses every
            # `external_call["sym", T](…)` as a specialization, naming the C
            # symbol — and the two architectures would then differ on the very
            # construct this shared text exists to keep them agreeing about.
            #
            # `not is_extern_call` is load-bearing, and it is the merge of two
            # constructs that both spell a callee with a bracket. An
            # `external_call["sym", RetType](…)` IS a `SubscriptExpr` callee
            # and IS lowered, above, by this very path — so without the guard
            # the refusal would eat it and every `std/os/env.mojo` in the tree
            # would go back to failing on a construct that lowers. A template
            # that was already answered or already refused has returned by the
            # time execution reaches here, so `is_extern_call` False is the
            # statement that the bracket is a specialization's comptime
            # parameters rather than a C symbol and a return type.
            raise CodegenError(M.bracketed_callee_refusal(e.func, name))
        # A comptime SPECIALIZATION: `f[a, b](x, y)` passes the bracket
        # expressions AHEAD of the call-time arguments, because both backends'
        # callee prologues read the shared `model.incoming_args`, which puts the
        # comptime parameters first (they arrive as ordinary full words, with
        # no declared width to normalize to).  The three lines are arm64's, and
        # `mojo/middle/comptime.py` is already shared, so the RULE is not
        # re-implemented here — only reached.
        #
        # This is the half whose absence made `_callee_symbol`'s new
        # SubscriptExpr arm above unsound on its own: with `type` in a prologue
        # register and a caller passing only `3, 7`, `x` would read 7 and `y`
        # whatever was in RSI before.  A bare `f(3, 7)` to the same generic
        # binds each comptime parameter to 0, which is the shared
        # `specialization_args`'s answer and therefore the same on both
        # architectures — the two cannot disagree about the arity of one
        # spelling, because both go through one parameter list.
        if not is_extern:
            fdef = self._functions.get(name)
            ct_params = (comptime_eval.param_names(fdef)
                         if fdef is not None else [])
            if ct_params:
                args = self._specialization_args(e, ct_params) + list(args)

        # SysV AMD64 splits the arguments: the first six in
        # RDI/RSI/RDX/RCX/R8/R9 and the rest in the caller's frame at ascending
        # offsets from the RSP the callee enters with.  Both halves are
        # implemented, so the refusal below is a FRAME bound rather than the
        # ABI's register count — it used to be `len(args) > len(ARG_REGS)`,
        # which was true about the six registers and wrong about the
        # consequence: `fnmatch.mojo`'s `match_core(7)` is a program this ABI
        # can express, and the alternative the refusal protected against
        # (evaluate the extra arguments, drop them, and branch) builds an image
        # that reads a dropped argument as whatever the register held — a wrong
        # value being strictly worse than a refusal, but so is a refusal to a
        # program the ABI can express.
        # The REGISTER each argument goes in, which for an ordinary call is
        # `ARG_REGS[j]` and for a `printf` with a floating conversion is not —
        # see `_vararg_placement`, and the reason it is asked here rather than
        # in the argument loop below is that the stack half and the register
        # half both need the same answer.
        # …and the callee NAME is a formality here: a call through a word is not
        # a call to a C entry point, so the printf argument-classification arm
        # of `_vararg_placement` must not fire on a parameter that happens to be
        # spelled like one. The empty name is what says "no callee name", and
        # that table keys on names only, so it answers the identity placement.
        placement = self._vararg_placement("" if through_value else name, args)
        if ext_return == M.EXTERN_RETURN_DOUBLE:
            refusal = M.double_call_refusal(
                symbol, [self._expr_str_kind(a) for a in args])
            if refusal:
                raise CodegenError(refusal)
            placement = [("xmm", j) for j in range(len(args))]
        n_stack = sum(1 for _c, _slot in placement if _c == "stack")
        if len(args) > _MAX_INCOMING_ARGS:
            raise CodegenError(
                f"call {name}(): {len(args)} arguments exceeds the "
                f"{_MAX_INCOMING_ARGS} the formal x86-64 ABI passes "
                f"({len(ARG_REGS)} in registers and "
                f"{_MAX_INCOMING_ARGS - len(ARG_REGS)} on the stack)")
        # A callee that RETURNS A FRAME takes one hidden trailing word: the
        # address of the block this function reserved for the result
        # (`model.struct_returned_frame_sites`, the same prologue-reserved
        # layout a local constructor gets).  It is loaded exactly like a source
        # argument, so it is the LAST register loaded and no earlier argument is
        # disturbed by it.
        sret_site = self._ret_frame_sites.get(id(e))
        blob_site = self._ret_blob_sites.get(id(e))
        # The hidden word IS an argument — the callee reads it out of the
        # register after the last source one — so six source arguments to a
        # frame-returning function is a SEVEN-argument call.  It has to land in
        # a REGISTER: the callee moves it home by the register path and has no
        # stack convention for it, so this is the one case the split above
        # cannot absorb and it keeps the construct's OWN sentence rather than a
        # count the reader cannot account for.  A refusal rather than a drop:
        # dropping the hidden word hands the callee whatever the register held,
        # and the callee copies the frame there.  The build pass refuses the
        # CALLEE for this (one function, many call sites); this is the same
        # decision asked again at the site that would have dropped it.
        if sret_site is not None and len(args) >= len(ARG_REGS):
            raise CodegenError(
                M.returned_frame_convention_refusal(name, len(args))
                or f"calling {name}() needs one hidden word for the caller's "
                   f"block and there is no argument register left for it")
        nargs = len(args) + (1 if sret_site is not None else 0)
        # The register arguments are `placement`'s, not `args[:6]`: an SSE
        # argument goes in an XMM and so does not consume a GPR, which for
        # `printf("%f %lld", d, n)` puts `n` in RDI rather than RSI. Spilling by
        # argument ORDER and popping into the plan's registers is what keeps the
        # two halves of one plan from disagreeing with each other.
        reg_plan = [(j, c, slot) for j, (c, slot) in enumerate(placement)
                    if c in ("gpr", "xmm")]
        # The outgoing-argument area: the `n_stack` slots the callee reads at
        # `[RSP + 8k]` once every spill below it has been popped. `_SLOT`
        # rounding keeps RSP 16-byte aligned at the call and puts the padding at
        # the HIGHER addresses, so argument 6 is still at `[RSP+0]` — which is
        # what the callee's `[RBP + 16 + 8k]` reads after its own prologue.
        # Reserving before anything is evaluated is what makes the slots safe: an
        # argument expression that itself CALLS pushes and pops symmetrically,
        # so it works strictly below the area this reserved and cannot land in
        # it.
        stack_bytes = 0
        if n_stack:
            stack_bytes = _SLOT * ((n_stack + 1) // 2)
            self.asm.emit(encode_sub_r64_imm32(Reg.RSP, stack_bytes))
        # A CALLEE REACHED THROUGH A WORD is evaluated and spilled FIRST, below
        # every argument, and popped back after them. Both halves are forced:
        # the source writes the callee before the arguments and an argument
        # expression here can be an arbitrary call that clobbers every
        # caller-saved register, so evaluating the callee after the arguments
        # would read whatever the last one left; and it is spilled LOWEST because
        # the pops are a fixed count, so a slot under them is the one still there
        # when the count is spent. R11 is the destination (`SCRATCH_REGS`:
        # caller-saved, holds no local), and at this point nothing transient is
        # live — the last argument was popped.
        if through_value:
            self._emit_expr(e.func.obj if isinstance(e.func, F.SubscriptExpr)
                            else e.func)
            # RAX, not R11: `_emit_expr` leaves its value in RAX on this backend
            # exactly as it leaves one in X0 on arm64, and R11 is where it comes
            # BACK out (below). Pushing R11 would push whatever the callee's own
            # name evaluation happened to leave there.
            self._push_slot(Reg.RAX)
        # How far below the area the register spills have carried RSP. It is a
        # COMPILE-TIME count and it is what makes the evaluation order the
        # SOURCE's without changing the spill mechanism: a stack argument is
        # stored at `[RSP + 16 * spilled + 8k]`, so after the `spilled` register
        # arguments before it have each taken a `_SLOT` the store lands exactly on
        # the slot the callee will read, and the spills themselves went strictly
        # below the area and cannot have touched it.
        #
        # It is the ORDER and nothing else that is new. Storing the stack
        # arguments before the register spills — which is what the plain `[RSP +
        # 8k]` said — evaluated every stack argument FIRST, so
        # `join(tick(), …, tick())` gave argument 7 the counter value 1 and
        # arguments 1-6 the values 2-7: each argument was stored in the slot its
        # index names, and evaluated in the wrong order, which is why nothing
        # about the emitted code looked wrong.
        spilled = 0

        def _spill() -> None:
            nonlocal spilled
            self._push_slot(Reg.RAX)
            spilled += 1

        # A BY-REFERENCE RECEIVER is the one argument that is not an ordinary
        # expression: the callee writes the receiver's new value back through
        # it, so it is the ADDRESS of the caller's own storage rather than the
        # value in it.
        recv_arg = self._receiver_argument(e, name)
        # EVERY argument, in SOURCE ORDER: a register argument is spilled and a
        # stack argument is stored into the slot the callee will read it from.
        # The order is the source's and it is the whole point — an argument
        # whose evaluation is observable (`tick()`, a mutation, a division that
        # traps) has to run where the source wrote it — and `_emit_expr` may
        # call, so every argument is in memory before the next one is evaluated.
        for j, (c, slot) in enumerate(placement):
            self._outgoing_bytes = stack_bytes + _SLOT * spilled
            if j == recv_arg:
                self._emit_receiver_argument(args[j], name)
            else:
                self._emit_expr(args[j])
            if c == "stack":
                self.asm.emit(encode_mov_rm64_r64(Reg.RSP,
                                                  _SLOT * spilled + 8 * slot,
                                                  Reg.RAX))
            else:
                _spill()
        if sret_site is not None:
            # The hidden word is not a source argument and has no side effects,
            # so it is computed after them and spilled like one, and it is
            # spilled LAST so the pop loop below hands it back FIRST.
            #
            # Its register is the ORDINARY GPR the callee reads it from — the
            # same `ARG_REGS[len(params)]` its prologue names, one line above
            # `_store_var(_SRET_LOCAL, …)` — so `"sret"` is in `reg_plan` only
            # to carry that index, and it takes the same move as every `"gpr"`
            # entry there.
            #
            # It used to be SKIPPED by that loop, on the reasoning that being
            # the first register argument popped put it in RAX already. RAX is
            # not an argument register on this ABI (arm64's X0 is, which is
            # where the argument came from), and every ordinary argument popped
            # after it overwrote it, so the word was dropped on the floor and
            # the callee read whatever the previous call left in RDX. The
            # symptom was a SIGSEGV rather than a wrong value because that word
            # is a callee-SAVED register, so it survives the prologue and the
            # callee dereferenced it as a block address: `make(1, 2)` copying
            # its result frame through a stale RDX. It only reached an argument
            # position when the returned struct's FIELD was read, because the
            # call's own result register is the block base either way and
            # `r.give().x` re-derives the block from the site — which is why
            # the storage, the field read and a struct built locally were each
            # correct on their own and only the composition faulted.
            self._emit_blob_base(self._blob_base + self._ret_frame_base
                                 + sret_site[1], Reg.RAX)
            _spill()
            reg_plan.append((len(args), "sret", len(reg_plan)))
        # Arguments with NO register home — a variadic callee's positional tail
        # and any keyword a `**kwargs` swallowed — are evaluated HERE, after
        # every fixed argument (which is the source's own order) and before the
        # registers are loaded, because CPython evaluates EVERY argument
        # expression and their side effects are observable even though the
        # callee cannot read the values. Dropping them silently built
        # `def f(x, *rest): return x` called as `f(1, g())` into an image that
        # never ran `g`. Every fixed argument is already spilled here, so a
        # dropped expression that itself calls cannot disturb one. `*`/`**`
        # markers are unwrapped exactly as the arm64 twin does.
        for _d in dropped:
            if isinstance(_d, F.UnaryOp) and _d.op in ("*", "**"):
                self._emit_expr(_d.operand)
            else:
                self._emit_expr(_d)
        # Evaluate left to right onto the stack, then pop in reverse into the
        # argument registers: evaluating argument i+1 clobbers RAX and every
        # caller-saved register, including the ones argument i belongs in.
        # POP only ever targets RAX, so each popped value is moved across after
        # the pop — including argument 0, whose register is RDI and not RAX the
        # way the arm64 ABI's X0 would have been.
        #
        # An SSE argument goes STRAIGHT from the pop into its XMM register and
        # never through a GPR, because SysV AMD64 passes a `double` in
        # XMM0..XMM7 and nowhere else: a `printf("%f", w)` whose word is in RDI
        # reads whatever XMM0 happened to contain, which is a DENORMAL and a
        # DIFFERENT one on each run of the same binary, because the register was
        # never written. arm64 needs none of this — AAPCS passes a double and an
        # integer in register number 0 both, so there is no second register file
        # to reach.
        #
        # `%lld` must not gain the move, and what says which is which is
        # `model.printf_argument_classes`, read from the SAME parse as the `%s`
        # check (`model.printf_text_conversion_refusal`) — one reader of one
        # format string, so the two cannot disagree about where a conversion's
        # argument is.
        #
        # The load is straight out of the staging slot into the argument
        # register — one instruction, no RAX round trip — because every argument
        # is already IN MEMORY by this point, which is the other half of what
        # makes source order affordable. `RAX` is not an argument register on
        # this ABI, so it is free as the GPR an XMM move needs, and `R11` (the
        # callee word's destination) is loaded after this loop for the same
        # reason.
        nxmm = 0
        for _j, c, slot in reversed(reg_plan):
            self._pop_slot(Reg.RAX)
            if c == "xmm":
                self.asm.emit(encode_movq_xmm_rm64(slot, Reg.RAX))
                nxmm = max(nxmm, slot + 1)
            else:
                self.asm.emit(encode_mov_r64_r64(ARG_REGS[slot], Reg.RAX))

        if through_value:
            # The callee's own slot, last off the stack and into R11.
            self._pop_slot(Reg.R11)
        if is_extern:
            # AL = how many vector registers the caller used, which the ABI
            # requires a variadic callee to be told: `va_start` builds the
            # register-save area from it, so a callee told 0 while the caller
            # put a word in XMM0 reads the SAVE AREA rather than the register —
            # the same wrong answer as not moving the word across at all. It
            # was a constant 0 for every call this path made before a floating
            # conversion was placed, and it is the plan's own count so the number
            # in AL and the moves above cannot disagree. RAX is not an argument
            # register on this ABI, so writing it disturbs no argument.
            self._emit_mov_imm(Reg.RAX, nxmm)
            self._emit_extern_call(symbol)

        elif through_value:
            # `CALL R11` — the branch through the word, the register form of
            # `FF /2` and the twin of arm64's `BLR`. RSP is 16-byte aligned at
            # this point (the outgoing area above is a whole number of 16-byte
            # slots), which is what SysV requires at a call and is the same
            # alignment the `call rel32` below is emitted with.
            self.asm.emit(encode_call_r64(Reg.R11))
        else:
            self.asm.emit(encode_call_rel32(0))
            # The NAME a call reaches, not the label this image happens to
            # keep for it: `compile()` gives every definition its own entry
            # label and `name` is the alias bound to the last of them after
            # every body is out, so a caller emitted before the callee lands
            # on the same address it always did.
            self.asm.emit_label_rel32(self._entry_labels.get(name, name),
                                      here_offset=-4)
        # The outgoing area is released HERE and not by the callee: SysV AMD64
        # is caller-cleanup, and this backend's own callee proves the point —
        # its epilogue is `leave; ret`, which restores RSP from RBP and so
        # leaves a stack-argument area exactly as it found it.  `leave` is also
        # why the callee reads its stack arguments through RBP rather than RSP
        # (`_load_home_from_stack`): RSP has moved a whole frame by then.
        if stack_bytes:
            self.asm.emit(encode_add_r64_imm32(Reg.RSP, stack_bytes))
        if blob_site is not None and not is_extern:
            # `and not is_extern` is the table's own scope stated as a guard, for
            # arm64's reason: a name in `_image_returns_container_bytes` is a
            # function of THIS image with a blob it reserved itself, and an
            # `is_extern` call under the same spelling branches into a LINKED
            # LIBRARY, whose result this table says nothing about.
            # The callee handed back a blob in a block of ITS OWN frame, and
            # that frame died with it: the values read back after this function's
            # next call are whatever that call left there (measured, both
            # architectures, two different wrong answers — see
            # `model.returned_container_blob_bytes`).  So the block is copied
            # into THIS function's own region HERE, immediately after the call
            # and before anything else runs, and the call's value becomes the
            # copy's address.  Immediately is the whole of the soundness
            # argument: the callee's frame is still intact at this point, so the
            # bytes copied are the callee's own.
            self._emit_returned_blob_copy(blob_site[0],
                                          self._blob_base
                                          + self._ret_blob_base
                                          + blob_site[1])
        if ext_return is not None:
            self._emit_extern_return(ext_return)
        elif is_extern:
            # A BARE call to a C symbol, over arm64's reasoning and the same two
            # shared functions: `model.BARE_C_RETURN_KINDS` is the C prototype
            # for every symbol this tree calls bare, and SysV's rule for a
            # narrow integer return is the same one AAPCS states — the low bits
            # are the answer and the rest is unspecified, so `0xFFFFFFFF` is -1
            # and not 4294967295 whatever the callee left in the top half.
            #
            # A name with NO prototype is refused rather than passed through, by
            # the same shared sentence arm64 asks over the same six arguments,
            # so the two backends cannot disagree about one call.
            refusal = M.refuse_unprototyped_bare_c_call(
                name, self._dylib_by_name, self._dylib_by_module,
                self._dylib_forwarded, self._import_aliases, self._dylib_syms)
            if refusal:
                raise CodegenError(refusal)
            self._emit_extern_return(M.bare_c_return_kind(
                name, self._dylib_by_name, self._dylib_by_module,
                self._dylib_forwarded, self._import_aliases, self._dylib_syms))

    def _vararg_placement(self, name: str, args: list) -> list:
        """`[(class, register-or-slot index)]` per argument of a call.

        **`("gpr", j)` for the first `len(ARG_REGS)` arguments and
        `("stack", k)` after them, which is the whole ABI story for everything
        this path called until a floating conversion existed.** A `printf` with a
        `%f` is not that: SysV AMD64 classifies each argument as INTEGER or SSE
        and allocates the two classes from INDEPENDENT register files, so an SSE
        argument is XMM0..XMM7 and does NOT consume RDI..R9.
        `printf("%f %lld", d, n)` therefore wants `d` in XMM0 and `n` in **RDI**
        — passing them "in order" puts `n` in RSI and prints whatever the caller
        had there.

        So the answer is the identity for every call whose arguments are all
        INTEGER-class, and the classified allocation otherwise. `classes` is
        `model.printf_argument_classes`, which reads the SAME parse as
        `printf_text_conversion_refusal` (the `%s` check) does, so the two
        cannot enumerate a format's conversions differently; the caller is
        any with a format argument (`model.printf_format_arg_index`): `snprintf`
        takes a double in XMM0 as `printf` does.

        Four reasons the identity is the answer for everything else, rather than
        a classification applied everywhere:

        * A LOCAL function is not variadic, so it reads its arguments out of the
          GPRs by parameter position and an XMM placement would be a wrong
          answer, not a conservative one;
        * an extern call whose format cannot be parsed (`printf_conversion_
          specifiers` returns None) keeps the previous behaviour, which is the
          permissive direction `printf_text_conversion_refusal` also takes;
        * the format string and everything before it are pointers and integers, so
          they take the first GPRs whatever the conversions say;
        * `*width` is an `int` argument, so `printf("%*f", w, d)` puts `w` in
          RDI and `d` in XMM0 — which the classification already says, and is
          the row that would fail if a `*` were counted as a conversion.

        `("stack", k)` is the overflow argument slot, assigned in ARGUMENT ORDER
        across both classes — which is what `overflow_arg_area` does in C: every
        argument that has run out of registers takes the next 8 bytes, in order.
        The ninth floating conversion is where that stops being placeable here,
        so it is refused by name (`printf_float_conversion_refusal`) rather than
        emitted into a slot whose order nothing on this path states.
        """
        out: list = []
        nstack = 0
        for j in range(len(args)):
            if j < len(ARG_REGS):
                out.append(("gpr", j))
            else:
                out.append(("stack", nstack))
                nstack += 1
        at = M.printf_format_arg_index(name)
        if at is None or len(args) <= at:
            return out
        fmt = args[at]
        if not isinstance(fmt, F.StringLiteral):
            return out
        classes = M.printf_argument_classes(fmt.value)
        if classes is None:
            return out
        # A format that names MORE conversions than the call passes arguments
        # for keeps the identity: that is the caller's own bug, the extra
        # conversion reads a register nobody wrote on both backends, and the
        # alternative would be a refusal on a shape C allows a program to write
        # deliberately (`printf("%s")`). `classes[:len(args) - at - 1]` is the
        # matching slice below and the reason the two agree about which operand
        # is which.
        n_float = sum(1 for c in classes if c == M.SSE_CLASS)
        if n_float > M.PRINTF_SSE_REGISTERS:
            raise CodegenError(M.printf_float_conversion_refusal(name, n_float))
        # The format, and what is named before it: a buffer, a size, a stream.
        out = [("gpr", j) for j in range(at + 1)]
        ngpr = at + 1
        nxmm = 0
        nstack = 0
        for c in classes[:len(args) - at - 1]:
            if c == M.SSE_CLASS and nxmm < M.PRINTF_SSE_REGISTERS:
                out.append(("xmm", nxmm))
                nxmm += 1
            elif c != M.SSE_CLASS and ngpr < len(ARG_REGS):
                out.append(("gpr", ngpr))
                ngpr += 1
            else:
                out.append(("stack", nstack))
                nstack += 1
        return out

    def _emit_extern_return(self, kind) -> None:
        """Put the return register into the shape the DECLARED return type says.

        The x86-64 half of arm64's `_emit_extern_return`, over the same shared
        classification.  SysV puts the low `bits` of a narrow integer return in
        EAX and leaves the rest unspecified, and an EAX write zero-extends into
        RAX, so the value that arrives is zero-extended while `Int32`/`c_int`
        mean the sign-extended one — `0xFFFFFFFF` is 4294967295 as a zero-
        extended word and -1 as the signed value the source declared.
        `MOVSXD`/`MOVZX`/`AND` come from `_emit_extend`, the same one an
        `Int32(x)` conversion uses, so "make this word this width" is one
        implementation per architecture and not two.

        `None` is the fourth caller and means the same as `WORD`: nothing has
        established the callee's return width, so the register is handed on as
        it arrived.  Only the BARE-C-call path can pass one, because
        `external_call_return_kind` refuses a declared type it does not know
        rather than answering `None`."""
        if kind is None or kind == M.EXTERN_RETURN_VOID \
                or kind == M.EXTERN_RETURN_WORD:
            return
        if kind == M.EXTERN_RETURN_DOUBLE:
            self.asm.emit(encode_movq_r64_xmm(Reg.RAX, 0))
            return
        width, signed = kind
        self._emit_extend(Reg.RAX, IntType(width, signed))


    def _specialization_args(self, e: F.CallExpr, ct_params: list) -> list:
        """The argument expressions binding `ct_params` at this call site.

        A THIN wrapper over `comptime_eval.specialization_args`, the same one
        arm64 calls, so the bracket-binding rule — position, 0 for anything
        the bracket does not supply, extra bindings ignored — is the shared
        one and not a second reading of it."""
        try:
            return comptime_eval.specialization_args(e, ct_params)
        except ValueError as exc:
            raise CodegenError(str(exc))

    def _callee_decl(self, name: str):
        """The FunctionDef a callee `name` was declared by, or None.

        This module's own functions first — a local definition always wins —
        and then the linked libraries', read from their own source. None means
        the callee is not a function this image can see a declaration for, and
        the caller falls back to passing the arguments as written.

        The DECISION is `model.callee_declaration`, which the arm64 backend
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

        A THIN CALL into `M.bind_call_arguments` — the same one arm64 calls,
        and the reason the two backends cannot disagree about which argument
        lands on which parameter.  This was a second copy of the rule whose
        `if not e.kwargs: return list(e.args)` skipped the arity check
        entirely for a call with no keywords.

        `fdef` is the callee's declaration, and it is looked up in BOTH
        registries — this module's own functions first, then the declarations
        read from the source each linked library was compiled from
        (`self._extern_decls`, keyed by the export symbol the call binds).
        That second lookup is what makes a call into another image obey the
        SAME contract as a call inside one: its arguments are bound to the
        callee's real parameter list, so a defaulted parameter is materialized
        and an argument count below the arity with nothing to fill it is a
        refusal naming the callee. It used to pass `list(e.args)` and nothing
        more, which made an omitted register hold a stale value. Same table and
        the same reason as the arm64 backend's."""
        fdef = self._callee_decl(name)
        if fdef is None:
            if e.kwargs:
                raise CodegenError(
                    f"keyword arguments are not supported "
                    f"({[k for k, _ in e.kwargs]})")
            return list(e.args or []), []
        slots, dropped, err = M.bind_call_arguments(
            name, fdef, e.args, e.kwargs, self._spread_mappings)
        if err is not None:
            raise CodegenError(err)
        return slots, dropped

    # ── types and immediates ─────────────────────────────────────────

    def _emit_type_constructor(self, e: F.CallExpr, name: str,
                               tkind: tuple) -> None:
        """`Int(x)` / `String(s)` / `Span(...)` — a conversion or a refusal.

        The three answers are the shared model's (`M.type_constructor_kind`),
        and this is the x86-64 half of them. arm64 has always had this; without
        it x86-64 emitted a `call _Pointer` for `Pointer(0)`, which links
        against nothing and kills the image in dyld at launch.

        An UNREPRESENTABLE type is refused here rather than passed through: a
        `Span` or an `Error` is not something one 64-bit word can be, and a
        backend that pretended otherwise would build an image whose answer is
        not the program's."""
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
                # `LEN_FROM_BLOB_FIELD` reads a length from.  arm64 does this in
                # its own `_emit_type_constructor` with the same wording, and
                # `model.empty_blob_constructor` is the one predicate both ask,
                # so the two cannot answer differently about which names have
                # an empty form.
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
                # COMPILE-TIME `n` lowers as a sized blob, because a byte
                # blob's element is one byte and the count word is the `n`
                # itself.
                lowering = M.blob_constructor_lowering(name, e.args, e.kwargs)
                if lowering is None:
                    raise CodegenError(
                        M.blob_constructor_with_operands_refusal(
                            name, len(operands)))
                self._emit_empty_blob(
                    count=lowering.elem_count,
                    stride=M.blob_ctor_elem_stride(name),
                    what=f"a {name} of {lowering.elem_count} element(s)")
                return
            raise CodegenError(
                M.unrepresentable_type_ctor_refusal(name))
        # A keyword argument names the same single value a positional one does,
        # so it is accepted as the operand — arm64 has always done this and its
        # comment says why: `String(unsafe_from_utf8_ptr=…)` is how
        # std/os/env.mojo builds a string from a raw pointer, and refusing
        # every keyword form blocked 78 stdlib files on a shape the language
        # allows. x86-64 read `e.args` alone, so the two backends disagreed
        # about one source file over a conversion neither of them had a reason
        # to refuse. Measured with no frame anywhere in the program (a
        # one-field struct, so nothing here is a receiver): `Pointer(to=t)`
        # built on arm64 and was refused here with "got 0 argument(s)".
        #
        # It became REACHABLE from the frame hand-off rather than being
        # harmless: `Pointer(to=stat)` over a struct's frame is the one hand-off
        # in the frame family that is correct (a pointer wants the address, and
        # a frame address is one), and it is spelled with a keyword, so the
        # frame analysis stopped refusing the file and this refusal took its
        # place. What is still refused is a genuine mismatch of ARITY — a
        # conversion has one operand, and two of them, positioned or named, is
        # not a conversion.
        operands = list(e.args) + [v for _n, v in (e.kwargs or [])]
        # `int(s)` and `int(s, base)` are a PARSE, not a conversion, and the
        # decision is `model.int_parse_lowering`'s so that arm64 cannot answer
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
            # The ONE zero-operand conversion this path can answer, and the
            # reason is a property of STRINGS and of nothing else: a literal
            # here is interned and NUL-terminated, so the address of `""` IS
            # the empty string, `strlen` of it is 0 and `printf("%s")` of it
            # prints nothing.  So `String()` is `String("")` by another
            # spelling, and refusing it refused a representable program over a
            # word COUNT rather than over the value.  A zero operand for any
            # other type is still refused — 0 is not the empty `Pointer` and
            # not the empty `Int` in any sense this value model can state.
            if name in M.STRING_TYPE_CTORS:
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
            # …and a STRING type constructor is the identity only on an operand
            # that already IS text: arm64's rule, its reason and its measurement,
            # from the one shared function (`model.string_conversion_refusal`).
            # `len(str(n))` built, ran and died of SIGSEGV on this architecture
            # too, `strlen` walking the bytes at address 10.
            if name in M.STRING_TYPE_CTORS:
                refusal = M.string_conversion_refusal(
                    name, operands[0], self._expr_str_kind(operands[0]),
                    pointer_intent=M.string_conversion_pointer_intent(e.kwargs))
                if refusal:
                    raise CodegenError(refusal)
            return
        if kind == M.FLOAT_FROM_INT:
            # `float(x)` / `Float64(x)` over an integer: CVTSI2SD, which
            # ROUNDS to the nearest representable double (ties to even).  A
            # shift or a multiply would not: `float(2**53 + 1)` is
            # `9007199254740992.0` and the integer below it is
            # `9007199254740992.0` as well, so the rounding is not something any
            # integer arithmetic reproduces.
            self.asm.emit(encode_cvtsi2sd_xmm_r64(0, Reg.RAX))
            self.asm.emit(encode_movq_r64_xmm(Reg.RAX, 0))
            return
        if kind == M.FLOAT_TO_INT:
            # `Int(x)` over a double: CVTTSD2SI, which truncates TOWARD ZERO,
            # and that is CPython's rule (`int(2.9)` is 2, `int(-2.9)` is -2).
            # The `T` matters: `CVTSD2SI` consults MXCSR's rounding mode, which
            # this backend cannot read or write, so it is the only form whose
            # answer does not depend on state nothing here can see.  A plain
            # `MOV` of the bits would be the exponent field as an integer.
            # The range the truncation must fit is checked BEFORE the
            # conversion — `_emit_float_to_int_range_trap` stops with
            # `INT_OVERFLOW_TRAP_STATUS` where CPython raises `OverflowError`,
            # and the build already refused the literals for the same reason;
            # `model.float_int_conversion_note` records the one input the
            # check cannot take (a NaN) and what happens to it.
            self.asm.emit(encode_movq_xmm_rm64(0, Reg.RAX))
            self._emit_float_to_int_range_trap()
            self.asm.emit(encode_cvttsd2si_r64_xmm(Reg.RAX, 0))
            info = M.INT_TYPE_CTORS[name]
        width, signed = info
        self._emit_extend(Reg.RAX, IntType(width, signed))

    def _emit_struct_constructor(self, e: F.CallExpr, name: str,
                                 st) -> None:
        """`S()` — default-initialize a struct, not a call.

        The x86-64 twin of arm64's `_emit_struct_constructor`, and the reason
        the two backends no longer disagree here. Mojo has no user-defined
        constructor: `S()` brings every field up at its default and the fields
        are then assigned. On this path a value is one 64-bit word, so that is
        exactly what a struct of zero or one field IS — the word itself, zero
        for a fresh one — and neither shape needs a call.

        WIDER structs are represented BY REFERENCE on both machines — the
        receiver word is the ADDRESS of a frame of 8-byte slots, and every
        field is brought up at its own default. arm64 emits `LDR`/`STR
        Xt, [Xn, #8k]` for those; this emits `mov` to and from `[Rn + 8k]` for
        the same layout, and the layout itself is `formal/model.py`'s so the
        two cannot disagree about it.

        A struct that fits NEITHER representation is refused by name and
        width. It used to reach the extern path here and produce an image that
        built and then could not be loaded ("Symbol not found: _Point"), while
        arm64 refused the identical source; an x86-64 backend that emits a call
        to a symbol nothing defines is exactly the failure these diagnostics
        exist to prevent."""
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
        # `S()`, `S(a, b)` and `S(x)`: ONE decision, asked for EVERY shape, and
        # the same one arm64 asks (`model.one_word_construction`).  The gate
        # this replaced (`if e.args or e.kwargs:`) meant a zero-argument
        # construction never asked, so a one-field struct whose `__init__` takes
        # no required parameter had its body dropped at the site and `C()` was a
        # fresh zero word — wrong on this machine and on arm64, identically,
        # which is what kept it invisible.
        effects, value, refusal = M.one_word_construction(
            st, e, self._structs, self._frame_candidates, self._return_types,
            self._spread_mappings)
        if refusal is not None:
            raise CodegenError(refusal)
        # The x86-64 twin of arm64's: an effectful `__init__`'s statements
        # before its final store run here, in body order, ahead of the
        # value they precede (`model.one_word_construction` decides).
        for effect in effects:
            self._emit_expr(effect)
        if value is None:
            self._emit_fresh_one_word(name, st, e)
            return
        self._emit_expr(value)

    def _emit_returned_blob_copy(self, nbytes: int, offset: int) -> None:
        """RAX = this function's own copy of the blob the call just returned.

        The x86-64 twin of arm64's `_emit_returned_blob_copy`, over the same
        shared `model.container_returned_blob_sites` offset, and the same three
        steps in the same order: the SOURCE is RAX (the callee's blob base, the
        value the call produced), the DESTINATION is the block this function
        reserved for that call site, and the call's value becomes the
        destination — so every later use of it is an ordinary blob access on
        this function's own storage.

        The register choice differs only because the addressing does.  Here the
        destination is a compile-time RBP-relative offset (`_emit_blob_base`), so
        it is computed once into R11 and stays there, RAX keeps the source base
        — a store never writes its base register — and R10 carries each word, so
        no base is recomputed per slot.  The destination ends in RAX because that
        is the register every bare expression leaves its value in.

        Only the displacement form is emitted, and for arm64's reason: a returned
        blob is bounded by this function's own frame (the refusal above, and the
        callee's own reservation before that), so the largest copy is a few
        thousand bytes and `disp32` reaches it with room to spare.
        """
        self._emit_blob_base(offset, Reg.R11)
        for byte in range(0, nbytes, 8):
            self.asm.emit(encode_mov_r64_rm64(Reg.R10, Reg.RAX, byte))
            self.asm.emit(encode_mov_rm64_r64(Reg.R11, byte, Reg.R10))
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R11))

    def _emit_frame_return(self, value) -> None:
        """`return <frame>` in a function the convention applies to.

        The x86-64 twin of arm64's, and the three steps and the reasons for
        them are argued there: the source address is whatever the expression
        yields in RAX (a bare holder name IS its block's address, a call to
        another frame-returning function leaves the address of the block
        reserved for ITS result there), the WHOLE block is copied and each
        placed nested frame is re-pointed at the copy rather than left
        pointing into the frame being reclaimed, and the destination address is
        the result.

        The register choice differs and only because the addressing does.  The
        DESTINATION is not a compile-time offset here — it is the address the
        CALLER passed in, so it is loaded from its home into R10, while the
        source address (whatever the expression yielded) goes to R11 and RAX
        shuttles each word.  Reading the destination from its own frame's
        layout instead would be the same bug the convention exists to prevent
        with a different face: the copy would land in the callee's scratch and
        the caller would read a block nobody wrote.
        """
        self._emit_expr(value)
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        # AFTER the source, not before: R10 is one of this backend's two
        # scratch registers (`x86_64.SCRATCH_REGS`) and evaluating the source
        # clobbers it.
        self._load_var(_SRET_LOCAL, Reg.R10)
        nested, block = M.struct_frame_block_layout(self._returns_frame,
                                                    self._structs)
        for off in range(0, block, 8):
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R11, off))
            self.asm.emit(encode_mov_rm64_r64(Reg.R10, off, Reg.RAX))
        self._emit_nested_rebase(self._returns_frame, Reg.R10)
        self.asm.emit(encode_mov_r64_r64(Reg.RAX, Reg.R10))

    def _emit_nested_rebase(self, st, base_reg: Reg) -> None:
        """Re-point the COPY's nested slots at the copy, level by level.

        The x86-64 twin of arm64's `_emit_nested_rebase`, and the reason it is a
        walk: the flattened placement has no parent left in it, so a level-2
        frame's address would have been stored in the TOP object's slot at the
        grandchild's index, and the copy would point at the block being reclaimed
        rather than at itself.
        """
        for _fname, slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs):
            self.asm.emit(encode_lea_r64_rm64(Reg.RAX, base_reg, child_off))
            self.asm.emit(encode_mov_rm64_r64(base_reg, 8 * slot, Reg.RAX))
            self._emit_nested_rebase(child, base_reg)

    def _emit_frame_constructor(self, e: F.CallExpr, name: str, st) -> None:
        """`S()`, `S(a, b, …)`, `S(a, b, c)` with an `__init__`, or `S(x)`.

        The x86-64 half of the four shapes.  The DECISION is shared
        (`formal/model.py`'s `struct_construction_plan`,
        `struct_frame_representable`, `struct_frame_defaults`), so which of the
        shapes a call is — and which of them is refused, and why — is not
        expressible differently on the two machines.  What differs is the
        instruction: arm64 emits `LDR`/`STR Xt, [Xn, #8k]` for the same layout
        and this emits `mov` to and from `[RBP + 8k]`."""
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
        base = self._blob_base + site[1]
        if shape == M.CONSTRUCTION_COPY:
            self._emit_frame_copy(e, name, st, base, plan[1])
            return
        if shape == M.CONSTRUCTION_POSITIONAL:
            self._emit_frame_positional(e, name, st, base, site, plan[1])
            return
        ok, bad = M.struct_frame_representable(st, self._structs)
        if not ok:
            raise CodegenError(
                f"constructing {name} cannot bring its field {bad!r} up at "
                f"its default on this path: the default is not a literal, and "
                f"this constructor has no scope to evaluate it in (assign the "
                f"field explicitly after `S()` instead, which is the same "
                f"program with a representation)")
        # Nested frames FIRST, in the same order arm64 does it and for the same
        # reason: the block is laid out with the object's own slots at the
        # bottom, and the outer base is recomputed per store anyway.  The
        # layout and the list of children both come from the shared model, so
        # the bytes reserved and the defaults stored cannot disagree.
        self._emit_frame_nested(site)
        for slot, (kind, payload) in enumerate(
                M.struct_frame_defaults(st, self._structs)):
            if kind == M.DEFAULT_STRING:
                value = F.StringLiteral(value=payload)
            else:
                value = int(payload or 0)
            self._emit_block_store(base, slot, value)
        # …and then the constructor's own stores, for the one shape that has
        # them.  Empty for `S()`, which is why this is the same code as the
        # default constructor's rather than a fourth copy of it.
        if shape == M.CONSTRUCTION_INIT_STEPS:
            # The steps shape (arm64's twin): stores and effectful
            # statements interleaved in the constructor body's own order.
            for step in plan[1]:
                if step[0] == "effect":
                    self._emit_expr(step[1])
                else:
                    self._emit_block_store(base, step[2], step[3])
        else:
            for _field, slot, value in (plan[1] if shape ==
                                        M.CONSTRUCTION_INIT else ()):
                self._emit_block_store(base, slot, value)
        # Each nested field's slot then gets the ADDRESS of the frame just
        # brought up.  Same order as the loop above, so the address stored and
        # the frame initialized are the same one by construction.
        self._emit_frame_nested_addresses(base, site)
        # The address is the RESULT and every store above left something else
        # in RAX, so it is materialized last.
        self._emit_blob_base(base, Reg.RAX)

    def _emit_frame_nested(self, site) -> None:
        """Bring every PLACED nested frame of this site's struct up.

        Nested frames FIRST, in the same order arm64 does it and for the same
        reason: the block is laid out with the object's own slots at the
        bottom.  The site's OWN slots are not touched here — the constructor
        brings those up itself, one shape per shape, and a nested frame's address
        is stored into its slot after them.

        `site[0]` is the struct and `model.struct_block_direct_children` is its
        OWN nested frames with their offsets — one level, not the flattened list,
        because the placement is a RECURSION and a recursive walk is what
        carries the parent's offset.  The layout and the list of children both
        come from the shared model, so the bytes reserved and the defaults stored
        cannot disagree.
        """
        for _fname, _slot, child, child_off in \
                M.struct_block_direct_children(site[0], self._structs,
                                               site[1]):
            self._emit_nested_frame_defaults(child,
                                              child_off + self._blob_base)

    def _emit_frame_bringup(self, st, base: int) -> None:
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
        `__init__`.

        `nested_frame_constructor_stores` is the ONE reader of "which fields does
        this `__init__` store" — `struct_construction_plan` asked with a
        synthesized zero-argument call — so this backend and arm64's cannot
        answer it differently."""
        for slot, (kind, payload) in enumerate(
                M.struct_frame_defaults(st, self._structs)):
            if kind == M.DEFAULT_STRING:
                self._emit_expr(F.StringLiteral(value=payload))
            else:
                self._emit_mov_imm(Reg.RAX, int(payload or 0))
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, base + 8 * slot,
                                              Reg.RAX))
        self._emit_frame_constructor_stores(st, base)

    def _emit_nested_frame_defaults(self, st, base: int) -> None:
        """`st`'s nested subtree, defaults first, deepest first, then its stores.

        The x86-64 twin of arm64's, over the same `struct_block_direct_children`
        rows.  It replaces a loop that unpacked FOUR values out of
        `model.struct_nested_frame_fields`, which returns three, so it worked
        only while no nested frame had a nested frame of its OWN; measured, both
        architectures, the 3-value unpack raised `ValueError` from the
        constructor of exactly such a struct.

        **The constructor's stores come after this level's defaults and before
        the level above's**, which is the language's order: default-initialize,
        then run `__init__`.  Before this they were never emitted for a frame
        brought up this way, so `Box()` whose `inner: Opt` has an `__init__`
        wrote 0 where CPython writes 41 — on both architectures, silently.  They
        come from `model.nested_frame_constructor_stores`, the ONE reader of
        "which fields does this `__init__` store", so this backend and arm64
        cannot answer it differently.
        """
        for _fname, _slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs, base):
            self._emit_nested_frame_defaults(child, child_off + self._blob_base)
        self._emit_frame_bringup(st, base)

    def _emit_frame_constructor_stores(self, st, base: int) -> None:
        """This frame's own constructor's stores, at `base + 8·slot`.

        The register discipline is `_emit_frame_defaults`' and not
        `_emit_block_store`'s, and the difference is the base: a construction
        SITE's block is one fixed RBP-relative address while a nested frame's is
        `base`, a distance INTO that block.  The store itself is the same two
        instructions.
        """
        stores, refusal = M.nested_frame_constructor_stores(
            st, self._structs, self._frame_candidates, self._return_types)
        if refusal is not None:
            raise CodegenError(refusal)
        for _field, slot, value in stores:
            if isinstance(value, int):
                self._emit_mov_imm(Reg.RAX, value)
            else:
                self._emit_expr(value)
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, base + 8 * slot,
                                              Reg.RAX))

    def _emit_frame_nested_addresses(self, base: int, site) -> None:
        """Store the ADDRESS of each frame `_emit_frame_nested` just brought up.

        Which is the whole of "the slot holds a nested frame": one store per
        typed-nested field, in the same order as `_emit_frame_nested`, so the
        address stored and the frame initialized are the same one by
        construction rather than by two walks agreeing.  RECURSIVE, because a
        frame two levels down has its address stored in the slot of the frame
        that HOLDS it, and the flattened list has no parent left in it.
        """
        self._emit_nested_frame_addresses(site[0], base)

    def _emit_nested_frame_addresses(self, st, base: int) -> None:
        """This frame's nested frames' addresses, then their own subtrees'.

        `base` is ABSOLUTE (RBP-relative, `self._blob_base` already added) and
        stays absolute through the recursion, so `struct_block_direct_children`
        is asked with it as the base and each row's offset is already one. Adding
        `self._blob_base` again at either level put the innermost frame's address
        at `blob_base + blob_base + …` — measured, the returned-frame case read
        `a=0 b=0` where the source says `a=3 b=4`, because the copy re-pointed a
        slot at a block two regions below the one it reserved.
        """
        for _fname, slot, child, child_off in \
                M.struct_block_direct_children(st, self._structs, base):
            self._emit_nested_frame_addresses(child, child_off)
            self._emit_blob_base(child_off, Reg.RAX)
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, base + 8 * slot,
                                              Reg.RAX))

    def _emit_block_store(self, base: int, slot: int, value) -> None:
        """One store into a CONSTRUCTION's fresh block: `value` to `8·slot`.

        The x86-64 twin of arm64's `_emit_frame_store`, and the register
        discipline is the existing one: the value is evaluated into RAX and
        stored straight to `[RBP + 8k]`, with no base register to recompute
        because the destination is RBP-relative and therefore fixed.  That is
        also why evaluating a value between two stores is safe here — a call or
        a string LEA cannot move RBP.

        `value` is either an AST node to evaluate or an `int` to materialize,
        which is what lets the class-level defaults and an inlined
        constructor's stores share one loop: a literal default has nothing to
        evaluate, and a literal inside a constructor body is the same node.
        """
        if isinstance(value, int):
            self._emit_mov_imm(Reg.RAX, value)
        else:
            self._emit_expr(value)
        self.asm.emit(encode_mov_rm64_r64(Reg.RBP, base + 8 * slot, Reg.RAX))

    def _emit_frame_positional(self, e: F.CallExpr, name: str, st, base: int,
                               site, fields) -> None:
        """`S(a, b, …)` — one store per argument, at `base + 8k` in declaration order.

        The x86-64 twin of arm64's, over the same three shared helpers.  What
        is specific here is only that a positional argument covers EVERY field,
        so no slot is brought up at its class-level default first — there would
        be nothing left of the default to keep.
        """
        self._emit_frame_nested(site)
        for arg, (_field, slot) in zip(e.args, fields):
            self._emit_block_store(base, slot, arg)
        self._emit_frame_nested_addresses(base, site)
        # The address is the RESULT and every store above left something else
        # in RAX, so it is materialized last — the same last line the default
        # constructor ends with, and for the same reason.
        self._emit_blob_base(base, Reg.RAX)

    def _emit_frame_copy(self, e: F.CallExpr, name: str, st, base: int,
                         nslots: int) -> None:
        """`S(x)` — a fresh block and an `n`-slot copy of the source's slots.

        The x86-64 twin of arm64's, and the shallowness, the confinement and
        the three closed doors onto a dead blob are all argued there; what
        differs is only that the two bases are R11 (the source, live across the
        loop) and RBP-relative (the destination, never in a register at all),
        so this loop is two instructions per slot with nothing recomputed.
        """
        self._emit_expr(e.args[0])
        self.asm.emit(encode_mov_r64_r64(Reg.R11, Reg.RAX))
        for slot in range(nslots):
            self.asm.emit(encode_mov_r64_rm64(Reg.RAX, Reg.R11, 8 * slot))
            self.asm.emit(encode_mov_rm64_r64(Reg.RBP, base + 8 * slot,
                                              Reg.RAX))
        self._emit_blob_base(base, Reg.RAX)

    def _emit_fresh_one_word(self, name: str, st, e=None) -> None:
        """`S()` for a struct of zero or one field — a value, not a call.

        The x86-64 twin of arm64's, and the shared half is the DECISION
        (formal.model.struct_default_word): the one word a fresh struct holds is
        its sole field brought up at that field's default, which is zero only
        when there is no default to honour. Emitting a hard 0 regardless meant a
        program that read the field without writing it first got a value the
        source never said — and, before this, a struct constructor was not even
        recognised here and became a `call _S` against a symbol nothing
        defines.

        **AND THE FRAME-VALUED SOLE FIELD IS NOT A WORD OF ZEROS.**  When the
        sole field holds a nested FRAME the value is an ADDRESS, and a fresh
        zero word was a load from address 0 on the first field read — measured,
        both architectures, SIGSEGV from a green build
        (fixed 2026-10-03 in 4af77b16, where a one-field struct whose
        sole field holds a frame brings that frame up instead of a null
        word). The frame comes up here exactly as it does for a struct of
        two or more fields — its own nested subtree first, then its own slots at
        their defaults — and its address is the result. `e` is the construction
        node, and it is what finds the site, whose bytes
        `model.struct_constructor_sites` reserved in the prologue."""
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
            # `base` is the same arithmetic `_emit_frame_constructor` uses for a
            # struct with a frame of its own. The nested subtree goes up through
            # ONE call rather than the two lines this replaced, because
            # `_emit_nested_frame_defaults` is that walk — children deepest
            # first, this frame's defaults, this frame's `__init__` — and the
            # third step is the one that was missing: measured, both
            # architectures, `struct Box: var inner: Opt` where `Opt` declares
            # `def __init__` printing `b=0` where CPython prints 41, with
            # nothing refused. The addresses go in after, below.
            base = self._blob_base + site[1]
            self._emit_frame_nested((nested, site[1], ()))
            self._emit_frame_bringup(nested, base)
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
            # AFTER the defaults above and for the framed path's reason
            # (`_emit_frame_positional`): the slot this stores into is one of
            # the slots they wrote. `base` is ABSOLUTE here, as
            # `_emit_nested_frame_addresses` documents.
            self._emit_frame_nested_addresses(base, (nested, site[1], ()))
            # The ADDRESS last: every store above left something else in RAX.
            self._emit_blob_base(base, Reg.RAX)
            return
        self._emit_mov_imm(Reg.RAX, int(payload or 0))

    def _ttype(self, e) -> IntType:
        return infer_expr(e, self._vtypes, self._call_types)

    def _emit_extend(self, reg: Reg, t) -> None:
        """Materialize the full 64-bit representative of type t in `reg`.

        Values live in 64-bit registers throughout: signed types
        sign-extended, unsigned zero-extended. The narrow unsigned cases mask
        or zero-extend instead; a 32-bit unsigned value is a plain 32-bit MOV,
        which the CPU zero-extends into the full register for free."""
        t = resolve(t)
        if t.width == 64:
            return
        if t.signed:
            if t.width == 32:
                self.asm.emit(encode_movsx_r64_r32(reg, reg))
            elif t.width == 8:
                self.asm.emit(encode_movsx_r64_r8(reg, reg))
            elif t.width == 16:
                self.asm.emit(encode_movsx_r64_r16(reg, reg))
            else:
                raise CodegenError(f"unsupported integer width {t.width}")
        else:
            if t.width == 8:
                # 0xFF does not fit a signed imm8, so this needs the imm32
                # form; with REX.W that sign-extends to 0x00000000_000000FF,
                # which is the mask an 8-bit value wants.
                self.asm.emit(encode_and_r64_imm32(reg, mask_of(t)))
            elif t.width == 16:
                self.asm.emit(encode_movzx_r64_r16(reg, reg))
            elif t.width == 32:
                self.asm.emit(encode_mov_r32_r32(reg, reg))
            else:
                raise CodegenError(f"unsupported integer width {t.width}")

    def _emit_trunc(self, t) -> None:
        self._emit_extend(Reg.RAX, t)

    def _emit_mov_imm(self, reg: Reg, imm: int) -> None:
        """Materialize `imm` in `reg`, choosing the shortest correct form.

        A value that fits in a signed 32-bit field goes through the imm32
        form, which the CPU sign-extends for free; anything wider needs the
        full 10-byte mov-imm64. Negative values are normalized to their
        two's-complement 64-bit pattern first."""
        imm &= 0xFFFFFFFFFFFFFFFF
        signed = imm - (1 << 64) if imm >> 63 else imm
        if -(2 ** 31) <= signed < 2 ** 31:
            self.asm.emit(encode_mov_r64_imm32(reg, signed))
        else:
            self.asm.emit(encode_mov_r64_imm64(reg, imm))

    def _static_int(self, e):
        """A literal integer value for `e`, else None.

        A ONE-LINE wrapper over `model.integer_literal_value` and kept only so
        the ~10 call sites below read as before: `UnaryOp('-', IntLiteral(n))`
        counts as -n, so `range(a, b, -1)` is recognised as a descending range
        even though the parser keeps the minus as a node. The rule is the
        shared reader's because arm64's copy of this method is the same question
        — a shift amount, a `**` exponent and a `SystemExit` status all ask it,
        and three private copies of it is how they come to disagree about a
        NEGATED literal, which is how `raise SystemExit(-1)` left status 1."""
        return M.integer_literal_value(e)


def _align16(value: int) -> int:
    return (value + 15) & ~15


def _range_info(rargs: list) -> tuple:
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
