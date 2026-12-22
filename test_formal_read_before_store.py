#!/usr/bin/env python3
"""test_formal_read_before_store.py — the DOMINANCE half of the check, against CPython.

`formal/model.py`'s `read_before_store` used to be an ordered walk with a
running `stored` set, so a branch arm's stores became visible to the code after
the branch. That made the check exact on straight-line code and silent on
everything else, and the shape it could not see is ordinary:

    def f(n):
        if n:
            p = 1
        printf("p=%d", p)

CPython raises `UnboundLocalError` whenever `n` is falsey; the formal backends
built it and printed whatever the CALLER left in the register, a word that
changed with the build and differed between the two architectures. It is now a
"definitely stored" fixpoint over the function's CFG: a store dominates a read
only when every path from the entry to the read passes one.

**Why this file is a unit test and not more rows in `test_formal_run.py`.**
Those rows build and RUN an image, which is the only way to check the end-to-end
behaviour, and they are the right place for the two refusals and the controls
that matter most. But the analysis itself has dozens of shapes, they are decided
before any code is emitted, and the interesting ones are the ones a "count the
arms" heuristic gets wrong — `try`/`except`/`else`/`finally` with a `return` in
the `finally`, a `break` out of one arm of a loop, a `match` with a wildcard arm,
a `del` on one path. Each of those as a build-and-run row is a compiler
invocation; as a call into `read_before_store` it is microseconds, so all of
them are here and the whole file costs no builds at all.

**THE ORACLE IS CPython, per probe value, and it is checked in both
directions** — which is the part that makes it more than a table of expected
answers:

  * the analysis refuses ⟹ CPython raised `UnboundLocalError`/`NameError` for at
    least one of the probe values. This is the soundness direction: a refusal
    the language would not have made breaks a program that runs, so the sweep
    has to be able to catch a rule that fires too eagerly.
  * the analysis does NOT refuse ⟹ CPython raised for NONE of the probe values.
    This is the direction that catches the analysis getting WORSE, which is the
    risk a fix like this carries: it is a stronger check than the walk it
    replaced, so its failure mode is refusing legal code.

The sweep is not a proof — five probe values cannot stand in for all of them, so
a case that raises only for `n == 7` would read as "ok" here. That is why every
case also carries an explicit `expect`, which pins the intended answer and is
what would catch a future change that quietly weakens the analysis. The sweep is
what would catch a change that quietly over-refuses.

    python3 test_formal_read_before_store.py [-v]
"""
import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as F            # noqa: E402
import formal.model as M             # noqa: E402
from formal.build import parse_module  # noqa: E402

# Values the probe is called with. `0` and `1` are the two that matter for a
# condition, `2` and `3` reach a second arm of a `match` or a comparison, and
# `10` is the startup stub's own `-n` default, so a case written against the
# formal entry point sees the value it would really see.
PROBE_VALUES = (0, 1, 2, 3, 10)

# What a probe may cost, and what the whole TABLE may cost.  Two numbers, and the
# split is the point: the per-value alarm lives in the CHILD, so a body that
# genuinely does not terminate is bounded without taking the other four values'
# answers with it, and the table budget is the parent's backstop for a child that
# never reported at all.
#
# MEASURED, because a budget with no measurement is a guess wearing a number:
# one `fork`+`exec` of CPython that reads a 4-line file and raises costs **26 ms**
# on an idle 18-core box and **35 ms** under 16-way CPU contention (15 busy
# loops on top of a load average of ~8).  Per value that is a 10 s alarm against
# a 35 ms operation — 285x — and the 2026-10-03 gate still reported 7 probes
# exceeding the 20 s it used to allow, in a run whose average launch had degraded
# to ~1 s.  So the number that was wrong was not the multiplier but the DECISION
# it was making: a wall clock was allowed to turn a machine stall into a verdict
# about the language.  The next gate repeated it at table scale: 176 launches
# took 840 s and timed out seven cases (`gate-formal-read-before-store`).  A
# launch count that scales with the number of cases is the defect, so the oracle
# now spends ONE launch for the whole table; 300 s is ~150x the batch's measured
# 2 s cost on an idle box and the hard backstop, not a verdict.
#
# NONE of the 7 bodies the gate named loops.  Checked one at a time, all of them
# terminate: `q = q + 1`, `q += 1`, `if n: p = 1` / `return p`,
# `for i in []: t = i` / `return t`, `raise ValueError()` / `return q`,
# `for i in range(n): t = i` / `sink(t)`, and `with sink(n) as s: p = 1` /
# `sink(p)`.  Each returns, raises, or iterates a bounded range — the longest
# loop is `range(n)` over `PROBE_VALUES`, i.e. at most 10 iterations.  So the
# cases were never the defect; the oracle's budget was.
#
# The ONE-child oracle then spent 1094 s at the 219904b914 gate (measured on
# the shared per-user temp dir: 1,734,635 entries in `$TMPDIR`, a
# 55,506,208-byte directory, one `scandir` of it 31.7 s under gate load).
# The child script was written by `NamedTemporaryFile` into that
# same `$TMPDIR`, so CPython prepended `$TMPDIR` itself to the child's
# `sys.path`, and the import finder's cached listing of it was invalidated by
# every temp file the rest of the gate created or deleted — each refill
# re-listed 1.7M names, per import, sampled on a live child as an open FD on
# `$TMPDIR` inside `os_listdir`.  The child was launched with `-I`
# (isolated mode) instead: the script's directory never reaches `sys.path`,
# so the imports the child makes are stdlib imports and nothing scans the
# temp dir at all.  `check_oracle_child_isolated_from_tempdir` pins that.
PROBE_BUDGET_SECONDS = 10
PROBE_TABLE_TIMEOUT_SECONDS = 300

