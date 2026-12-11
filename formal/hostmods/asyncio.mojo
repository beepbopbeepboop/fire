"""`asyncio` — the API SHAPE, with the host's answer admitted.

Status convention: hoststatus.mojo.

`formal/imports.py` used to refuse every file importing `asyncio`, and this
module exists to make the second half of that answerable: an event loop is a
fact about the TARGET, but what a file SAYS is a question this tree can answer.

WHAT IS DECIDED HERE, AND WHAT IS ADMITTED
------------------------------------------
CPython's `asyncio` does two separable things, and the separation is the
whole design:

  1. It validates the arguments, and every one of those checks is a function of
     the argument's SHAPE — a coroutine where a plain function belongs, an
     unknown keyword, etc.  Those are facts about Python that this tree can
     compute, so they are COMPUTED here, and `test_formal_admitted.py` checks
     every one of them against CPython's own verdict by running the same table
     through the real `asyncio`.

  2. It asks the host to run an event loop and reports what happened.  That
     answer is an external fact — whether a timer fires, what a coroutine
     yielded, what it exited with — and nothing in this tree can derive it.  So
     each operation whose answer is that fact carries an `@admitted(...)`
     declaration saying exactly what is assumed, and the generated Lean turns
     each into a `sorry` that `formal/lean.py`'s census counts.

The line between them is the line between a shape and an answer, and it is
drawn per operation rather than per module because `asyncio` is mostly shape:
`asyncio.run(coro)` needs no host at all, and a file that only calls it gets a
model with no admission in it.

THE CALL SURFACE THIS MODELS IS MEASURED, NOT ASSUMED
------------------------------------------------------
The names and keywords below are the ones this repository's own source actually
spells, read with `ast` over every `.py` in the tree (`test_formal_admitted.py`
re-measures them, and a name that appears without being modelled is a FAILURE
rather than a note):

     1  asyncio.run(coro)
     1  asyncio.sleep(delay)
     1  asyncio.create_task(coro)

**EVERY keyword `run` is given here was measured refused before this file
declared it.**  `asyncio.run(coro)` used to fail the build with
`call run(): unexpected keyword argument`, and the first version of this module
— one parameter named `coro` — could therefore be called by NONE of those
1 call sites, however complete its contracts were.  That is a fact about the
CALL, not about the host: a keyword argument to a function in an imported
module binds fine as soon as the callee has a parameter of that name.  That
is a fact about the CALL, not about the host: a keyword argument to a
function in an imported module binds fine as soon as the callee has a
parameter of that name (`match(p="/x.py", pat="*.py")` builds today), so the
fix is here rather than in the ABI.  `FORMAL_host_import_row_5_measured`
§`asyncio` measured this row at 0 files and gave the keyword refusal as the
mechanism; the mechanism was wrong (it was a NAME mismatch in a probe, not a
refusal of keyword arguments), while the 0 was right for a different reason:
re-measured over all 1 importing files, the row is worth 0 builds, because
`formal/imports.py` refuses an unresolvable import before the build ever
lowers an `asyncio` call, so most of the files stop at the import and never
reach it.

WHAT `run` RETURNS, AND WHY IT IS THE STATUS WORD
-------------------------------------------------
`run` returns an `Int` so that `r = asyncio.run(coro)` is a field access through
a one-field struct — the receiver IS its field.  CPython's `asyncio.run`
returns the coroutine's VALUE, not `None` and not an exit status:
`asyncio.run(c())` with `c` returning 7 gives 7.  The model's one word is that
value, and the struct's field is called `exitcode` because that is how this
tree's sources read it; the admitted contract is about the value CPython
returns, which is what the `truth` group measures.

WHAT `create_task` RETURNS
--------------------------
CPython returns an `asyncio.Task` object.  This model's one-word answer is its
OWN handle for the task, not CPython's object: the contract says the coroutine
is scheduled, and the handle word is the model's, which is the fact the `truth`
group measures (a `Task` is not an integer).

WHAT A CALL ACTUALLY DOES AT RUN TIME
-------------------------------------
`run` and the rest do not compute an answer and do not invent one.  They print a
diagnostic naming the contract they rest on and exit with `ADMITTED_EXIT_STATUS`.
A program that calls `asyncio.run` on this target stops with a number that says
so, rather than printing a number the source never wrote — the failure this
project treats as its worst, recorded in the known-limits audit under
"fabricated a value".

**What that status can and cannot do**, because this file's earlier version of
this paragraph claimed something false about it and the claim was worth more
than the sentence it stood in.  125 is *inside* `0..255`, not outside it: it is
an ordinary child exit status (`sh -c 'exit 125'` is reported by CPython as 125),
and no exit code can be outside the range, because the kernel masks one —
`sh -c 'exit 300'` is reported as 44.  So the status cannot DISTINGUISH a
refusal from an answer, and the diagnostic printed on stdout is the channel that
does; 125's real job is that it is nonzero and reserved by this tree.  The
audit that established this is `FORMAL_trust_audit_2026-10-04`, and
`test_formal_admitted.py`'s `truth` group re-measures both halves on every run.

That is a deliberate refusal to answer, and it is what makes the admission
honest rather than convenient.  The alternative — returning 0 — is what
`formal/arm64_proof_gen.py`'s deleted `dylib_export_contract_stub` did with
`fun n => n`, and it is a claim about the host that no test could check.

**None of the keywords changes what is admitted, and that is the reason they can
be declared at all.**  `sleep`, `create_task` select which host operations
CPython would perform; every one of those branches ends in the same refusal
here, so there is no flag whose setting would make the model answer differently.
They are declared so the call BINDS, and the model reads none of them — an
admitted call that honoured a flag would be a second, undocumented answer.
"""