# (name, function body, expect)
#
# `expect` is "refuse" or "ok". Both are asserted against the analysis, and
# both are cross-checked against CPython run with each of PROBE_VALUES.
CASES = [
    # ── straight line: the part the old walk already decided exactly ──────
    ("stored_first_ok",
     "    q = 1\n    return q\n", "ok"),
    ("read_before_write_refused",
     "    return q + 1\n    q = 1\n", "refuse"),
    # `x = x + 1` is the canonical instance: the VALUE is read before the
    # target is written, and reading it after would make it look initialised.
    ("self_reference_refused",
     "    q = q + 1\n    return q\n", "refuse"),
    ("augmented_refused",
     "    q += 1\n    return q\n", "refuse"),
    ("parameter_is_stored",
     "    return n + 1\n", "ok"),

    # ── a DECLARATION IS NOT AN ASSIGNMENT ───────────────────────────────
    # `var q: Int` with no `=` gives `q` a home and no value.  Both readers of
    # "does this statement define its name" used to count it as a definition --
    # `formal/model.py`'s `_cfg_block_defs` and `_definitely_stored` -- so the
    # fixpoint believed `q` was stored before any later read of it, and the
    # read went unreported.  Measured 2026-10-05 on the build before the fix:
    # this case built, ran, exited 0, and printed 1709223448 on arm64 and
    # 306062552 on x86-64, where CPython raises UnboundLocalError; and
    # `tools/formal_memcheck.py`'s stack/register poison called the program
    # NONDETERMINISTIC, because two plain runs of a straight-line program that
    # disagree are only ever state nobody wrote.
    #
    # The two `refuse` rows DIVERGE, and the reason is that CPython cannot
    # parse the text: `var q: Int` is a SyntaxError there, so the oracle's
    # child dies before it can raise an UnboundLocalError for any probe value.
    # That is a STRONGER statement than a raise -- a language with no syntax for
    # the declaration rejects the program at parse time -- and it is still not
    # the oracle's answer, so it is declared here rather than papered over.
    # The end-to-end shape (a real image, refused by name, on both
    # architectures) is `formal/memcheck/local_uninitialised.mojo`, which is
    # built and run by `test_formal_memcheck.py::test_heap`.
    ("bare_vardecl_refused",
     "    var q: Int\n    return q\n", "refuse",
     "CPython cannot parse `var q: Int` (SyntaxError), so it has no "
     "UnboundLocalError to report"),
    ("vardecl_with_initialiser_ok",
     "    var q: Int = 0\n    return q\n", "ok"),
    # The declaration must not license the read, but a LATER real store still
    # does, and the order matters: this is the shape where the guard is wrong in
    # the other direction -- a reader that stopped at the first `VarDecl` would
    # refuse a program CPython runs.
    ("bare_vardecl_then_store_ok",
     "    var q: Int\n    q = 1\n    return q\n", "ok"),
    ("bare_vardecl_annotated_read_refused",
     "    var q: Int\n    var r: Int\n    return q + r\n", "refuse",
     "CPython cannot parse `var q: Int` (SyntaxError), so it has no "
     "UnboundLocalError to report"),

    # ── the shape the walk could not see: a store in only SOME arm ────────
    ("if_only_arm_refused",
     "    if n:\n        p = 1\n    return p\n", "refuse"),
    ("if_else_both_arms_ok",
     "    if n:\n        p = 1\n    else:\n        p = 2\n"
     "    return p\n", "ok"),
    ("if_elif_else_all_arms_ok",
     "    if n > 5:\n        p = 1\n    elif n > 2:\n        p = 2\n"
     "    else:\n        p = 3\n    return p\n", "ok"),
    # A `comptime if` keeps one arm, so what every arm stores is stored.
    ("comptime_if_else_both_arms_ok",
     "    comptime if False:\n        p = 1\n    else:\n        p = 2\n"
     "    return p\n", "ok", "CPython cannot parse `comptime if`"),
    ("comptime_if_only_arm_refused",
     "    comptime if False:\n        p = 1\n    return p\n", "refuse",
     "CPython cannot parse `comptime if`"),
    # An `elif` chain with no `else`: the false edge falls through from the
    # LAST arm, and that arm's own condition can be false too, so the store in
    # it reaches no path. CPython raises at n == 0.
    ("if_elif_no_else_last_arm_refused",
     "    if n > 5:\n        p = 1\n    elif n:\n        p = 2\n"
     "    return p\n", "refuse"),
    # A SECOND `if` with no `else` does not undo the first one's arms: the
    # false edge reaches `return p` with whatever the `if`/`else` stored, so
    # `p` still dominates. The join is an intersection over PATHS, not a count
    # of stores, and this is the shape a too-eager rule refuses.
    ("second_if_does_not_undo_the_first_ok",
     "    if n:\n        p = 1\n    else:\n        p = 0\n"
     "    if n:\n        p = 2\n    return p\n", "ok"),

    # ── the body's LAST block: the exit has no predecessor but the body's ──
    # Every case above ends in `return`, so the top-level `run` returns `[]` and
    # no exit edge is ever built. A body that FALLS OFF THE END is the other
    # half of the shape, and it is where the graph used to carry an edge from
    # the function's FIRST block to its last one — the top-level `run`'s return
    # value wired to the entry as a successor, which is a path that runs nothing
    # in between. `read_before_store` then intersected the exit's IN with the
    # entry's OUT (the parameters) and reported the first read after the last
    # control-flow statement as a read before any store. It refused correct
    # stdlib Mojo on that invented edge: `std/collections/binary_heap.mojo`'s
    # `_heapify_up` declares `var element`, then loops, then reads `element` in
    # its trailing `unsafe_write`, and the whole `collections` closure with it.
    # The store DOES dominate there — every path out of the loop runs the
    # declaration first — so these are legal programs that were being refused.
    ("store_before_loop_read_after_falling_off_the_end_ok",
     "    var element = n\n    while n > 0:\n        n = n - 1\n"
     "    print(element)\n", "ok"),
    ("store_before_if_read_after_falling_off_the_end_ok",
     "    var q = n\n    if n:\n        var w = 1\n"
     "    print(q)\n", "ok"),
    ("store_before_loop_break_read_after_falling_off_the_end_ok",
     "    var q = n\n    for i in range(3):\n        if i > n:\n"
     "            break\n    print(q)\n", "ok"),
    # The control for the three rows above, and the reason removing the edge is
    # safe rather than merely convenient: a name NO path stores is still
    # refused at a fall-off-the-end tail, because the real predecessors are
    # what the intersection runs over. CPython raises at probe(0) — `print(p)`
    # is a builtin, so the NameError this would otherwise raise never happens.
    ("falling_off_the_end_still_refuses",
     "    if n:\n        p = 1\n    print(p)\n", "refuse"),
    # …and a name stored only in a LOOP BODY is not promoted by the tail: the
    # loop may run zero times, which is the same answer with or without the
    # removed edge, and is why these two rows cannot be collapsed into one.
    ("loop_body_store_read_after_falling_off_the_end_refused",
     "    for i in range(n):\n        t = i\n    print(t)\n", "refuse"),

    # ── loops: the target is a definition in the HEADER, not the body ─────
    ("for_target_stays_bound",
     "    for i in range(3):\n        if i > 1:\n            break\n"
     "    return i\n", "ok"),
    # THE DIVERGENCE, NARROWED. The target is a definition in the loop's header
    # (see `_cfg_block_defs`), because CPython leaves it unbound for an EMPTY
    # iterable and refusing the legal shape to catch the illegal one would
    # break `for i in range(0, 100): if i > 3: break` then `return i` (returns
    # 4) — `test_formal_run.py`'s `for_range_break`, and the shape real code is
    # written in. What changed on 2026-10-03 is that the divergence is only
    # about a range whose emptiness this build cannot decide: both emitters lay
    # the loop out with the head test on `range()`'s own start and the store
    # into the counter AFTER it, which is the only layout that gives CPython's
    # answer for `i = 7; for i in range(0, 0)`, so a target that provably never
    # gets bound is no longer defined by anything and a read of it has to be
    # the refusal it has always been on every other path. `_for_target_never_binds`
    # is the reader, and it is asked only about a range of literals, so
    # `range(3)` and `range(0, n)` keep the answer below.
    ("empty_literal_range_target_is_not_a_definition",
     "    for i in range(0):\n        pass\n    return i\n", "refuse"),
    ("empty_two_argument_range_target_is_not_a_definition",
     "    for i in range(3, 3):\n        pass\n    return i\n", "refuse"),
    # The step's SIGN decides emptiness too, and getting that wrong would leave
    # a definition for a loop that never runs — `range(0, 5, -1)` is the
    # spelling `_range_is_nonempty` already answers for the zero-iteration edge.
    ("descending_empty_range_target_is_not_a_definition",
     "    for i in range(0, 5, -1):\n        pass\n    return i\n", "refuse"),
    # …and the read in a CALL rather than a `return`, because that is the
    # position the rest of this file's later rows are about and the fix has to
    # reach it as well.
    ("empty_range_target_read_in_a_call_refused",
     "    for i in range(0, 0):\n        pass\n    sink(i)\n", "refuse"),
    # THE OTHER HALF, and the reason the rule above is not "a `for` target is
    # not a definition": a name that already held a value is DEFINITELY stored
    # before the loop, so it dominates the read whether or not the loop runs —
    # and CPython agrees, because the loop simply does not assign it. This is
    # the shape the emitters' `init:` label exists for.
    ("preassigned_target_survives_an_empty_range",
     "    i = 7\n    for i in range(0, 0):\n        pass\n    return i\n", "ok"),
    # THE DIVERGENCE THAT REMAINS, stated as a case so it cannot rot: an
    # emptiness decided at RUN time (`range(0, n)` with `n <= 0`) still counts
    # the target as defined, and a read of it then returns whatever the caller
    # left in the register. CPython raises for `n == 0`. Deciding it needs the
    # value of `n`, which is the residual case now handled by loop-bound flags.
    ("unknown_bound_keeps_the_target_defined",
     "    for i in range(0, n):\n        pass\n    return i\n", "ok",
     "CPython leaves the target unbound when a runtime-empty range is read"),
    ("nonempty_literal_range_target_is_still_a_definition",
     "    for i in range(3):\n        pass\n    return i\n", "ok"),
    # ── the emptiness as a PREDICATE: `consts` decides a range the call does
    # not write out ──
    #
    # `_preheader_literals` already carries a "definitely this integer" table
    # along every edge that reaches a loop header, and `while i < 3:` after
    # `i = 0` is the row that pinned it. A `range` bound is the same question
    # with the same evidence, so `range(0, k)` after `k = 0` is an emptiness
    # this build can decide — and an emptiness that is decided EMPTY binds
    # nothing, which is the refusal this row pins. Before, the header's
    # definition survived because `_for_target_never_binds` only read the
    # literals written in the call, so the program built and printed whatever
    # the caller left in the register (CPython raises `UnboundLocalError` here
    # for every probe value).
    ("preheader_zero_range_target_is_not_a_definition",
     "    k = 0\n    for i in range(0, k):\n        pass\n    return i\n",
     "refuse"),
    # …and the same table says a range it decides NON-EMPTY always yields, so
    # the target is bound — the other direction of the same predicate, and the
    # row that fails if the rule is written as "refuse unless the call writes
    # its bounds out".
    ("preheader_nonzero_range_target_is_still_a_definition",
     "    k = 3\n    for i in range(0, k):\n        pass\n    return i\n", "ok"),
    # The BODY's store, which is the precision `_loop_body_always_runs` gains
    # from the same table: the header's exit edge is gone when the body
    # provably ran, so `t` dominates the read after the loop.
    ("preheader_nonzero_range_body_store_ok",
     "    k = 3\n    for i in range(0, k):\n        t = i\n    return t\n", "ok"),
    # …and the empty one keeps its refusal: the body does not run, so a store
    # in it dominates nothing. This row is unchanged by the predicate and is
    # here because it is the pair that shows the table decides BOTH ways
    # rather than merely adding definitions.
    ("preheader_zero_range_body_store_refused",
     "    k = 0\n    for i in range(0, k):\n        t = i\n    return t\n",
     "refuse"),
    # A name that already held a value dominates the read whatever the loop
    # does — the `preassigned_target_survives_an_empty_range` row above, in the
    # position this fix reaches.
    ("preassigned_target_survives_a_preheader_zero_range",
     "    i = 7\n    k = 0\n    for i in range(0, k):\n        pass\n"
     "    return i\n", "ok"),
    # THE BODY READS ITS OWN TARGET, and the body is entered only through the
    # header's head test, so reaching it means the loop bound the name — a fact
    # about the body's entry rather than about the header's definitions, which
    # is why `_build_cfg` seeds the body's first block instead of leaving the
    # header to carry it. Without the seed a `for` over a range decided empty
    # refused this too, which is a refusal of a program CPython runs (the body
    # never executes, so nothing raises).
    ("empty_literal_range_body_reads_its_target_ok",
     "    for i in range(0, 0):\n        sink(i)\n    return 0\n", "ok"),
    # The same read in the position the rule is about, where the body DOES run
    # for a non-empty range: legal, and it is what would break first if the
    # seed were moved to the header.
    ("nonempty_range_body_reads_its_target_ok",
     "    for i in range(2):\n        sink(i)\n    return 0\n", "ok"),
    # A literal SEQUENCE's emptiness is decided by the same reader as a range's
    # (`_for_emptiness`), and it is decided in both directions: an empty
    # sequence binds no target, so a read after it is the refusal CPython's
    # `UnboundLocalError` already is.
    ("empty_literal_list_target_is_not_a_definition",
     "    for i in []:\n        pass\n    return i\n", "refuse"),
    ("empty_string_target_is_not_a_definition",
     "    for c in \"\":\n        pass\n    return c\n", "refuse"),
    # A `range()` call has no arguments to read, and `_range_is_nonempty`'s old
    # `> 3` guard fell through to the three-way unpack, so this row used to raise
    # `ValueError: not enough values to unpack` OUT of the model and into the
    # build (a backend crash, not a refusal).  The answer is `'maybe'` — the
    # argument count is CPython's own `TypeError` and this build cannot state it
    # — so the reader must not crash on it.
    ("zero_arg_range_does_not_crash_the_reader",
     "    for i in range():\n        pass\n    return i\n", "ok"),
    ("nonempty_literal_list_target_is_still_a_definition",
     "    for i in [4, 5]:\n        pass\n    return i\n", "ok"),
    # ── …and the same emptiness through a NAME the preheader decides is such a
    # literal, which is the gap `_preheader_facts`' second table closes ──
    #
    # `_preheader_literals` gave the preheader ONE table, "definitely this
    # integer", so the sequence half of `_for_emptiness` read only a literal
    # written at the `for`. `xs = []` then `for i in xs` was therefore
    # `'maybe'`: the header's definition survived and the read after the loop
    # returned whatever the caller left in the register, where CPython raises
    # `UnboundLocalError` — measured on both architectures as `6159200192`
    # before this table existed. The preheader is one region, so the two facts
    # are one walk (`_preheader_facts`) with two tables.
    ("preheader_empty_list_target_is_not_a_definition",
     "    xs = []\n    for i in xs:\n        pass\n    return i\n", "refuse"),
    ("preheader_nonempty_list_target_is_still_a_definition",
     "    xs = [4, 5]\n    for i in xs:\n        pass\n    return i\n", "ok"),
    ("preheader_empty_tuple_target_is_not_a_definition",
     "    xs = ()\n    for i in xs:\n        pass\n    return i\n", "refuse"),
    # The body's store, decided the other way round by the same table: a
    # non-empty named literal binds and runs, an empty one does neither.
    ("preheader_nonempty_list_body_store_ok",
     "    xs = [1, 2]\n    for i in xs:\n        t = i\n    return t\n", "ok"),
    ("preheader_empty_list_body_store_refused",
     "    xs = []\n    for i in xs:\n        t = i\n    return t\n", "refuse"),
    # THE SOUNDNESS ROW: the name must be such a literal on EVERY path, so a
    # later binding that is not a literal removes it and the target stays
    # defined — the `preheader_range_bound_from_a_parameter_keeps_the_target`
    # rule, applied to the sequence table. Without the removal a program whose
    # `xs` may be non-empty would be refused.
    ("a_named_literal_reassigned_off_a_literal_keeps_the_target",
     "    xs = []\n    xs = n\n    for i in xs:\n        pass\n    return i\n", "ok",
     "the sequence table must not survive a rebinding it cannot see"),
    # THE RESIDUAL, pinned as a case so it cannot rot: the preheader has to
    # STATE the value, and a parameter is not a literal it can state — which is
    # the same limit `while_body_store_from_a_parameter_refused` records for the
    # `while` half, reached here through a range bound. CPython raises at
    # `probe(0)` and this path keeps the target defined, so it stays a
    # recorded divergence rather than a refusal (handled by loop-bound flags).
    ("preheader_range_bound_from_a_parameter_keeps_the_target",
     "    k = n\n    for i in range(0, k):\n        pass\n    return i\n", "ok",
     "CPython leaves the target unbound when a runtime-empty range is read"),
    # The shape the old walk could not see at all: a store in a loop body,
    # read after the loop. `range(n)` may be empty, so the store does not
    # dominate — and CPython raises at n == 0, so this one is not a
    # conservatism question at all.
    ("store_in_loop_body_refused",
     "    for i in range(n):\n        t = i\n    return t\n", "refuse"),
    ("store_before_loop_ok",
     "    t = 0\n    for i in range(3):\n        t = t + i\n"
     "    return t\n", "ok"),
    # THE SAME SHAPE WITH THE READ NOT IN A `return`, which is the whole of
    # the difference between this row and the one above, and it was a false
    # refusal until 2026-10-02. `_build_cfg` added the entry block's successor
    # to the block `run` RETURNED, and `run` returns the block control leaves
    # by — so for a body whose last statement follows a control-flow statement
    # and is not itself one (`return`/`raise`/`break`/`continue` return `[]`,
    # which is why every `return`-terminated case above was green), the entry
    # gained an edge to the LAST block of the body. The entry holds no
    # statements, so its OUT set is the parameters and every name stored before
    # the last control-flow statement stopped being definitely stored at it.
    # Measured on `std/collections/binary_heap.mojo`'s `_heapify_up`, where it
    # took the whole `std/collections` closure — and every stdlib module that
    # imports it — out of the build.
    ("store_before_loop_read_in_a_call_ok",
     "    t = 0\n    while n > 0:\n        n = n - 1\n    sink(t)\n", "ok"),
    ("store_before_loop_with_a_break_read_in_a_call_ok",
     "    e = n\n    i = n\n    while i > 0:\n        if i > 3:\n"
     "            break\n        i = i - 1\n    sink(e)\n", "ok"),
    ("store_before_if_read_in_a_call_ok",
     "    t = n\n    if n:\n        t = t + 1\n    sink(t)\n", "ok"),
    # The soundness direction for the same position: with the spurious edge
    # gone, the join's IN set is the intersection over its REAL predecessors,
    # so a name stored only in a loop body still reads as unstored there.
    ("loop_body_store_read_in_a_call_refused",
     "    for i in range(n):\n        t = i\n    sink(t)\n", "refuse"),
    # ... and a name nothing stores on any path is still reported, in the
    # position the fix moved: a call in the trailing block.
    ("unstored_read_in_a_call_after_a_loop_refused",
     "    while n > 0:\n        n = n - 1\n    sink(q)\n", "refuse"),
    # A statically NON-EMPTY iterable, so the body provably ran and the store
    # in it dominates. Without `_loop_body_always_runs` this would be refused,
    # which is a false refusal of `for i in range(3): total = i` followed by
    # reading `total` — ordinary code.
    ("nonempty_literal_range_body_store_ok",
     "    for i in range(3):\n        t = i\n    return t\n", "ok"),
    ("nonempty_literal_list_body_store_ok",
     "    for i in [1, 2, 3]:\n        t = i\n    return t\n", "ok"),
    ("empty_literal_list_body_store_refused",
     "    for i in []:\n        t = i\n    return t\n", "refuse"),
    ("empty_range_body_store_refused",
     "    for i in range(0, 5, -1):\n        t = i\n    return t\n", "refuse"),
    # THE SECOND SOURCE OF EVIDENCE for `_loop_body_always_runs`, and the row that
    # used to pin its absence. "Did the body run at least once" is a question
    # about the condition ON ENTRY; the graph says nothing about values, and the
    # first source — the condition's own literals — is not enough for `i = 0`
    # then `while i < 3:`, which is ordinary code and which CPython runs. So
    # `_preheader_literals` carries a "definitely this integer" table along
    # every edge that reaches the header, and this row is the shape it answers.
    ("while_body_store_ok",
     "    i = 0\n    while i < 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "ok"),
    # ── …and the four ways it still refuses, which are the rows that matter ──
    #
    # The preheader has to STATE the value. `i = n` binds it from a parameter,
    # so no path says which integer it holds and the zero-iteration edge stays:
    # CPython raises `UnboundLocalError` for `n == 0`, where the loop never runs.
    ("while_body_store_from_a_parameter_refused",
     "    i = n\n    while i < 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "the preheader does not state `i`, so the condition is undecided on entry"),
    # A CALL is the other spelling of the same gap, and it is worth its own row
    # because it is the one the corpus writes: `i = next(counter)`,
    # `i = len(xs)` — an expression the constant propagation cannot fold, and the
    # right answer for `i = 0` is still a guess.
    ("while_body_store_from_a_call_refused",
     "    i = sink()\n    while i < 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "a call's result is not a literal the preheader states"),
    # THE DISAGREEMENT, and it is the direction a constant propagation is most
    # likely to get wrong: the table is an INTERSECTION over the paths that
    # reach the header, so `i` bound to 0 on one arm and 5 on the other decides
    # nothing, however small both literals are. Reading either arm's value here
    # would answer for a program whose loop may or may not run.
    ("while_body_store_after_two_disagreeing_literals_refused",
     "    if n > 2:\n        i = 5\n    else:\n        i = 0\n"
     "    while i < 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "the two arms bind `i` to different literals, so nothing is decided"),
    # …and the same disagreement reached through a binding that is not a
    # statement at all: an augmented assignment reads the name, so it removes it
    # even though the arithmetic is only ever applied to a decided literal.
    ("while_body_store_after_an_augmented_binding_refused",
     "    i = 0\n    i += n\n    while i < 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "`i += n` reads `i`, so the table drops it"),
    # AND THE OPPOSITE DIRECTION, which is the one that could turn a refusal
    # into a wrong answer: a condition that is decidably FALSE on entry means
    # the body provably did NOT run, so the zero-iteration edge is the only
    # edge and the read is still unstored. This row is what a second source of
    # evidence has to get right in BOTH senses — answering `True` from the
    # preheader without asking `_literal_truth`'s False case would accept a
    # program that reads a register nobody wrote.
    ("while_body_store_when_the_condition_is_false_on_entry_refused",
     "    i = 0\n    while i > 3:\n        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "`i > 3` with `i = 0` is false on entry, so the body never runs"),
    # The zero-iteration edge is also what a `break` on the first iteration
    # relies on being about the CONDITION rather than about the preheader:
    # here the body provably runs, but `break` on its first pass is a path to
    # the join that never reaches the store.
    ("while_body_store_with_a_break_on_the_first_pass_refused",
     "    i = 0\n    while i < 3:\n        if n > 2:\n            break\n"
     "        t = 1\n        i = i + 1\n"
     "    return t\n", "refuse",
     "the body runs, but a `break` before the store reaches the join"),
    # ── `if <constant true>:` IS NOT A BRANCH ─────────────────────────────
    #
    # Every row above that the analysis REFUSES is one where CPython raises, and
    # the file's oracle checks that in both directions — so a rule that over-
    # refuses cannot pass this table silently.  This group is the other
    # direction: four rows this table could not have contained before
    # 2026-10-05, because the analysis refused all of them, and CPython raises
    # for NONE of them.  `if True:` is not a branch, so a store inside the guard
    # dominates everything after it and the `else` arm — which never runs —
    # contributes nothing to the join.  The refusal's own sentence said
    # "CPython raises UnboundLocalError for that program", so it asserted a
    # falsehood, not merely a coarse answer.
    #
    # Found by metamorphic testing, not by this table: `tools/formal_metamorph.py`
    # wraps a statement in `if True:` and compares the two builds, and 8 of 30
    # programs of a `calls` sweep came out as `TWIN-DIVERGES` — one machine
    # lowered the original and refused the twin.
    ("if_true_guard_is_not_a_branch_ok",
     "    if True:\n        x = 5\n    return x\n", "ok"),
    # The read is inside ANOTHER branch, which is the shape that needs the join
    # after the guard to keep the store: the header's join intersected the
    # guard's arm with the straight-line fall-through, which carries none.
    ("if_true_guard_store_dominates_a_branched_read_ok",
     "    if True:\n        x = 5\n    if n > 2:\n        return x\n"
     "    return 0\n", "ok"),
    # The integer spelling, which is the one the generated corpus writes (`if
    # (1):`) and which the same rule decides.  `formal/model.py`'s
    # `_literal_truth` gained the bare-literal arm for it.
    ("if_integer_literal_guard_is_not_a_branch_ok",
     "    if 1:\n        x = n + 1\n    return x\n", "ok"),
    ("if_negative_integer_literal_guard_is_not_a_branch_ok",
     "    if -1:\n        x = 5\n    return x\n", "ok"),
    # The same folded literal on the LOOP side, and this one is a refusal that
    # was MISSING rather than one that was spurious — the other direction, and
    # the reason the negation fold belongs in `_cfg_int_literal` rather than in
    # the one caller that had it.  `_range_is_nonempty` could already fold
    # `UnaryOp('-', IntLiteral(1))`; the preheader's literal table could not, so
    # `k = -1` bound nothing and `range(k)` was undecidable, and an UNBOUND
    # loop target read after the loop was licensed.  CPython raises
    # `UnboundLocalError` for every value of `n` here (`range(-1)` is empty),
    # so master's `ok` was a wrong answer waiting for a program that printed it.
    ("for_range_bound_decided_negative_refused",
     "    k = -1\n    for i in range(k):\n        sink(i)\n    return i\n",
     "refuse",
     "`range(-1)` is empty, and a decided bound is what says so"),
    # …and the direction that keeps it from becoming a licence: the same table
    # with a bound that provably yields items still binds the target.
    ("for_range_bound_decided_positive_ok",
     "    k = 3\n    for i in range(k):\n        sink(i)\n    return i\n", "ok"),
    # …and the two directions the guard rule must NOT have bought, which is what
    # keeps it a rule rather than a relaxation.  `if True:` is not dead code, so
    # a read inside it is still unstored; and `if False:` really does store
    # nothing, so the join loses the name and the read after it refuses.
    ("read_inside_a_true_guard_refused",
     "    if True:\n        sink(x)\n        x = 1\n    return 0\n",
     "refuse",
     "the guard is not dead code, so the read is still unstored"),
    ("if_false_guard_store_then_read_refused",
     "    if False:\n        x = 5\n    return x\n", "refuse"),
    ("while_true_body_store_ok",
     "    while True:\n        t = 1\n        break\n    return t\n", "ok"),
    ("while_literal_true_body_store_ok",
     "    while 1 < 2:\n        t = 1\n        break\n    return t\n",
     "ok"),
    ("while_literal_false_body_store_refused",
     "    while 2 < 1:\n        t = 1\n    return t\n", "refuse"),
    ("while_condition_read_is_a_read",
     "    i = 0\n    while i < 3:\n        i = i + 1\n"
     "    return i\n", "ok"),
    # A `break` out of ONE arm: the path that falls out of the loop with the
    # condition false reaches the join without the store, and CPython raises
    # there. The row below it is what makes both paths store.
    ("break_in_one_arm_refused",
     "    for i in range(3):\n        if n:\n            p = 1\n"
     "            break\n    return p\n", "refuse"),
    ("break_and_else_arm_both_store_ok",
     "    for i in range(3):\n        if n:\n            p = 1\n"
     "            break\n        else:\n            p = 2\n"
     "    return p\n", "ok"),
    # A `continue` is a jump to the NEXT iteration, not an exit, so it is not a
    # path to the join — and the store beside it still does not dominate.
    ("continue_is_not_an_exit",
     "    for i in range(3):\n        if n:\n            continue\n"
     "        p = 1\n    return p\n", "refuse"),
    # The loop's `else` clause runs when the loop finished without a `break`,
    # INCLUDING when the iterable was empty, so an empty `range(0)` still
    # reaches it — and a store in the BODY is then on no path at all.
    ("loop_else_is_reached_by_an_empty_loop",
     "    for i in range(0):\n        p = 1\n    else:\n        pass\n"
     "    return p\n", "refuse"),
    # Nested loops: the inner header's `for` target is defined for the outer
    # body, and the outer target for everything after both.
    ("nested_loop_targets_ok",
     "    for i in range(3):\n        for j in range(3):\n"
     "            if j:\n                break\n    return i + j\n", "ok"),
    ("inner_target_read_after_outer_refused",
     "    for i in range(n):\n        for j in range(3):\n            pass\n"
     "    return j\n", "refuse"),

    # ── the loop is the LAST STATEMENT: the case every row above dodged ────
    #
    # Every loop row in this file has a statement AFTER the loop — a `return t`,
    # a `return p` — and that is not a style choice, it is what hid a wrong
    # refusal. `_build_cfg` used to attach `run`'s return value to the ENTRY
    # block's successors, and what `run` returns is "the blocks control leaves
    # the FUNCTION by". So when the last statement is a loop, those blocks ARE
    # the loop's header and its latch, and they acquired a second, false
    # predecessor: the entry. A definitely-stored fixpoint intersects over
    # predecessors, so the header's IN became `{parameters}` instead of
    # `{…, x}`, and every name stored before the loop looked unstored inside it.
    #
    # The refusal was not merely coarse — it asserted a falsehood:
    # `_p_alt` in `formal/hostmods/re.mojo` stores `pend = entry` at line 1397
    # and reads it at 1401, and the message said CPython raises
    # `UnboundLocalError` for the program. It does not. That one refusal is
    # what `sweep:repo-b` measured as `codegen/dependency` on two repo files
    # that import `re`, and `test_re_formal.py` went from 6 of 264 checks to
    # 994 of 1008 when it was removed.
    #
    # So: the read is inside the loop and the store is before it, and CPython
    # runs this for every probe value.
    ("store_before_a_trailing_while_ok",
     "    x = n + 1\n"
     "    while 1:\n"
     "        if x > 3:\n"
     "            return x\n"
     "        x = x + 1\n", "ok"),
    ("store_before_a_trailing_for_ok",
     "    total = 0\n"
     "    for i in range(3):\n        total = total + i\n"
     "    return total\n", "ok"),
    # THE DIRECTION THAT MATTERS MOST, and the reason this is a fix and not a
    # relaxation: the trailing loop must not make the analysis STOP refusing.
    # Here the store is in one arm of an `if` that precedes the loop, so the
    # path where `n <= 2` reaches the read with nothing stored, and CPython
    # raises `UnboundLocalError` there. A "fix" that dropped the entry edge
    # carelessly — or that turned the header's IN into a union — would pass the
    # two rows above and fail this one.
    ("one_arm_store_before_a_trailing_loop_still_refused",
     "    if n > 2:\n        x = 1\n"
     "    while 1:\n"
     "        if x > 3:\n"
     "            return x\n"
     "        x = x + 1\n", "refuse"),
    # …and the same for `for`, where the header's own exit edge (`range(3)`
    # provably runs the body once) is the path that must not wash the
    # pre-loop store out.
    ("one_arm_store_before_a_trailing_for_still_refused",
     "    if n > 2:\n        total = 1\n"
     "    for i in range(3):\n        total = total + i\n"
     "    return total\n", "refuse"),
    # A `while` whose condition is DECIDABLE on entry is the shape the row
    # `while_body_store_refused` above says the analysis must not refuse; with
    # the loop trailing there is no statement after it to hide behind, so this
    # is the decidable-condition case in its own right.
    ("decidable_while_condition_trailing_ok",
     "    x = n + 1\n"
     "    while 1 < 2:\n"
     "        if x > 3:\n"
     "            return x\n"
     "        x = x + 1\n", "ok"),
    # …and an UNDECIDABLE one still refuses, which is the row that keeps the
    # previous fix's limit in place rather than quietly widened by this one.
    ("undecidable_while_condition_trailing_refused",
     "    if n > 2:\n        t = 1\n"
     "    while n > 0:\n"
     "        if t > 3:\n"
     "            return t\n"
     "        t = t + 1\n    return t\n", "refuse"),

    # ── `try`: the arms are a SET, and `finally` is reached from all of them ──
    ("every_handler_stores_ok",
     "    try:\n        p = 1\n    except ValueError:\n        p = 2\n"
     "    return p\n", "ok"),
    # A handler that stores nothing. This row was `one_handler_stores_refused`
    # and asserted a REFUSAL, deliberately: the rule it pinned treated an arm as
    # a path to the join, and a path that stores nothing made
    # `try: p = 1 / except: pass / return p` a read before any store — a
    # program CPython runs, refused with a sentence claiming CPython raises
    # `UnboundLocalError` for it.
    #
    # Both halves of that refusal were false, and the premise they rested on —
    # "nothing in the graph says the handler will not run" — is answered by the
    # emitter: nothing CAN run it. `_emit_try` in both backends skips the arms
    # and `RaiseStmt` flushes the pending `finally` clauses and then `exit(1)`s,
    # so the graph walked a path no image has. The CFG does not walk the arms
    # now, and `model.refuse_dropped_handler_arm` refuses an arm with a body
    # before this walk is asked, so the "wrong way round" this row was
    # protecting against — reporting an `except: p = 2` as a store — is refused
    # BY NAME rather than analysed. The document this row's comment used to cite
    # (`“FORMAL_except_arm_is_never_emitted: a `try`'s handler is dropped, silently”`) is deleted with its fix;
    # `refuse_dropped_handler_arm` is what it became.
    ("one_handler_stores_nothing_is_not_a_path_that_stores_nothing",
     "    try:\n        p = 1\n    except ValueError:\n        pass\n"
     "    return p\n", "ok"),
    ("try_else_and_handler_ok",
     "    try:\n        p = 1\n    except ValueError:\n        p = 2\n"
     "    else:\n        p = 3\n    return p\n", "ok"),
    # ── a `try`'s `else` runs ONLY when the body completed ─────────────────
    # The two rows below are the fix that `try_else_and_handler_ok` could not
    # see, because there every arm stores and the answer is "ok" whichever way
    # the clause is reached. `else` is entered from the HEADER (so it is one more
    # arm of the try, hanging off `t.index`) and the header reaches it on
    # exactly the path the language SKIPS it — the one where the body raised. So
    # every name the body stores lost its dominance inside `else`, and a program
    # CPython runs was refused with a sentence claiming CPython raises
    # `UnboundLocalError` for it.
    #
    # Measured on `test_struct_formal.py:603`, where `out = build_module_dylib(…)`
    # is in the `try` and `os.path.isfile(out)` is in the `else` — the ordinary
    # "build it, and check it only on the path that succeeded" shape, which is
    # what `try/except/else` is FOR.
    ("try_else_clause_runs_only_when_the_body_completed_ok",
     "    try:\n        p = 1\n    except ValueError:\n        pass\n"
     "    else:\n        sink(p)\n    return 0\n", "ok"),
    # …and the store still has to dominate INSIDE the clause: a store in only
    # one arm of the body is not a dominating store, and `else` reads it. This
    # is the row that says the fix removed an edge rather than the check.
    ("try_else_clause_still_refuses_an_unstored_read",
     "    try:\n        if n:\n            p = 1\n    except ValueError:\n"
     "        pass\n    else:\n        sink(p)\n    return 0\n", "refuse"),
    # ── a `finally` and every point the body LEAVES EARLY ──────────────────
    # The clause runs on every way out, including an exception, and that one
    # path is not one of the arms — so it was modelled separately, as a fallback
    # used when the body has no fall-through exit, and it pointed at the try's
    # HEADER. The header is not a point that can raise: nothing in `try:`
    # evaluates anything before the body, so the earliest point that can is the
    # body's first block, and a store there dominates the clause. This is the
    # "build it, and clean up whatever happened" shape
    # (`tools/mem_slope.py:180` is the measured refusal: `exes = []` in the
    # body, `for e in exes: unlink(e)` in the `finally`).
    ("try_finally_clause_reads_what_the_body_stored_ok",
     "    try:\n        exes = []\n        sink(n)\n        return 0\n"
     "    finally:\n        sink(exes)\n", "ok"),
    # …and a name bound LATER in the body is not in the clause's IN set: the
    # clause is emitted at every point the body leaves early (`_flush_pending_
    # finally` walks the pending frames at the `return`/`raise`/`break`/
    # `continue` site), so it reads whatever the register held at THAT point.
    ("try_finally_clause_still_refuses_a_later_store",
     "    try:\n        p = 1\n        if n:\n            q = 2\n"
     "    finally:\n        sink(q)\n    return 0\n", "refuse"),
    ("finally_store_dominates_ok",
     "    try:\n        return 1\n    finally:\n        p = 1\n", "ok"),
    ("finally_store_then_read_ok",
     "    try:\n        pass\n    finally:\n        p = 1\n"
     "    return p\n", "ok"),
    # The body raises on every path, so the statement after the `try` is only
    # reachable through the `finally` — and the `finally` does not store.
    ("finally_does_not_store_refused",
     "    try:\n        pass\n    finally:\n        pass\n"
     "    return p\n", "refuse"),
    # ── the rule that replaced "the body may have raised", in both directions ──
    #
    # The predecessor rule used to be `arm_exits or [body_first]` — the arms'
    # fall-through, or the body's FIRST block when the body had no fall-through
    # at all — and the reason it gave was an EXCEPTION. This backend has none:
    # `_emit_try` skips the handler arms and `RaiseStmt` flushes the pending
    # finallys and then `exit(1)`s, so that path does not exist in the emitted
    # image at all.
    #
    # What DOES exist is the early-exit flush, and the row below is the program
    # it hid: `body_exits` is non-empty here (the `if`'s false arm falls
    # through), so the old rule added NO edge and the build accepted it. The
    # arm64 image ran it as
    #
    #     8432255232        # sink's argument: a word nobody wrote
    #     exit 100          # CPython: UnboundLocalError, exit 1
    #
    # which is the worst outcome this path has — right-looking, exits 0, and the
    # number changes with the build. `test_formal_run.py` carries the same
    # program as a `refuse:` row on both architectures.
    ("finally_clause_runs_at_every_point_the_body_leaves_early_refused",
     "    try:\n        if n > 0:\n            return 100\n        v = 7\n"
     "    finally:\n        sink(v)\n    return 0\n", "refuse"),
    # …and the inverse, which is the direction a fix like this can get wrong:
    # when the clause's only entries are points that HAVE stored the name, it
    # is a dominating store and the check must stay silent. The `return 0` is
    # after `v = 7` on every path, so the clause reads a bound name.
    ("finally_after_every_store_is_still_ok",
     "    try:\n        v = 7\n        if n > 0:\n            return 100\n"
     "        return 0\n    finally:\n        sink(v)\n", "ok"),
    # …and the same clause when NO body path falls through, which is where the
    # copies come from alone. `arm_exits` is empty here, so a rule that ran the
    # clause only from the fall-through would not emit a copy at all and would
    # miss this; the two `return`s are the only entries, and one of them is
    # before the store.
    ("finally_is_still_checked_when_no_body_path_falls_through_refused",
     "    try:\n        if n > 0:\n            return 1\n        v = 7\n"
     "        return 0\n    finally:\n        sink(v)\n", "refuse"),
    # A `break` that ESCAPES the try flushes the clause (`_flush_pending_
    # finally(self._loops[-1]["fin_depth"])` with the try's frame below that
    # depth), and it does so before the store — so the clause reads `v` unbound
    # for `n == 0`, which is the one probe value that breaks out on the first
    # iteration.
    ("break_out_of_the_try_reaches_the_clause_refused",
     "    for i in range(3):\n        try:\n            if n > 0:\n"
     "                break\n            v = 7\n        finally:\n"
     "            sink(v)\n    return 0\n", "refuse"),
    # …and a `break` out of a loop the BODY opened does not: control stays
    # inside the body and reaches the clause by falling through, past the store.
    # The row that says the two are not the same edge.
    ("break_inside_the_try_body_does_not_reach_the_clause_ok",
     "    try:\n        v = 7\n        for i in range(3):\n"
     "            if n > 0:\n                break\n        sink(n)\n"
     "    finally:\n        sink(v)\n    return 0\n", "ok"),
    # ── the clause's own fall-through, and the dead code after it ──────────
    # When neither the body nor the `else` can fall through, `_emit_try`
    # suppresses the clause's fall-through (`need_fallthrough = False`, once a
    # `return`/`raise` has flushed the frame) and the statement after the try
    # is DEAD. The old rule judged it on the state at the body's first block,
    # which refused `try: … total = … / finally: cleanup` then `print(total)`
    # on seven files of this repository — every one of them a program CPython
    # runs, because nothing ever reaches the `print`. `_definitely_stored`
    # top-initializes a block with no predecessor, so an empty `pending` here
    # answers it the safe way.
    ("dead_code_after_an_always_returning_try_is_not_a_refusal_ok",
     "    try:\n        total = 1\n        if n:\n            total = 2\n"
     "        return 0\n    finally:\n        sink(n)\n    return total\n",
     "ok"),
    # …and the LIVE version of the same shape: the body falls through, so the
    # clause is reached and `total` dominates it.
    ("a_fall_through_body_still_reaches_the_clause_ok",
     "    try:\n        total = 1\n        if n:\n            total = 2\n"
     "        sink(n)\n    finally:\n        sink(n)\n    return total\n",
     "ok"),
    # `except ... as e` binds `e` for the handler only. Treating it as defined
    # everywhere is the conservative direction (it can only ever hide a report,
    # never invent one), and this row is the pin for that decision.
    ("handler_binding_is_not_a_local_ok",
     "    try:\n        pass\n    except ValueError as e:\n"
     "        return 0\n    return 0\n", "ok"),
    ("except_star_stores_ok",
     "    try:\n        p = 1\n    except* ValueError:\n        p = 2\n"
     "    return p\n", "ok"),

    # ── `with`: the body is reached only through the item expression ───────
    ("with_body_store_dominates_ok",
     "    with sink(n) as s:\n        p = 1\n    return p\n", "ok"),
    ("with_item_read_before_store_refused",
     "    with sink(p) as s:\n        pass\n    return 0\n", "refuse"),
    ("with_alias_is_bound_in_body_ok",
     "    with sink(n) as s:\n        return s\n    return 0\n", "ok"),

    # ── `match`: a wildcard arm is irrefutable, and a missing one falls
    #    THROUGH to whatever follows, which is a path that stores nothing.
    ("match_wildcard_is_exhaustive_ok",
     "    match n:\n        case 0:\n            p = 1\n        case _:\n"
     "            p = 2\n    return p\n", "ok"),
    ("match_no_wildcard_refused",
     "    match n:\n        case 0:\n            p = 1\n        case 1:\n"
     "            p = 2\n    return p\n", "refuse"),
    ("match_capture_is_exhaustive_ok",
     "    match n:\n        case 0:\n            p = 1\n        case other:\n"
     "            p = 2\n    return p\n", "ok"),
    # A `case` with a `guard` is refutable however its pattern reads — the
    # guard is the source saying "this one might not match" — so the match
    # falls through to the code after it on a path that stores nothing.
    # CPython runs this particular program, because `case 0` takes n == 0
    # first and the guard is then always true; deciding that needs the
    # pattern-matching semantics rather than the graph, and the conservative
    # answer is the one that cannot hide a real defect.
    ("match_guarded_wildcard_refused",
     "    match n:\n        case 0:\n            p = 1\n"
     "        case _ if n:\n            p = 2\n    return p\n", "refuse",
     "a guarded case is treated as refutable, so the match can fall through"),
    ("match_wildcard_then_store_ok",
     "    match n:\n        case _:\n            p = 1\n"
     "    p = 2\n    return p\n", "ok"),
    # A `case` pattern that is a bare name nothing has bound is a CAPTURE in
    # this compiler (`fire_compiler.py`'s MatchStmt and
    # `myinterpreter.py`'s `execute_MatchStmt`), and a capture binds the
    # subject before the arm's body runs — the same shape as a `for` target and
    # a `with` alias, and the third of the three constructs that BIND BEFORE THE
    # VALUE they expose. The arm was refused for reading its own capture.
    ("match_capture_is_bound_in_its_own_arm_ok",
     "    match n:\n        case 0:\n            return 1\n        case other:\n"
     "            sink(other)\n    return 0\n", "ok"),
    # …and it is bound in THAT arm only. One case's capture is not in scope in
    # another's, which is why the names are a per-block `seed` and not more of
    # the match head's definitions: CPython raises here (`a` is not defined
    # anywhere in the harness, so `NameError`).
    ("match_capture_is_not_in_scope_in_another_arm_refused",
     "    match n:\n        case 0:\n            sink(a)\n        case other:\n"
     "            sink(other)\n    return 0\n", "refuse"),
    # THE ROW THAT PINS THE PER-ARM `seed`, and the reason it is not "add the
    # captures to the match head's definitions". Here the SECOND case is the one
    # that captures, and the first arm reads that name: the capture makes `a` a
    # local of `probe`, so CPython raises `UnboundLocalError` at `probe(0)`.
    # Put the captures on the head instead and `a` would be in scope in an arm
    # that never tried to bind it, which is the worse of the two errors — a
    # defect this analysis exists to find.
    ("a_later_case_capture_is_not_in_scope_in_an_earlier_arm_refused",
     "    match n:\n        case 0:\n            sink(a)\n        case a:\n"
     "            sink(a)\n    return 0\n", "refuse"),
    # A GUARD makes the case refutable however its pattern reads, so an EARLIER
    # case can match and the match then falls through to the code after it on a
    # path where the capture was never bound. (The guard failing does NOT undo
    # the binding — measured on CPython 3.11, `return other` after a
    # `case other if other > 5` returns the subject for every value — so the
    # path that matters is the one an earlier case takes, which is what this
    # body writes.) CPython raises `UnboundLocalError` there, because the
    # capture makes `other` a local of `probe`.
    ("match_guarded_capture_falls_through_to_a_read_refused",
     "    match n:\n        case 0:\n            sink(0)\n"
     "        case other if other > 5:\n            sink(other)\n"
     "    sink(other)\n    return 0\n", "refuse"),
    # The mirror of that row and the reason the capture is a per-arm `seed` and
    # not a match-wide definition: an EARLIER case matching means the capture
    # case is never tried, so a read after the match is a real defect even
    # though the match ends in an irrefutable capture. CPython raises
    # `UnboundLocalError` at `probe(0)` and `probe(1)`; `case other` alone is
    # not enough to make `other` dominate the join.
    ("match_capture_after_an_earlier_case_matched_refused",
     "    match n:\n        case 0:\n            sink(0)\n        case other:\n"
     "            sink(other)\n    sink(other)\n    return 0\n", "refuse"),
    # THE PIN that says `_match_case_binds` stops at a bare name on purpose.
    # `match` here is switch-style equality dispatch, not PEP 634 structural
    # pattern matching, so `case [a, b]` evaluates the list `[a, b]` and
    # compares it with `==`: `a` and `b` are READS. CPython binds them, so this
    # row is a deliberate divergence and not an oracle failure — which is
    # exactly the sort of row the fourth column exists for.
    ("match_sequence_pattern_binds_nothing_here_refused",
     "    match n:\n        case [a, b]:\n            sink(a + b)\n"
     "        case _:\n            return 0\n    return 0\n", "refuse",
     "`match` is equality dispatch in this compiler, so a pattern's "
     "sub-expressions are reads and not bindings — see `_match_case_binds`"),

    # ── `del`: removes a name from the definitely-stored set without storing
    #    anything, so a `del` on one path IS a read-before-store on the other.
    ("del_on_both_arms_then_store_ok",
     "    p = 1\n    if n:\n        del p\n    else:\n        del p\n"
     "    p = 2\n    return p\n", "ok"),
    ("del_then_read_refused",
     "    p = 1\n    del p\n    return p\n", "refuse"),
    ("del_on_one_arm_refused",
     "    p = 1\n    if n:\n        del p\n    return p\n", "refuse"),
    # `del` on an unstored name reads it, which is this same defect.
    ("del_of_unstored_refused",
     "    del q\n    return 0\n", "refuse"),

    # ── `return` / `raise` terminate: nothing after them is reached ────────
    ("code_after_return_is_unreachable_ok",
     "    return 0\n    p = 1\n    return p\n", "ok"),
    # A `raise` TERMINATES: nothing after it is reached, so a store after it
    # is a store on the only path that arrives there. With no `else` the `if`'s
    # false edge is the second path, and it reaches the same store.
    ("raise_terminates_and_the_false_edge_still_stores_ok",
     "    if n:\n        raise ValueError()\n    p = 1\n    return p\n",
     "ok"),
    # Code after a `raise` is unreachable, and an unreachable block keeps every
    # name: there is nothing to read an unstored value. The walk reports only
    # what a REACHABLE read would have to mean, which is the same top-
    # initialization the fixpoint uses and the reason it is the safe direction.
    ("code_after_raise_is_unreachable_ok",
     "    raise ValueError()\n    return q\n", "ok"),

    # ── THE ENTRY BLOCK MUST NOT HAVE A SECOND SUCCESSOR ──────────────────
    #
    # `_build_cfg` used to end with `entry.succs += run(body, …)`, i.e. an edge
    # from the function's ENTRY block to whichever block the body's last
    # statement falls out of. Every one of those blocks is already reachable —
    # the body was emitted with the entry as its pending predecessor — so the
    # extra edge was a path from function entry to the final join that passes
    # through nothing the body stores, and the fixpoint's intersection over
    # that join's predecessors threw the body's definitions away.
    #
    # The refusal it produced named CPython's `UnboundLocalError` for programs
    # CPython runs, and it fired on 54 functions across 26 files of
    # `std/{builtin,collections,memory,algorithm,bit}` alone — including
    # `_heapify_up`/`_heapify_down` in `collections/binary_heap.mojo` and every
    # one of `builtin/sort.mojo`'s five sort helpers, each of which stores the
    # name on the only path there is.
    #
    # The edge only appeared when the body FALLS OFF THE END — `run` returns
    # `[]` for a body whose last statement is a `return` or a `raise`, and then
    # there is nothing to add — so the three rows below all end in an
    # expression statement rather than a `return`, which is also the shape
    # every one of the real refusals has. The refusal rows above are what keep
    # the fix from being a loosening: the entry edge was the only spurious
    # edge, and the loop HEAD's edge to the join is still there.
    ("store_before_a_loop_then_read_after_it_ok",
     "    q = 1\n    while n > 0:\n        n = n - 1\n    sink(q)\n", "ok"),
    ("store_before_a_branch_then_read_after_it_ok",
     "    q = 1\n    if n:\n        q = 2\n    sink(q)\n", "ok"),
    ("for_target_is_stored_for_its_own_body_ok",
     "    for i in range(n):\n        sink(i)\n", "ok"),

    #
    # The same edge, from the other end: the block that falls OFF THE END is
    # what `run` returns, so a body's last statement being a loop, a branch, a
    # `with` or a `try` is what gives `run` something to attach.  A trailing
    # `for` is the shape that reached the corpus, because the loop's LATCH is a
    # fall-through whenever the loop is the last statement: every read of a
    # loop target inside the body of a trailing loop was refused.  This is
    # `formal/arm64.py`'s `Assembler.resolve_extern` — `for sym_name, pos,
    # instr_len, kind in self.extern_refs:` then `if sym_name not in
    # target_addrs:` — which put the whole of `formal/` behind one function's
    # codegen gap.
    # ── the LAST statement of the body: where control LEAVES the function ─
    # Every case above ends in `return`, which is why none of them found this.
    # `_build_cfg` used to attach `run`'s return value — the blocks that fall
    # OFF THE END of the body — to `entry.succs`, inventing an edge from the
    # entry block (whose OUT set is only the parameters the CALLER stores) to
    # every block the function can end in. The fixpoint intersects
    # predecessors, so the entry's empty set threw away everything the body had
    # stored and every read at the end of a function was reported.
    #
    # A trailing `for` is the shape that reached the corpus, because the loop's
    # LATCH is a fall-through whenever the loop is the last statement: every
    # read of a loop target inside the body of a trailing loop was refused. This
    # is `formal/arm64.py`'s `Assembler.resolve_extern` —
    # `for sym_name, pos, instr_len, kind in self.extern_refs:` then
    # `if sym_name not in target_addrs:` — which put the whole of `formal/`
    # behind one function's codegen gap.
    ("trailing_for_target_read_in_if_ok",
     "    for i in range(n):\n        if i:\n            sink(i)\n", "ok"),
    # The discriminator: a trailing loop whose BODY stores and whose store is
    # read AFTER it is a real defect (`range(0)` reaches the read), and it must
    # still be refused. This is the row that says the fix removed a false
    # refusal rather than weakening the rule.
    ("trailing_for_body_store_read_after_refused",
     "    for i in range(n):\n        t = i\n    sink(t)\n", "refuse"),
    ("trailing_if_else_both_arms_then_read_ok",
     "    if n:\n        p = 1\n    else:\n        p = 2\n    sink(p)\n", "ok"),
    ("trailing_with_body_store_then_read_ok",
     "    with sink(n) as s:\n        p = 1\n    sink(p)\n", "ok"),
    ("trailing_try_all_arms_store_then_read_ok",
     "    try:\n        p = 1\n    except ValueError:\n        p = 2\n"
     "    sink(p)\n", "ok"),
    # A trailing `while` is NOT in the `ok` group, and that asymmetry is the
    # shape of the real rule rather than an inconsistency in it: the loop body
    # is not guaranteed to run, so `p` is genuinely unbound at `n == 0`. The
    # bound is explicit so CPython terminates for every probe value.
    ("trailing_while_body_store_then_read_refused",
     "    i = 0\n    while i < n:\n        p = 1\n        i = i + 1\n"
     "    sink(p)\n", "refuse"),
    ("trailing_store_then_read_ok",
     "    p = 1\n    sink(p)\n", "ok"),
    ("trailing_unstored_read_refused",
     "    sink(q)\n", "refuse"),
    ("trailing_for_after_if_join_refused",
     "    if n:\n        p = 1\n    for i in range(n):\n        sink(i)\n"
     "    sink(p)\n", "refuse"),

    # ── names the check must NOT ask about ───────────────────────────────
    # A comprehension's target is bound inside its own scope, so a read of it
    # is not a read of an unstored local — the row a flat node walk gets
    # wrong, and it was wrong here: the first version of the check refused it.
    ("comprehension_target_ok",
     "    return [i + 1 for i in range(3)]\n", "ok"),
    # A `global` moves the storage out of the frame entirely, so this check
    # must not ask about the name. CPython's own answer here is a NameError,
    # which is a different question — name resolution, owned by
    # `check_module_symbols` — and reporting it from here would be a second
    # and worse message about the same name.
    ("global_declaration_ok",
     "    global p\n    return p\n", "ok",
     "a `global` name's storage is not this frame's; CPython's NameError is a "
     "name-resolution question this check does not own"),
    ("nested_def_with_its_own_params_ok",
     "    def inner(k):\n        return k + 1\n    return inner(n)\n", "ok"),
    # A nested definition's body is a DIFFERENT frame with its own parameters,
    # and its locals are not this function's. Walking it against this
    # function's store set is how a local of the inner function got reported
    # against the outer frame.
    ("nested_def_is_another_frame_ok",
     "    def inner():\n        m = 1\n        return m\n"
     "    return inner()\n", "ok"),
# ── the TWO shapes a trailing statement can take ───────────────────────
    # One defect, `_build_cfg` adding its `run`'s return value to the ENTRY
    # block's successors, so the entry pointed at a block at the END of the
    # body as well as the first — a path the source does not have. The fixpoint
    # intersects a join's IN over its predecessors and the entry's OUT is only
    # the parameter names, so every local stored before the trailing statement
    # dropped out of that statement's own regions and a read there looked
    # unstored. The check `ENTRY_SHAPES` below pins the graph itself; the two
    # groups here pin the two shapes a LAST statement can have when the edge had
    # something to attach to, which is what makes the hole invisible in every
    # case above (they all end in `return`, and the `ReturnStmt` arm makes `run`
    # return `[]`).

    # ── (a) the LAST statement is an expression, not a control-flow statement
    # Every case above ends in `return`, which is why this hole survived: the
    # `ReturnStmt` arm makes `_build_cfg`'s `run` return `[]`, so the entry
    # block's extra edge had nothing to attach to. A function whose last
    # statement is `print(n)` or a bare call is ordinary, and the entry block
    # was given a second, fictitious edge straight to that final block — so the
    # fixpoint intersected the body's whole path with the entry's OUT set (the
    # parameter seed, and nothing else) and any name the body stored
    # unconditionally read as never stored. It refused five `struct.pack`
    # programs in `test_struct_formal.py` for `n = 0` three lines above the
    # `print(n)`.
    ("tail_expression_statement_ok",
     "    q = 1\n    sink(q)\n", "ok"),
    # The shape that actually fired: a loop whose body may never run, and a
    # store BEFORE it, then a read in the trailing expression statement.
    ("tail_expression_after_loop_ok",
     "    n = 0\n    i = 0\n    while i < 3:\n        n = n + i\n"
     "        i = i + 1\n    sink(n)\n", "ok"),
    # The same trailing statement with a store in only ONE arm is still a real
    # defect, so the fix is not a blanket "the entry edge goes away" — this is
    # the row that says the analysis still refuses here.
    ("tail_expression_only_arm_store_refused",
     "    if n:\n        p = 1\n    sink(p)\n", "refuse"),
    ("tail_expression_after_a_returning_if_ok",
     "    q = 1\n    if n:\n        return 0\n    sink(q)\n", "ok"),
    ("tail_expression_after_try_finally_ok",
     "    q = 1\n    try:\n        return 0\n    finally:\n        pass\n"
     "    sink(q)\n", "ok"),

    # ── (b) the LAST statement is itself a control-flow statement ───────────
    # `_build_cfg` used to add its `run`'s return value to the ENTRY block's
    # successors, which asserted a path from the function's first instruction
    # into the tail of the body. The fixpoint pays for that edge, because the
    # entry's OUT is only the parameter names: any region the trailing control
    # statement opened had its IN intersected with the parameters, so every
    # local stored before the statement dropped out of it and a read inside that
    # statement's own arms looked unstored. Every program in this group is
    # ordinary and every one of them was REFUSED.
    #
    # Measured on the corpus, not only here: it is what `re.mojo`'s `_p_alt`
    # was reported for, whose `while 1:` is its last statement and which says
    # `pend = entry` three lines above the read it was reported for. Taking `re`
    # out of the backend takes out every file that imports it.
    #
    # The shape is not "a loop reads a local" — it is TWO conditions together:
    # the body's LAST statement is a control-flow statement, AND at least one
    # path FALLS OUT of it. The second half is not a detail: `run` returns []
    # when every arm of the trailing statement terminates (`return`, `raise`,
    # `break` all give no fall-through exit), so there is nothing to edge the
    # entry to and the bug cannot fire. A body whose trailing `if` returns from
    # both arms builds today and built before the fix, which is measured and is
    # pinned below — a rule stated only in its coarse form sends the next reader
    # to a program it does not reproduce on.
    #
    # Adding a statement AFTER the loop is the smallest thing that hides it,
    # which is exactly the accidental difference between this group and the
    # ones above it — and the same accident makes group (a) invisible to (b).
    ("trailing_while_ok",
     "    p = 1\n    while n:\n        q = p\n        n = n - 1\n", "ok"),
    # `while 1:` is the shape the corpus uses most (a loop whose exit is a
    # `break` or a `return`), and it is a separate CFG path because the loop
    # always runs at least once.
    ("trailing_while_true_ok",
     "    p = 1\n    while 1:\n        q = p\n        n = n - 1\n        "
     "if n < 0:\n            break\n", "ok"),
    ("trailing_for_ok",
     "    p = 1\n    for i in range(n):\n        q = p\n", "ok"),
    ("trailing_if_ok",
     "    p = 1\n    if n:\n        q = p\n", "ok"),
    ("trailing_if_else_ok",
     "    p = 1\n    if n:\n        q = p\n    else:\n        r = p\n", "ok"),
    ("trailing_try_ok",
     "    p = 1\n    try:\n        q = p\n    except:\n        r = p\n", "ok"),
    ("trailing_match_ok",
     "    p = 1\n    match n:\n        case 0:\n            q = p\n", "ok"),
    ("trailing_with_ok",
     "    p = 1\n    with sink(n) as s:\n        q = p\n", "ok"),
    # And the same bodies still REFUSE when the name really is unstored: the
    # fix removed an edge that asserted a path the source does not have, not
    # the check itself.
    ("trailing_control_flow_still_refuses_an_unstored_read",
     "    while n:\n        q = q\n        n = n - 1\n", "refuse"),
    ("trailing_control_flow_still_refuses_one_arm_store",
     "    if n:\n        p = 1\n    else:\n        q = p\n", "refuse"),
    # The OTHER direction of the rule's second condition: a trailing control
    # statement whose every arm TERMINATES produced no fall-through exit, so
    # the entry had nothing spurious to point at and the old code refused
    # nothing. Pinned so the rule is not restated in its coarse form.
    ("trailing_if_whose_arms_all_return_is_the_other_shape",
     "    p = 1\n    if n:\n        return p\n    return 0\n", "ok",
     "every arm terminates, so `run` returns [] and there is no spurious entry "
     "edge to remove — this is the case the coarse form of the rule gets wrong"),
    # ── (c) a function that FALLS OFF THE END after a LOOP ─────────────────
    # Group (a) covers a fall-off-the-end whose tail is straight-line and (b)
    # one whose tail is the control-flow statement itself.  This is the shape
    # the corpus uses most and neither group reproduces: a loop that may
    # `break` or run to its own end, then a trailing CALL whose result is
    # discarded — a mutator that leaves its result in the array, which is
    # ordinary code and is what `std/collections/binary_heap.mojo`'s
    # `_heapify_up` is.  `_build_cfg` gave the ENTRY block an edge to that last
    # block, so every store in the body stopped dominating the read after the
    # loop and correct stdlib Mojo was reported as an `UnboundLocalError` the
    # program does not have.  `struct_check` below is the structural pin; these
    # rows are the behavioural one, and the first is `_heapify_up` reduced to
    # its shape.
    ("fall_off_the_end_after_a_loop_break_ok",
     "    t = 1\n    while n > 0:\n        if t > 2:\n            break\n"
     "        n = n - 1\n    print(t)\n", "ok"),
    ("fall_off_the_end_after_a_for_break_ok",
     "    t = 0\n    for i in range(3):\n        if i:\n"
     "            break\n    print(t)\n", "ok"),
    ("fall_off_the_end_after_an_if_ok",
     "    t = 1\n    if n:\n        p = 2\n    print(t)\n", "ok"),
    ("fall_off_the_end_inside_a_try_ok",
     "    t = 1\n    try:\n        p = 2\n    except ValueError:\n"
     "        p = 3\n    print(t)\n", "ok"),
    # …and the check must not have been weakened into silence to get there.
    # The last block still INTERSECTS the paths that reach it: a store in one
    # arm of an `if` is not a dominating store, and this program raises
    # `UnboundLocalError` at `probe(0)`, so it is still a refusal.
    ("fall_off_the_end_store_in_one_arm_still_refused",
     "    if n:\n        q = 1\n    print(q)\n", "refuse"),
    ("fall_off_the_end_del_on_one_arm_still_refused",
     "    t = 1\n    if n:\n        del t\n    print(t)\n", "refuse"),
    ("fall_off_the_end_read_of_nothing_stored_still_refused",
     "    if n:\n        pass\n    print(q)\n", "refuse"),

    # ── THE SAME CONDITION, TESTED TWICE ───────────────────────────────────
    # `“read-before-store: the shapes that still decide wrongly”`'s residual 2, and the
    # shape a "definitely stored" fixpoint over a CFG cannot see on its own:
    # the join after the first `if` intersects the arm that stores with the arm
    # that does not, so the name drops out — and the second `if` is exactly
    # where it is read. The program is correct: the condition is assigned once
    # and never reassigned, so every path that reaches the second test passed
    # the first.
    #
    # What makes the read safe is an IMPLICATION rather than a fact about the
    # name: on every path where the condition held, the first arm stored it.
    # The false edge of the first `if` contributes nothing to that (it is
    # vacuous there, not falsifying), which is the one step of the meet that a
    # narrower reading gets wrong, and every `ok` row below is a step that would
    # fail without it.
    ("same_condition_twice_ok",
     "    is_tuple = n > 3\n    if is_tuple:\n        t = 1\n"
     "    if is_tuple:\n        print(t)\n", "ok"),
    # The same with a COMPARISON rather than a name, because the key is the
    # condition's canonical form and not "a name that was tested".
    ("same_comparison_twice_ok",
     "    if n > 3:\n        t = 1\n    if n > 3:\n        print(t)\n", "ok"),
    # …and with a NEGATION, which is a DIFFERENT key rather than the same fact
    # with the polarity flipped: `if not c:` twice correlates with itself.
    ("same_negated_condition_twice_ok",
     "    if not n:\n        t = 1\n    if not n:\n        print(t)\n", "ok"),
    # The guard that says what the first row does NOT need: an arm that never
    # ran. CPython raises at probe(1), and the second test is the only place the
    # read can happen, so a rule that let the ELSE arm inherit the implication
    # would wave this through.
    ("the_else_arm_of_the_first_test_does_not_inherit_refused",
     "    if n > 3:\n        t = 1\n    else:\n        print(t)\n", "refuse"),
    # A WRITE to the condition between the two tests kills the implication, and
    # this one is sharp rather than merely conservative: `n = 9` makes the
    # second test true for a probe value whose first test was false, so CPython
    # raises at probe(0) and the analysis has to agree.
    ("a_write_to_the_condition_kills_the_implication_refused",
     "    if n > 3:\n        t = 1\n    n = 9\n    if n > 3:\n"
     "        print(t)\n", "refuse"),
    # A CALL is not a trackable condition, and this case is where CPython and
    # the analysis can be made to agree rather than merely to differ: the call
    # counts, so the second test is true where the first was false and the read
    # raises. A rule that keyed a fact on `bump()` would license this read and
    # hand a program a number its source never says.
    ("a_call_condition_is_not_a_fact_refused",
     "    hits = [0]\n"
     "    def bump():\n"
     "        hits[0] = hits[0] + 1\n"
     "        return hits[0] == 2\n"
     "    if bump():\n        t = 1\n"
     "    if bump():\n        print(t)\n", "refuse"),
    # A LOOP BODY runs only when the condition held, and the loop's own join
    # does not: this may run zero times, so the fact does not escape the body.
    # CPython raises at probe(0).
    ("a_loop_body_fact_does_not_escape_to_the_join_refused",
     "    while n > 0:\n        t = 1\n        break\n    print(t)\n", "refuse"),
    # An `elif` arm knows the first test FAILED, so the implication does not
    # apply in it. The arm is unreachable in CPython — an `elif` whose condition
    # repeats the `if`'s never runs — so CPython never raises and the analysis's
    # refusal is the safe direction rather than a disagreement about a program
    # that computes something. Stated as a divergence because that is what it
    # is: this analysis refuses dead code the CFG still has an edge for.
    ("an_elif_of_the_same_condition_does_not_inherit",
     "    if n > 3:\n        t = 1\n    elif n > 3:\n        print(t)\n", "refuse",
     "the elif arm is unreachable in CPython (its condition repeats the if's), "
     "so CPython raises for no probe value; the analysis refuses it because the "
     "arm's facts are contradictory and the implication does not apply — the "
     "safe direction on code that never runs"),
    # The corpus's own shape, with the store and the read in SEPARATE `if`s
    # and a LOOP inside the second arm — which is what
    # `mojo/backend_gimple/emit_loops.py`'s `_gen_for_list` is (lines 1763 and
    # 1924). The loop is the part that makes the implication survive a CFG
    # CYCLE, and a rule that only handled straight-line arms would refuse it.
    #
    # The loop is inside the second arm on purpose: between the two `if`s it
    # would be a DIFFERENT and correct refusal, since a loop may run zero times
    # and so carries no fact out of itself. That is the row below.
    ("same_condition_twice_with_a_loop_inside_the_second_arm_ok",
     "    if n > 3:\n        t = 1\n    if n > 3:\n"
     "        for i in range(3):\n            if i > 1:\n                print(t)\n",
     "ok"),
    ("a_loop_between_the_two_tests_carries_no_fact_refused",
     "    if n > 3:\n        t = 1\n"
     "    for i in range(3):\n        if i > 1:\n            print(t)\n",
     "refuse"),
]


def _probe_child_source(bodies: list, budgets: list) -> str:
    """The child program: every case's body, each in a namespace of its own.

    `sink` is here because half these cases end in `sink(t)` rather than
    `return t`, and there is nothing ELSE in scope on purpose — see
    `cpython_oracles`'s docstring for why the scope has to be empty. Each body
    is `exec`ed into a FRESH namespace rather than the child's module, which is
    how one process answers for every case and still gives each one the scope
    the per-case child used to: a module-level `q` bound by case 2 would make
    case 1's `q` a global and the oracle would answer "no" for it.

    **Each value runs under its own `SIGALRM`, so a body that does not
    terminate at one value costs that value and not the case.**  An oracle that
    loses every answer to one hung probe reports "CPython ran this without
    UnboundLocalError" for the values it never got to ask about, which is how a
    20 s stall became an accusation against the analysis.  `SIGALRM` is POSIX,
    which every platform this suite builds for is; the parent's whole-table
    budget is the backstop for a child that never reported.

    The probe's own stdout/stderr are redirected to a sink: a case may print
    (`print(t)` is a real row), and the per-case child had that output captured,
    so it must not be mistaken for one of this program's `R`/`H`/`O` answers.

    The protocol lines are printed AFTER the redirect, so a body printing
    `R 3 0` cannot forge an answer for another case.
    """
    lines = [
        "import contextlib",
        "import io",
        "import signal",
        "import sys",
        "",
        "BODIES = %r" % (list(bodies),),
        "BUDGETS = %r" % (list(budgets),),
        "VALUES = %r" % (list(PROBE_VALUES),),
        "",
        "def _timeout(_signum, _frame):",
        "    raise TimeoutError",
        "",
        "signal.signal(signal.SIGALRM, _timeout)",
        "",
        "for index, body in enumerate(BODIES):",
        "    namespace = {}",
        "    try:",
        "        exec('def sink(x):\\n    return x\\n', namespace)",
        "        exec('def probe(n):\\n' + body, namespace)",
        "    except BaseException:",
        "        # CPython cannot compile this case (a `var q: Int` row). The",
        "        # per-case child died before it could answer and printed",
        "        # nothing, which is `([], [])` for this case; keep that.",
        "        continue",
        "    probe = namespace['probe']",
        "    for value in VALUES:",
        "        try:",
        "            with contextlib.redirect_stdout(io.StringIO()):",
        "                with contextlib.redirect_stderr(io.StringIO()):",
        "                    signal.alarm(BUDGETS[index])",
        "                    probe(value)",
        "        except (UnboundLocalError, NameError):",
        "            print('R %d %d' % (index, value))",
        "        except TimeoutError:",
        "            print('H %d %d' % (index, value))",
        "        except BaseException:",
        "            print('O %d %d' % (index, value))",
        "        finally:",
        "            signal.alarm(0)",
        "        sys.stdout.flush()",
        "print('DONE %d' % len(BODIES))",
    ]
    return "\n".join(lines) + "\n"


def _probe_answers(stdout: str, count: int):
    """`[(raised, hung), …]` from the child's `R`/`H`/`O` lines, or `None`.

    `None` means the child never reached its `DONE` line, so it died or was
    killed part way and some of the table was never asked. A partial table is
    not an answer: a case after the death would read as "CPython ran it
    cleanly", which is the exact mistake the no-answer channel exists to
    prevent.
    """
    raised = [[] for _ in range(count)]
    hung = [[] for _ in range(count)]
    complete = False
    for line in stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "DONE" and len(parts) == 2:
            complete = int(parts[1]) == count
            continue
        if parts[0] in ("R", "H", "O") and len(parts) == 3:
            index, value = int(parts[1]), int(parts[2])
            if 0 <= index < count:
                if parts[0] == "R":
                    raised[index].append(value)
                elif parts[0] == "H":
                    hung[index].append(value)
    if not complete:
        return None
    return list(zip(raised, hung))


def cpython_oracles(bodies, budget=None):
    """`[(raised, hung), …]` for `bodies` — **one child for the whole table**.

    `raised` is the `PROBE_VALUES` CPython raises `UnboundLocalError`/`NameError`
    on; `hung` is the values it never answered. `(None, None)` for a whole table
    means the child never reported at all.

    **One child for the WHOLE TABLE, not one per case.**  This file ran at -j18
    in the gate that filed `gate-formal-read-before-store`, and 176 per-case
    `fork`+`exec` launches took 840 s there against 10 s standalone: the
    wall-clock cost of a launch was multiplied by the number of cases, so the
    suite's verdict became a function of the machine's load. The table is
    static and the interpreter is in the child anyway, so the launch count is a
    property of the ORACLE and not of the table's length. `check_one_child`
    pins that: a table of any size costs one launch.

    What the child is still for: a body that does not terminate must not take
    the harness with it, and a probe that installs a signal handler or leaves
    interpreter state behind must not reach the next case. Each body gets a
    fresh namespace, each value its own `SIGALRM`, and the parent has a hard
    whole-table deadline. **TWO attempts** on a lost child, because a launch
    that does not report is a machine stall and not a verdict — the failure
    this replaced was seven 120 s launches timing out and failing seven cases
    the analysis had answered correctly.

    `NameError` counts with `UnboundLocalError` because a `global` declaration
    turns the same defect into a `NameError`, and the case that cares about it
    says so in its `diverges` note. `O` — any other exception the body raises —
    is deliberately in neither list: this oracle is about the frame's storage,
    and a case whose body dies of something else is a mistake in the case
    rather than an answer, so it must not be read as "CPython accepted it".

    The subprocess is not ceremony. The question is what CPython's own compiler
    says about the function, and a name the analysis believes is a local is not
    a local here: a module-level binding for it in this harness would make
    CPython resolve it as a global and the oracle would answer "no" for every
    case. So each case is exactly its body plus a `sink`, in a namespace of its
    own, with nothing else in scope.

    The child is launched **isolated** (`-I`): its script lives in `$TMPDIR`,
    and without isolation CPython puts that directory at the head of the
    child's `sys.path`, so every import re-lists the shared temp dir (1.7M
    entries on the box that filed the 1094 s gate run) whenever another
    process touches it — which, in a gate, is constantly.  Isolation removes
    the script directory (and user site-packages and `PYTHON*` variables)
    from the child's path; the child needs none of them, since it imports
    only `contextlib`, `io`, `signal` and `sys` from the standard library.
    """
    bodies = list(bodies)
    if not bodies:
        return []
    if budget is None:
        budget = PROBE_BUDGET_SECONDS
    source = _probe_child_source(bodies, [budget] * len(bodies))
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(source)
        path = f.name
    try:
        for _attempt in range(2):
            try:
                p = subprocess.run([sys.executable, "-I", path],
                                   capture_output=True, text=True,
                                   timeout=PROBE_TABLE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                # No answers this time. A stall is not an answer about the
                # language, so ask once more before reporting no answer at all.
                continue
            answers = _probe_answers(p.stdout, len(bodies))
            if answers is not None:
                return answers
        return [(None, None) for _ in bodies]
    finally:
        os.unlink(path)


def the_function(stmts):
    for s in stmts:
        if isinstance(s, F.FunctionDef) and s.name == "probe":
            return s
    raise AssertionError("the case source has no `probe` function")


# (name, body, what the entry block's successor list must be)
#
# `entry_shape` pins the GRAPH rather than a verdict, because the defect was in
# the graph and every verdict above can be satisfied by a rule that happens to
# give the right answer for the wrong reason. The entry block holds no
# statements, so its only successor is the block the body's FIRST statement
# opens — one successor, whatever the body is, and never a block further down.
#
# `read_before_store`'s whole argument is "a store dominates a read only when
# every path from the entry to the read passes one", so an edge that is not a
# path the program has is not a conservative extra edge: it is a claim that
# control reaches the end of the function having stored nothing, which is a
# program CPython does not have.
# The second half of the group: a function that FALLS OFF THE END.  A `return`
# TERMINATES, so `_build_cfg`'s `run` returns no fall-through exit and the entry
# block has nothing spurious to point at — which is why the defect this table
# pins (`entry.succs += run(...)`, an edge from the function's first block to
# its last) was invisible to a table of bodies that all end in one.  The
# bodies below are the shapes that give `run` something to return: a loop, a
# `break` out of it, a branch, and one that ends in `return` for the contrast.
ENTRY_SHAPES = [
    ("entry_reaches_only_the_first_statement",
     "    q = 1\n    return q\n", [1]),
    ("entry_does_not_reach_the_join_after_a_loop",
     "    q = 1\n    while n > 0:\n        n = n - 1\n    sink(q)\n", [1]),
    ("entry_does_not_reach_the_join_after_a_branch",
     "    q = 1\n    if n:\n        q = 2\n    sink(q)\n", [1]),
    ("entry_does_not_reach_the_loop_target_read",
     "    for i in range(n):\n        sink(i)\n", [1]),
    ("a_body_of_only_pass_still_has_one_successor",
     "    pass\n", [1]),
    # `std/collections/binary_heap.mojo`'s `_heapify_up` reduced to its shape:
    # a store 15 lines above the read it used to be reported for.
    ("entry_does_not_reach_the_read_after_a_loop_that_falls_off_the_end",
     "    t = 1\n    while n > 0:\n        t = t - 1\n    print(t)\n", [1]),
    ("entry_does_not_reach_the_read_after_a_break",
     "    t = 1\n    for i in range(3):\n        if i:\n"
     "            break\n    print(t)\n", [1]),
    ("entry_does_not_reach_the_read_after_an_if",
     "    t = 1\n    if n:\n        t = 2\n    print(t)\n", [1]),
    ("entry_does_not_reach_the_read_after_an_if_with_no_else",
     "    if n:\n        t = 2\n    print(0)\n", [1]),
    # …and the contrast row: this one ends in `return`, so there was never an
    # exit to edge and it builds today and built before the fix.
    ("entry_reaches_only_the_first_statement_before_a_return",
     "    t = 1\n    if n:\n        t = 2\n    return t\n", [1]),
]

# (name, body, the block that holds the `sink` inside the `else`)
#
# The same argument as ENTRY_SHAPES, for the OTHER fictitious edge this
# analysis had: `else` hung off the try's HEADER, and the header reaches it on
# the path where the body raised — which is the one path on which the language
# does not run `else` at all. So `else` is entered from the BODY's fall-through
# exits and from nothing else, and the block holding its first statement says
# which: its `preds` must not contain the try's header.
#
# The index is the block that holds `sink(p)`, which is what makes this a
# statement about the graph rather than about a verdict: a rule that got the
# right answer by leaving `else` unreachable would pass every row in CASES.
TRY_ELSE_SHAPES = [
    # 0 entry, 1 the try (header), 2 the body's store, 3 the `else`'s `sink(p)`.
    #
    # There is no block for the HANDLER, and that is the change: neither emitter
    # emits one (`_emit_try` skips the arms, `RaiseStmt` flushes and `exit(1)`s),
    # so the graph must not walk an arm whose statements are in no image. Before,
    # this row's block 3 WAS the handler and the `else` was 4 — which is why the
    # enumeration in this comment used to name it.
    ("try_else_is_entered_from_the_body_not_the_header",
     "    try:\n        p = 1\n    except ValueError:\n        pass\n"
     "    else:\n        sink(p)\n", 3),
    # 0 entry, 1 `q = 1`, 2 the try (header), 3 the body's `if`, 4 `p = 1`,
    # 5 the `else`'s `sink(p)`: the clause is entered from the body's own exits
    # — the branch's false edge and its storing arm — and from neither the
    # header nor anything outside the body.
("try_else_is_entered_from_every_body_exit",
     "    q = 1\n    try:\n        if n:\n            p = 1\n"
     "    except ValueError:\n        pass\n    else:\n        sink(p)\n",
      5),
]


# (name, body, the copies of the `finally` clause and each one's predecessors,
#  the block the statement after the try lands in, a block that must be
#  UNREACHABLE)
#
# The same argument as the two groups above, for the `finally` clause — and the
# group that matters most, because the rule it pins was wrong in the direction
# that produces a silently incorrect binary rather than a refusal.
#
# `_flush_pending_finally` emits a pending clause's statements AT the
# `return`/`raise`/`break`/`continue` site, and `_emit_try` emits them again at
# the fall-through, so the image holds ONE COPY PER EARLY EXIT plus one — and
# only the last is followed by the statement after the try. Hence the list of
# copies rather than a single block: a rule that entered the clause once from
# both sets would say the code after the try is reached with the intersection
# over all of them, which is missing every name stored after an early exit, and
# refused `test_gimple_runner.py:263` — `try: py = run(…); if …: return;
# want_out = py.stdout / finally: unlink(entry)`, then `got.stdout == want_out`
# — which is the ordinary "compute it, then compare" shape.
#
# What the rule replaced was `arm_exits or [body_first]`, justified by "the body
# may have raised". This backend has no unwinder — `_emit_try` skips the handler
# arms and `RaiseStmt` flushes and then `exit(1)`s — so that edge was a path the
# emitted image does not have, and the path it does have was missing.
FINALLY_SHAPES = [
    # 0 entry, 1 the try (header), 2 the body's `if`, 3 `return 100`,
    # 4 `v = 7`, 5 the FALL-THROUGH copy of the clause, 6 the copy emitted at
    # `return 100`, 7 `return 0`.
    #
    # The early copy is entered from block 3, which has not stored `v`, so `v`
    # is missing from ITS IN set and the build refuses — which is what the
    # binary was getting wrong. The fall-through copy is entered from block 4,
    # which has, and `v` is in its IN set. Neither copy is entered from the
    # body's first block 2, which is the point the old rule used.
    ("finally_is_copied_to_every_point_the_body_leaves_early",
     "    try:\n        if n > 0:\n            return 100\n        v = 7\n"
     "    finally:\n        sink(v)\n    return 0\n", [(5, [4]), (6, [3])],
     7, None),
    # 0 entry, 1 the try, 2 `v = 7`, 3 the body's `if`, 4 and 5 the two
    # `return`s, 6 the clause. No body path falls through, so there is no
    # fall-through copy at all — `_emit_try` set `need_fallthrough = False` —
    # and both entries are AFTER the store, so `v` is in the copy's IN set and
    # the check is silent. The direction a fix that only ever adds predecessors
    # gets wrong.
    ("no_fall_through_copy_when_no_body_path_falls_through",
     "    try:\n        v = 7\n        if n > 0:\n            return 100\n"
     "        return 0\n    finally:\n        sink(v)\n", [(6, [4, 5])],
     None, None),
    # 0 entry, 1 the try, 2 `total = 1`, 3 the body's `if`, 4 `total = 2`,
    # 5 `return 0`, 6 the clause, 7 `return total`. Block 7 has NO predecessor
    # and is therefore unreachable, which is the whole of the dead-code class:
    # the old rule judged it on the state at the body's FIRST block, and that
    # is what refused `try: … total = … / finally: cleanup` then
    # `print(total)` on seven files of the repository — every one of them a
    # program CPython runs, because nothing ever reaches the `print`.
    ("nothing_follows_a_finally_whose_body_cannot_fall_through",
     "    try:\n        total = 1\n        if n:\n            total = 2\n"
     "        return 0\n    finally:\n        sink(n)\n    return total\n",
     [(6, [5])], None, 7),
    # …and the early copies are checked even when there is no fall-through copy
    # to hang them off, which is the row a rule that runs the clause only from
    # `arm_exits` gets wrong: 0 entry, 1 the try, 2 the body's `if`,
    # 3 `return 1`, 4 `v = 7`, 5 `return 0`, 6 the clause's one copy, entered
    # from both exits. `v` is missing from block 3's OUT, so the copy reads it
    # unbound — and CPython raises `UnboundLocalError` for exactly that.
    ("the_early_copies_are_checked_with_no_fall_through_copy",
     "    try:\n        if n > 0:\n            return 1\n        v = 7\n"
     "        return 0\n    finally:\n        sink(v)\n", [(6, [3, 5])],
     None, None),
]


def check_try_else_shape() -> list:
    """Every failure in TRY_ELSE_SHAPES, as strings."""
    bad = []
    for name, body, want in TRY_ELSE_SHAPES:
        fn = the_function(parse_module("def probe(n):\n" + body,
                                       filename=f"{name}.mojo"))
        blocks, _entry, _cond_names = M._build_cfg(fn.body)
        head = next(b.index for b in blocks
                    if b.stmts and type(b.stmts[0]).__name__ == "TryStmt")
        block = blocks[want]
        if head in block.preds:
            bad.append(f"{name}: the `else` block {want} has the try's header "
                       f"{head} as a predecessor, so the clause is reachable "
                       f"on the path where the body raised — the one path the "
                       f"language skips it on")
        if not block.preds:
            bad.append(f"{name}: the `else` block {want} has no predecessor at "
                       f"all, so the fixpoint reads it as unreachable and the "
                       f"clause is never checked")
    return bad


def check_entry_shape() -> list:
    """Every failure in ENTRY_SHAPES, as strings.

    Two statements of the same invariant, because either alone is satisfiable
    by a builder that got the answer wrong: the successor LIST (nothing but the
    body's first block, in that order) and the predecessor lists, where only
    that same first block may name the entry.  A builder that emitted the
    fictitious edge and then never recorded who it came from would pass the
    first check's `succs` in one direction only.
    """
    bad = []
    for name, body, want in ENTRY_SHAPES:
        fn = the_function(parse_module("def probe(n):\n" + body,
                                       filename=f"{name}.mojo"))
        blocks, entry, _cond_names = M._build_cfg(fn.body)
        got = blocks[entry].succs
        if got != want:
            bad.append(f"{name}: the entry block's successors are {got}, "
                       f"not {want} — an edge from the function's first block "
                       f"to a later one is a path that runs none of the body "
                       f"and the fixpoint reads it as one ({len(blocks)} "
                       f"blocks)")
        first = min(blocks[entry].succs or [entry])
        for b in blocks:
            if b.index != entry and entry in b.preds and b.index != first:
                bad.append(f"{name}: block {b.index} lists the entry block as "
                           f"a predecessor; only the body's first block "
                           f"({first}) may")
    return bad


def check_finally_shape() -> list:
    """Every failure in FINALLY_SHAPES, as strings."""
    bad = []
    for name, body, copies, after, dead in FINALLY_SHAPES:
        fn = the_function(parse_module("def probe(n):\n" + body,
                                       filename=f"{name}.mojo"))
        blocks, _entry, _cond_names = M._build_cfg(fn.body)
        head = next(b.index for b in blocks
                    if b.stmts and type(b.stmts[0]).__name__ == "TryStmt")
        clause = set(c for c, _p in copies)
        for c, want_preds in copies:
            if not 0 <= c < len(blocks):
                bad.append(f"{name}: the graph has {len(blocks)} blocks and the "
                           f"row names the clause's copy at {c}, so the shape "
                           f"the rule builds is not the shape this row pins")
                continue
            got = sorted(blocks[c].preds)
            if got != sorted(want_preds):
                bad.append(f"{name}: the `finally` clause's copy at {c} is "
                           f"entered from {got}, not {sorted(want_preds)}")
            if not blocks[c].preds:
                bad.append(f"{name}: the `finally` clause's copy at {c} has no "
                           f"predecessor, so the fixpoint reads it as "
                           f"unreachable and the clause is never checked — every "
                           f"early exit in the body reaches it")
        body_first = next(b.index for b in blocks[head + 1:]
                          if b.preds == [head])
        for c in clause:
            if not 0 <= c < len(blocks):
                continue
            if body_first in blocks[c].preds:
                bad.append(f"{name}: the `finally` clause's copy at {c} is "
                           f"entered from the body's FIRST block {body_first}, "
                           f"which is the fallback the exception reading used — "
                           f"this backend has no unwinder, so no point can raise "
                           f"into the clause")
        # The clause's FALL-THROUGH copy is the only one the statement after the
        # try follows, and `_emit_try` emits it only where the body falls
        # through. `dead` is the block that must therefore have no predecessor
        # at all when no path does.
        fall = [c for c, _p in copies
                if 0 <= c < len(blocks) and blocks[c].succs]
        if after is not None:
            reached = sorted({b.index for b in blocks
                              for c in fall if c in b.preds})
            if reached != [after]:
                bad.append(f"{name}: the statement after the try is in "
                           f"{reached or 'no block'}, not {after} — only the "
                           f"fall-through copy of the clause is followed")
        if dead is not None and (dead >= len(blocks) or blocks[dead].preds):
            bad.append(f"{name}: block {dead} follows the `finally` clause and "
                       f"is reachable, but no body path "
                       f"falls through, so `_emit_try` suppresses the clause's "
                       f"fall-through and the code after the statement is dead")
    return bad


# ── WHICH NAMES THE CHECK MAY ASK ABOUT ──────────────────────────────────
#
# Everything above asks `model.read_before_store` about a function in
# isolation, and that is the whole analysis: given a set of names this function
# could have stored, which does it read first? The BUILD asks a narrower
# question before it gets there — `formal/build.py::_unstored_read` intersects
# the caller's `placed` set with the names the function ITSELF binds, and
# `placed` is a union of several kinds of home (a parameter, a local, a comptime
# binding, a struct TYPE, every function this image defines, a specialization's
# base, an imported module). Taking all of it as "a local this function stores
# somewhere" made the check refuse a read of a name no statement of the body
# has anything to do with.
#
# It needs its own rows because the failure is INVISIBLE to the ones above: each
# of them passes `placed=None`, so they would all still pass with the old
# intersection. These call the build's own function, with the build's own
# recipe for `placed`, on a MODULE — the defect needs a second definition in
# the unit for `_callee_defs` to have anything to add.
OWN_NAMES = [
    # (name, source, the name reported, or None)
    # A module-level FUNCTION handed to a call as a value: `ex.submit(run_one,
    # mode, f)` in `test_stdlib.py:55` is the real one. `run_one` is in `placed`
    # because `_callee_defs` puts every function this image defines there (so
    # that CALLING one needs no local), and the read-before-store check read
    # that as "the body assigns it somewhere" and reported it. The message
    # claimed CPython raises `UnboundLocalError` for a program it runs.
    ("a_module_function_read_as_a_value_is_not_an_unstored_local",
     "def helper() -> Int:\n    return 1\n\ndef probe():\n    f = helper\n"
     "    return f\n", None),
    # The same reasoning for a TYPE: `struct_names` is in `placed` because
    # `S.x` and `S()` are not reads of a value, and a type has no register at
    # all — so "the register allocator gave it a home" was never true of it.
    ("a_type_read_as_a_value_is_not_an_unstored_local",
     "struct S:\n    x: Int\n\ndef probe():\n    return S\n", None),
    # A `*args` / `**kwargs` parameter is stored by the CALLER, exactly like a
    # positional one, and `incoming_args` spells it the way the signature does —
    # `*args`, stars included — so subtracting the parameters left the bare name
    # in the candidate set. Latent rather than visible: the build refuses a
    # variadic read by name first (`_refuse_variadic_reads`), which is why this
    # row is a unit row and not a build row.
    ("a_variadic_parameter_is_not_an_unstored_local",
     "def probe(*args, **kw):\n    return sink(args)\n", None),
    # …and the ordinary parameter, which the same subtraction handles, so the
    # rows above cannot be a blanket "never ask about a parameter".
    ("a_runtime_parameter_is_not_an_unstored_local",
     "def probe(q):\n    return q\n", None),
    # THE DEFECT IS STILL FOUND. A name the function binds and reads before
    # storing is the whole subject, and it is in `own` for the same reason every
    # other case above is.
    ("a_self_reference_is_still_an_unstored_read",
     "def probe():\n    p = p + 1\n    return p\n", "p"),
    ("an_augmented_read_is_still_an_unstored_read",
     "def probe(n):\n    total += n\n    return total\n", "total"),
]


def check_own_names() -> list:
    """Every failure in OWN_NAMES, as strings."""
    import formal.build as B
    bad = []
    for name, src, want in OWN_NAMES:
        stmts = parse_module(src, filename=f"{name}.mojo")
        functions, structs, _syms, _slots = B._prepare_functions(stmts)
        by_name = {s.name for s in structs}
        callees = set(B._callee_defs(functions))
        for fn in functions:
            if fn.name != "probe":
                continue
            shape = M.function_param_shape(fn)
            placed = {n for n, _t in shape.fixed}
            placed |= {shape.vararg, shape.kwarg}
            placed.discard(None)
            placed |= B._names_bound_in(fn)
            placed |= B._comptime_bound_names(fn)
            placed |= by_name
            placed |= callees
            frame_slots = dict(getattr(fn, "_frame_slots", None) or {})
            hit = B._unstored_read(fn, placed, frame_slots)
            got = None if hit is None else hit[0]
            if got != want:
                bad.append(f"{name}: the build's `_unstored_read` reported "
                           f"{got!r} for probe, not {want!r}")
    return bad


def corpus_findings() -> dict:
    """`{path: [(name, line, fn), …]}` — what the GENERAL rule reports over a
    corpus, asked through the build's own reader.

    **This is the number that decides whether the rule is affordable, and it is
    asked here rather than in a `bugs/` document because a figure written down
    once is a claim and a figure asked on every run is a measurement.** It was
    233 sites in 57 files, quoted for years as the reason only the
    module-global half of the rule shipped — and it was a FLOOR produced by a
    syntactic scan (`_bound_before_first_statement` over assignment values),
    which is a strictly weaker algorithm than the one that enforces the rule:
    `read_before_store` is a "definitely stored" FIXPOINT over the function's
    CFG, so a store in every arm of a conditional dominates a read and no
    statement-ordering walk can see that. Asking the implementation is also the
    only way to avoid a second implementation of the rule in a `tools/` script,
    which is how the two would come to disagree about what a local is.

    The scope is `formal/hostmods/` — the modules the gate COMPILES, and so the
    only part of the corpus where a refusal here is a gate cost rather than a
    hypothetical. The repository's own `.py` files are swept by
    `tools/formal_sweep.py` and are the larger population; they are reported
    separately by `-v` rather than folded in, because the compiler is not built
    by the path that enforces this rule and a refusal in it costs a sweep row,
    not a build.

    **A parse failure is reported, never rounded away.** A file this walk cannot
    parse is a file whose functions were never asked, so counting it as zero
    findings would make this number an overstatement in the safe direction —
    which is the direction that licenses building the wrong thing.
    """
    import formal.build as B
    out: dict = {}
    unparsed: list = []
    for path in hostmod_sources():
        entry = os.path.relpath(path, os.path.join(HERE, "formal"))
        try:
            with open(path) as f:
                stmts = parse_module(f.read(), filename=path)
        except Exception as exc:                        # noqa: BLE001
            unparsed.append(f"{entry}: {exc!r}")
            continue
        functions, structs, _syms, _slots = B._prepare_functions(stmts)
        if not functions:
            continue
        by_name = {s.name for s in structs}
        callees = set(B._callee_defs(functions))
        for fn in functions:
            shape = M.function_param_shape(fn)
            placed = {n for n, _t in shape.fixed}
            placed |= {shape.vararg, shape.kwarg}
            placed.discard(None)
            placed |= B._names_bound_in(fn)
            placed |= B._comptime_bound_names(fn)
            placed |= by_name
            placed |= callees
            hit = B._unstored_read(fn, placed,
                                   dict(getattr(fn, "_frame_slots", None) or {}))
            if hit is not None:
                out.setdefault(entry, []).append(hit)
    out["__unparsed__"] = unparsed          # noqa: RUF100 — a report channel
    return out


#: The ceiling this corpus has to stay under.  It is 0 because the modules the
#: gate compiles are all of them correct on this rule, and a non-zero figure
#: would have to be read as "and that is fine" — which is the mistake the rule
#: exists to prevent, in the other direction.  A host module that starts
#: reading a local before storing it is a file that would stop building, and
#: the number that says so belongs here where a change to it is a reviewable
#: diff rather than a sentence in a document nobody re-reads.
CORPUS_CEILING = 0

#: How many `formal/hostmods/**/*.mojo` there are, so the report says the
#: denominator rather than only the numerator.
def hostmod_sources() -> list:
    """Every host module, `formal/hostmods/**` — a WALK and not a listdir.

    The subdirectories are where the models that answer for a C library live
    (`formal/hostmods/os/_syscalls.mojo` is one, and it is in the import
    closure of a large part of the stdlib), so a top-level-only walk would
    report a figure over a subset and call it the corpus.
    """
    root = os.path.join(HERE, "formal", "hostmods")
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        out += [os.path.join(dirpath, f) for f in sorted(filenames)
                if f.endswith(".mojo")]
    return sorted(out)


CORPUS_FINDING_CAP = tuple(hostmod_sources())


def check_corpus_cost(verbose: bool = False) -> list:
    """Failures in the corpus figure, as strings."""
    found = corpus_findings()
    unparsed = found.pop("__unparsed__", [])
    total = sum(len(v) for v in found.values())
    if verbose:
        print(f"      the general rule over formal/hostmods: {total} finding(s) "
              f"in {len(found)} file(s) of {len(CORPUS_FINDING_CAP)} "
              f"modul(es)")
    bad = []
    if total > CORPUS_CEILING:
        where = ", ".join(f"{p} x{len(v)}" for p, v in sorted(found.items()))
        bad.append(f"the general read-before-store rule reports {total} "
                   f"finding(s) over formal/hostmods, over a ceiling of "
                   f"{CORPUS_CEILING}: {where}. Each one is a module that "
                   f"stops building, so the fix is in the module's own source "
                   f"rather than in the rule — CPython raises "
                   f"UnboundLocalError for these programs and this path cannot.")
    if unparsed:
        bad.append(f"{len(unparsed)} hostmod(s) could not be parsed and were "
                   f"therefore never asked: {unparsed[:3]}. A module this walk "
                   f"cannot read is a module whose cost is UNKNOWN, and "
                   f"reporting it as zero findings would make the figure above "
                   f"an overstatement.")
    return bad


def check_module_entry_facts() -> list:
    """Failures in the MODULE-level entry facts, as strings.

    Two halves of `model.module_entry_literal_facts` and the seed it feeds.

    The READER half runs the real pipeline over a small module and asserts which
    names qualify: a folded int constant with no slot, a container-literal slot
    NOTHING writes and nothing uses in a mutating position, and NOT a container
    an in-place call touches (`ZS.append(1)`) — the position `mutable` and
    `filled_by_body` cannot see because neither is a store.

    The SEED half is `read_before_store`'s `entry_facts`, the parameter the fix
    added for the module-level literal sequence residual: a module-level
    literal sequence must decide the loop's emptiness the same way a function-
    local one does, and a LOCAL binding of the same name must still override the
    module's value.
    """
    bad = []
    saved_symbols = M.module_symbols()
    saved_slots = M.module_slots()
    try:
        src = ("XS = []\n"
               "YS = [1, 2]\n"
               "ZS = []\n"
               "ZS.append(1)\n"
               "K = 0\n"
               "def main():\n"
               "    for q in XS:\n"
               "        x = 1\n"
               "    return 0\n")
        stmts = parse_module(src, filename="entryfacts.mojo")
        functions = [n for n in M.iter_nodes(stmts)
                     if isinstance(n, F.FunctionDef)]
        M.publish_module_symbols(M.collect_module_symbols(
            stmts, "entryfacts.mojo"))
        M.publish_global_slots(M.collect_global_slots(stmts, functions))
        facts = M.module_entry_literal_facts()
        missing = {"XS", "YS", "K"} - set(facts)
        if missing:
            bad.append(f"module_entry_literal_facts missed {sorted(missing)}: "
                       f"the two untouched container literals and the folded "
                       f"int constant must all be seeded")
        if "ZS" in facts:
            bad.append("module_entry_literal_facts seeded `ZS`, which "
                       "`ZS.append(1)` can mutate in place — no STORE writes "
                       "it, so this is the position `mutable` cannot see")
    finally:
        M.publish_module_symbols(saved_symbols)
        M.publish_global_slots(saved_slots)

    own = {"q", "x"}
    body = "    for q in XS:\n        x = 1\n    return q\n"
    fn = the_function(parse_module("def probe(n):\n" + body,
                                   filename="entryfacts2.mojo"))
    if M.read_before_store(fn, {"n"}, own) is not None:
        bad.append("a loop over a name with no known value must keep the "
                   "target defined, which is the parameter residual")
    hit = M.read_before_store(fn, {"n"}, own,
                              entry_facts={"XS": F.ListExpr(elements=[])})
    if not hit or hit[0] != "q":
        bad.append(f"an empty module-level sequence must leave the target "
                   f"unbound; got {hit!r}")
    if M.read_before_store(fn, {"n"}, own,
                           entry_facts={"XS": F.ListExpr(
                               elements=[F.IntLiteral(value=4, line=0, col=0,
                                                      raw="4")])}
                           ) is not None:
        bad.append("a non-empty module-level sequence must bind the target")

    local_value = "    XS = [1]\n    for q in XS:\n        x = 1\n    return q\n"
    fn_local = the_function(parse_module("def probe(n):\n" + local_value,
                                         filename="entryfacts3.mojo"))
    if M.read_before_store(fn_local, {"n"}, own,
                           entry_facts={"XS": F.ListExpr(elements=[])}
                           ) is not None:
        bad.append("a local `XS = [1]` must override an empty module fact — "
                   "the seed is the function's ENTRY state, not a licence")
    local_empty = "    XS = []\n    for q in XS:\n        x = 1\n    return q\n"
    fn_empty = the_function(parse_module("def probe(n):\n" + local_empty,
                                         filename="entryfacts4.mojo"))
    if M.read_before_store(fn_empty, {"n"}, own,
                           entry_facts={"XS": F.ListExpr(
                               elements=[F.IntLiteral(value=4, line=0, col=0,
                                                      raw="4")])}
                           ) is None:
        bad.append("a local `XS = []` must override a non-empty module fact")
    return bad


def check_oracle() -> list:
    """The ORACLE, checked against bodies whose answer is known — including the
    one that does not answer.

    Every other check in this file asks whether the analysis agrees with
    CPython, so an oracle that is wrong in a way that makes the analysis look
    wrong is invisible to all of them: that is the whole of the 2026-10-03
    failure, where a wall clock reported a machine stall as "CPython ran this
    without UnboundLocalError" and seven cases were failed for a verdict about
    the language that no run had asked CPython for.  These four are about the
    oracle, not the analysis, and the third is the one that matters — a hung
    value must not take the other four values' answers with it, because that is
    what turns one silent probe into a false accusation.

    The table runs with a 1 s per-value alarm, so the one body that really does
    loop costs a second here instead of the ten it costs in a gate run.  It is
    the alarm's resolution that changes (POSIX `alarm` takes whole seconds), not
    the mechanism, and the four bodies share ONE child with the whole-table
    oracle rather than four launches.
    """
    bad = []
    answers = cpython_oracles([
        "    q = q + 1\n    return q\n",
        "    q = 1\n    return q\n",
        # Raises on every value before the hang, hangs on the last: both
        # channels in one case, and the point is that `raised` survives
        # the hang.
        "    if n > 5:\n        while True:\n            pass\n"
        "    return q\n",
        "    while True:\n        pass\n",
    ], budget=1)
    if len(answers) != 4 or any(a[0] is None for a in answers):
        return [f"oracle: the child did not answer for the four known "
                f"bodies: {answers!r}"]
    (raised, hung), (clean_raised, clean_hung), \
        (mixed_raised, mixed_hung), (hang_raised, hang_hung) = answers
    if raised != list(PROBE_VALUES) or hung:
        bad.append(f"oracle: `q = q + 1` raised on {raised} and hung on "
                   f"{hung}, expected every value to raise and none to "
                   f"hang")
    if clean_raised or clean_hung:
        bad.append(f"oracle: `q = 1` raised on {clean_raised} and hung on "
                   f"{clean_hung}, expected neither")
    if mixed_raised != [v for v in PROBE_VALUES if v <= 5] or \
            mixed_hung != [10]:
        bad.append(f"oracle: a body that raises then hangs returned "
                   f"raised={mixed_raised} hung={mixed_hung}, expected the "
                   f"pre-hang values to raise and only 10 to hang")
    if hang_raised or hang_hung != list(PROBE_VALUES):
        bad.append(f"oracle: a body that never terminates returned "
                   f"raised={hang_raised} hung={hang_hung}, expected every "
                   f"value to hang and none to raise")
    return bad


def check_one_child() -> list:
    """The oracle launches CPython ONCE for a table of any size.

    This is the regression pin for `gate-formal-read-before-store`. The gate
    filed that job red at `624ab4e38a` with no change to this file or to
    `formal/model.py`: 176 per-case `fork`+`exec` launches took 840 s at -j18
    against 10 s standalone, and the launches that exceeded their budget were
    read as answers about the language. **A suite whose verdict is a function
    of machine load is the bug**, and the launch count is the part of the oracle
    that load multiplies. So the count is asserted here, through
    `subprocess.run`, on a table longer than one case: sixteen bodies cost one
    launch, and the answers are still CPython's.

    This check fails on the per-case oracle in two ways at once — there is no
    table entry point to call, and sixteen launches is not one.
    """
    bodies = ["    return q + 1\n", "    q = 1\n    return q\n"] * 8
    calls = []
    real = subprocess.run

    def counting(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    subprocess.run = counting
    try:
        answers = cpython_oracles(bodies)
    finally:
        subprocess.run = real
    bad = []
    if len(calls) != 1:
        bad.append(f"the oracle launched CPython {len(calls)} time(s) for a "
                   f"table of {len(bodies)} bodies, not 1: a launch per case "
                   f"multiplies the machine's load into the verdict (176 of "
                   f"them took a gate job 840 s and failed it)")
    want = [([0, 1, 2, 3, 10], []), ([], [])] * 8
    if answers != want:
        bad.append(f"the one-child oracle did not answer the known bodies "
                   f"correctly: {answers!r}")
    return bad


def check_oracle_child_isolated_from_tempdir() -> list:
    """The oracle child must not import from the directory its script is in.

    Regression pin for the 1094 s gate run at 219904b914.  The child script
    is written into `$TMPDIR`; launched without isolation, CPython prepends
    that directory to the child's `sys.path`, so the import finder lists it
    — 1,734,635 entries on the machine that filed the run, a 31.7 s
    `scandir` under gate load, re-listed per import whenever the rest of the
    gate touches the temp dir — and a `contextlib.py` left there by anyone
    would shadow the standard library module the child imports.  This plants
    exactly that shadow in the temp dir the oracle will use and requires the
    known answers anyway: under `-I` the script directory is not on the
    child's path, so the shadow is invisible.  It fails (as no-answer, the
    child's `DONE` never arriving) on a non-isolated launch.
    """
    shadow_dir = tempfile.mkdtemp(prefix="rbs-oracle-shadow-")
    shadow = os.path.join(shadow_dir, "contextlib.py")
    saved_tempdir = tempfile.tempdir
    try:
        with open(shadow, "w") as f:
            f.write("raise RuntimeError('shadow contextlib in the oracle "
                    "child\\'s script directory')\n")
        tempfile.tempdir = shadow_dir
        answers = cpython_oracles([
            "    return q + 1\n",
            "    q = 1\n    return q\n",
        ])
    finally:
        tempfile.tempdir = saved_tempdir
        if os.path.exists(shadow):
            os.unlink(shadow)
        os.rmdir(shadow_dir)
    want = [([0, 1, 2, 3, 10], []), ([], [])]
    if answers != want:
        return [f"the oracle child imported the shadow `contextlib` planted "
                f"in its script directory (or did not answer): {answers!r}, "
                f"expected {want!r} — the child must be launched isolated "
                f"(`-I`) so `$TMPDIR` is not on its `sys.path`"]
    return []


def check_loop_bound_flags() -> list:
    """Failures in `model.loop_bound_flags`, as strings.

    The reader that decides which `for` targets the EMITTED image must guard
    with a run-time bound flag: a `for` whose range is a run-time fact
    (`'maybe'`), whose target no path stores before it, and whose target is
    read where it may be unbound. Both backends read this one function — the
    flag word, the set-on-store and the check-on-read in
    `formal/arm64_codegen.py` and `formal/x86_64_codegen.py` are the emitter
    half of the for-range empty-target fix
    — so these cases are the build-time half of the same fix. The direction
    of every error matters: a flag the loop never takes is dead code in the
    image, but a flag a loop misses is the old garbage answer, which is the
    whole reason the reader is conservative where it can be.
    """
    cases = [
        # The doc's residual, unchanged: the read after the loop is the one
        # the flag exists for.
        ("residual_read_after_loop",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    printf(\"q=%d\", q)\n"
         "    return 0\n",
         {"q"}),
        # Nothing reads the target where it may be unbound: the accumulator
        # is stored before the loop, so the flag would branch nowhere.
        ("body_store_only_no_flag",
         "    s = 0\n"
         "    for q in range(0, n):\n"
         "        s = s + 1\n"
         "    return s\n",
         set()),
        # `return` is a read, and the last statement's position is where the
        # residual lives.
        ("return_after_loop_flags",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    return q\n",
         {"q"}),
        # A path that stores the target before the loop keeps its value when
        # the range is empty, so the check there would exit where CPython
        # prints the stored word: the soundness condition, not an
        # optimisation.
        ("prestored_target_no_flag",
         "    q = 7\n"
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    return q\n",
         set()),
        # One path stores the target before the loop and the other does not:
        # the storing path's store is the store that SETS the flag, and the
        # other path is the one the check fires for, so the name is flagged
        # and the two paths get their two answers — the mixed shape a
        # "possibly stored" exclusion would have left as the caller's
        # leftover.
        ("mixed_prestored_target_flags",
         "    if n:\n"
         "        q = 5\n"
         "    for q in range(0, n - n):\n"
         "        x = 1\n"
         "    return q\n",
         {"q"}),
        # A parameter is stored by the caller at entry, so the loop target
        # that shadows it holds the caller's word on the zero-iteration edge.
        ("parameter_target_no_flag",
         "    for n in range(0, n):\n"
         "        x = 1\n"
         "    return n\n",
         set()),
        # The preheader decides the range empty: `read_before_store` refuses
        # the read itself, and the flag reader must not flag the loop either,
        # which would allocate a word a refused program never emits.
        ("never_empty_no_flag",
         "    k = 0\n"
         "    for q in range(0, k):\n"
         "        x = 1\n"
         "    return q\n",
         set()),
        # The preheader decides the range runs: the header's zero-iteration
        # edge is dropped, the body's store dominates the read, and CPython
        # answers `2` — a flag there is a word nothing branches on.
        ("always_runs_no_flag",
         "    k = 3\n"
         "    for q in range(0, k):\n"
         "        x = 1\n"
         "    return q\n",
         set()),
        # The store and the read are one block, and the block's ENTRY state
        # says the name may be unbound: only the statement order decides,
        # which is why the read test walks a block per statement.
        ("restore_in_same_block_no_flag",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    q = 5\n"
         "    return q\n",
         set()),
        # The read is in an arm: the path to it did not store the name, and
        # the arm's entry state is the loop-exit one.
        ("branch_read_flags",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    if n:\n"
         "        return q\n",
         {"q"}),
        # The loop's own else runs exactly when the range was empty, so its
        # read of the target is the unbound one.
        ("else_read_flags",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    else:\n"
         "        return q\n",
         {"q"}),
        # One arm stores and the other reads: the store is not on the
        # reading path, so the join must keep the flag.
        ("one_arm_stores_other_reads_flags",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    if n:\n"
         "        q = 5\n"
         "    else:\n"
         "        return q\n",
         {"q"}),
        # A bound the preheader cannot decide is a run-time fact: `n - n` is
        # not a literal, so the emptiness is the call's, and the flag is the
        # only answer.
        ("arithmetic_bound_flags",
         "    for q in range(0, n - n):\n"
         "        x = 1\n"
         "    return q\n",
         {"q"}),
        # The same fact through a local: `k` is stored before the loop, but
        # its VALUE is a run-time fact, so the loop is `'maybe'` and the
        # target is flagged exactly like the direct form.
        ("runtime_computed_bound_flags",
         "    k = n - n + 3\n"
         "    for q in range(0, k):\n"
         "        x = 1\n"
         "    return q\n",
         {"q"}),
        # The read in expression position, not at a statement boundary:
        # `q + 1` reads `q` where it may be unbound.
        ("return_expr_read_flags",
         "    for q in range(0, n):\n"
         "        x = 1\n"
         "    return q + 1\n",
         {"q"}),
    ]
    bad = []
    for name, body, expect in cases:
        try:
            fn = the_function(parse_module("def probe(n):\n" + body,
                                           filename=f"lb_{name}.mojo"))
        except Exception as exc:                        # noqa: BLE001
            bad.append(f"{name}: the Mojo parser rejected the case: {exc!r}")
            continue
        got = set(M.loop_bound_flags(fn))
        if got != expect:
            bad.append(f"{name}: flagged {sorted(got)}, expected {sorted(expect)}")
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    passed = failed = 0
    # Parse every case first, so the oracle can answer for all of them in ONE
    # child. The parse result is a `FunctionDef` or the exception that stopped
    # it; the loop below reports the same message either way.
    parsed = []
    for case in CASES:
        name, body = case[0], case[1]
        try:
            parsed.append(the_function(parse_module(
                "def probe(n):\n" + body, filename=f"{name}.mojo")))
        except Exception as exc:                        # noqa: BLE001
            parsed.append(exc)
    oracle_bodies = [case[1] for case, fn in zip(CASES, parsed)
                     if not isinstance(fn, Exception)]
    oracle_answers = iter(cpython_oracles(oracle_bodies))
    for case, parsed_fn in zip(CASES, parsed):
        name, expect = case[0], case[2]
        # The optional fourth column is a DELIBERATE divergence: this analysis
        # and CPython answer differently, the difference is understood, and the
        # oracle must not report it as a bug in either direction. Every one of
        # them is a case where the analysis refuses something CPython runs, or
        # stays silent about something CPython rejects for a reason that is not
        # about the frame's storage.
        diverges = case[3] if len(case) > 3 else None
        details = []
        fn = None
        if isinstance(parsed_fn, Exception):
            details.append(f"the Mojo parser rejected the case: {parsed_fn!r}")
        else:
            fn = parsed_fn
        verdict = None
        if fn is not None:
            found = M.read_before_store(fn)
            verdict = "refuse" if found else "ok"
            if verdict != expect:
                where = (f" (it reported {found[0]!r} at line {found[1]})"
                         if found else "")
                details.append(f"the analysis says {verdict!r} and the case "
                               f"expects {expect!r}{where}")
            raised, hung = next(oracle_answers)
            # "CPython did not answer" is a THIRD answer, and it must never be
            # read as either of the other two.  The old oracle raised on the
            # timeout, the caller caught it and set `raised = []`, and then
            # printed BOTH "probe(3) did not terminate under CPython" AND "the
            # analysis refuses, but CPython ran this without UnboundLocalError
            # for any of (0, 1, 2, 3, 10)" — the second of which is a claim about
            # the language made by a run that asked CPython nothing.  So the
            # derived verdicts below are reached only when there IS an answer.
            if raised is None:
                details.append(
                    f"the CPython oracle child did not report an answer for "
                    f"this case (the whole table was asked twice with a "
                    f"{PROBE_TABLE_TIMEOUT_SECONDS}s deadline), so nothing "
                    f"here can say whether it would raise; the analysis's "
                    f"own verdict ({verdict!r}) is reported on its own")
            else:
                if hung:
                    details.append(
                        f"probe({'|'.join(str(v) for v in hung)}) did not "
                        f"terminate under CPython, which is a mistake in the "
                        f"CASE and not an answer from CPython: the other values "
                        f"still answered, and this oracle does not read one "
                        f"value's silence as 'CPython accepted it'")
                if not diverges:
                    if verdict == "refuse" and not raised:
                        details.append(
                            "the analysis refuses, but CPython ran this without "
                            f"UnboundLocalError for any of {PROBE_VALUES} — a "
                            "refusal the language would not have made")
                    if verdict == "ok" and raised:
                        details.append(
                            f"CPython raises UnboundLocalError at "
                            f"probe({raised[0]})"
                            " and the analysis let it through — the check "
                            "missed a real defect")
        if details:
            failed += 1
            print(f"  FAIL  {name}: {'; '.join(details)}")
        else:
            passed += 1
            if args.verbose:
                mark = f" [diverges: {diverges}]" if diverges else ""
                print(f"  PASS  {name} ({expect}){mark}")
    for problem in check_entry_shape():
        failed += 1
        print(f"  FAIL  entry-shape: {problem}")
    for problem in check_try_else_shape():
        failed += 1
        print(f"  FAIL  try-else-shape: {problem}")
    for problem in check_finally_shape():
        failed += 1
        print(f"  FAIL  finally-shape: {problem}")
    for problem in check_own_names():
        failed += 1
        print(f"  FAIL  own-names: {problem}")
    for problem in check_corpus_cost(args.verbose):
        failed += 1
        print(f"  FAIL  corpus-cost: {problem}")
    for problem in check_module_entry_facts():
        failed += 1
        print(f"  FAIL  module-entry-facts: {problem}")
    for problem in check_loop_bound_flags():
        failed += 1
        print(f"  FAIL  loop-bound-flags: {problem}")
    for problem in check_oracle():
        failed += 1
        print(f"  FAIL  {problem}")
    for problem in check_one_child():
        failed += 1
        print(f"  FAIL  one-child: {problem}")
    for problem in check_oracle_child_isolated_from_tempdir():
        failed += 1
        print(f"  FAIL  oracle-isolated: {problem}")
    print(f"read-before-store: PASS={passed} FAIL={failed} "
          f"({len(ENTRY_SHAPES)} graph shapes, "
          f"{len(TRY_ELSE_SHAPES)} try/else graph shapes, "
          f"{len(FINALLY_SHAPES)} finally graph shapes, "
          f"{len(OWN_NAMES)} which-names rows, "
          f"{len(CORPUS_FINDING_CAP)} hostmod modules)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