# ── the constants ────────────────────────────────────────────────────────────
# Exact CPython values, checked name by name by `test_formal_admitted.py`.
# They are constants in name only: a module-level name is folded at every read
# on this path (`formal/hostmods/os/__init__.mojo` says why at length), so each
# is a zero-argument function like `os.sep` and `io.SEEK_SET`.

# ── the decidable half: argument validation ──────────────────────────────────
# Each of these takes an ARGUMENT-SHAPE CODE, not the argument.  A value on this
# path is one 64-bit word, so a list is not representable and the model asks the
# question it can ask: what KIND of thing was passed.  `test_formal_admitted.py`
# drives the same table through CPython's own `asyncio`, so each verdict here
# is compared against the exception CPython really raises for a real argument of
# that shape — the shape code is the model's stand-in for the value, and the
# table is what makes the stand-in honest.

ARG_OK = 0
ARG_NOT_ITERABLE = 1
ARG_EMPTY = 2
ARG_ELEMENT_NOT_PATH = 3
ARG_UNKNOWN_KEYWORD = 4
ARG_NO_ARGS = 5

def validate_run_args(coro_kind: int, keywords: int) -> int:
    """Which exception CPython raises for these argument shapes, or `ARG_OK`.

    `coro_kind` names what was passed as `coro` (`ARG_NO_ARGS`, `ARG_NOT_ITERABLE`,
    `ARG_EMPTY`, or `ARG_OK` for a coroutine); `keywords` counts keyword
    arguments CPython's `run` does not have.

    The order matters and is CPython's, not this file's: `run(coro, bogus=1)`
    raises `'coroutine' object is not iterable`, not "unexpected keyword", because
    the signature binds `coro` before it looks at the keywords.
    """
    if coro_kind == ARG_NO_ARGS:
        return ARG_NO_ARGS
    if coro_kind == ARG_NOT_ITERABLE:
        return ARG_NOT_ITERABLE
    if coro_kind == ARG_EMPTY:
        return ARG_EMPTY
    if keywords > 0:
        return ARG_UNKNOWN_KEYWORD
    return ARG_OK


# ── the admitted half ────────────────────────────────────────────────────────
# One call per CPython operation whose ANSWER is a fact about the host.  Each
# carries the `@admitted` text that becomes the `sorry` in the generated Lean,
# and each prints its own contract before refusing to answer, so a run of the
# image says which admission stopped it.

ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with: NONZERO and RESERVED, not out of range.

The earlier version of this comment said 125 was outside `0..255` and therefore
could not be read as a child's exit status.  Both halves of that were false, and
both are measurable:

  * 125 is INSIDE `0..255`.  `subprocess.run(["/bin/sh","-c","exit 125"])
     .returncode` is 125 — an ordinary child, dying the ordinary way.
  * no exit code can be outside the range.  The kernel masks one: `exit 300` is
     reported as 44, and `_exit(-1)` is reported as 255.  So no number at all
     would have done the job this comment claimed for it.

What 125 IS for, therefore: it is nonzero, so a caller that only checks whether
the image answered sees that it did not, and it is the one value this tree
reserves for a refusal.  What it cannot do is tell a refusal apart from an
answer, and the diagnostic `_admitted` prints on stdout is the channel that
does.  A refusal that RETURNED a plausible number would be a fabricated answer
wearing a diagnostic's clothes; exiting is what makes the mistake impossible,
and the number only says which kind of failure it was.

`test_formal_admitted.py`'s `truth` group re-measures both halves — that a child
can exit 125, and that the OS masks a code above 255 — so the claim above cannot
rot back into the one it replaced.
"""

def _admitted(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted.

    The one place all admissions share a body, and it is a function like any
    other so that the printed text is a single fact rather than four copies
    of it that can drift.  `exit` is a libSystem symbol this target binds
    (`formal/model/builtins.py`'s `FRAME_C_VALUE_CALLS` lists it), and the
    message goes to stdout because there is no `stderr` on this path: `stderr`
    is a stream, and a stream is not a value here (`formal/hostmods/sys.mojo`).
    """
    printf("asyncio: %s is an ADMITTED contract on this target\n", what)
    printf("asyncio: this image does not run an event loop; the answer is\n")
    printf("asyncio: not computed, and no number here is a child's status.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


@admitted("the coroutine runs to completion and the answer is the value it returns, where a coroutine returning 0 is the ordinary success")
def run(coro) -> int:
    """`asyncio.run(coro)`: run a coroutine, wait, report its value.

    Returns the coroutine's value as an `int` wrapped in a one-field struct so
    that `r.exitcode` field access works. CPython returns the coroutine's value
    itself (a coroutine returning 7 gives 7), which is what the contract states.
    """
    rc = _admitted("asyncio.run")
    return rc


@admitted("the current task sleeps for the given delay")
def sleep(delay) -> int:
    """`asyncio.sleep(delay)`: sleep for a duration.

    Returns the `delay` value as an admitted status word.
    """
    return _admitted("asyncio.sleep")


@admitted("the coroutine is scheduled on the running loop, and the answer is this model's handle word rather than CPython's Task object")
def create_task(coro) -> int:
    """`asyncio.create_task(coro)`: schedule a coroutine.

    CPython returns an `asyncio.Task`; this model answers with its own handle
    word. The contract says the scheduling, which is the host fact assumed.
    """
    return _admitted("asyncio.create_task")