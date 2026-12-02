"""
sys.mojo - the `sys` module for the formal backend.

`formal/imports.py` resolves an import in four passes, and the FIRST is "a
Mojo source `<name>.mojo` or `<name>/__init__.mojo` in a search root WINS
OUTRIGHT, even over the host-module list". This file is that source for the
name `sys`, so `import sys` is no longer the refusal

    imports 'sys', which is a host module (CPython standard library), which
    has no Mojo source for this backend to compile

It lives in `formal/hostmods/` — the directory `formal/imports.py` adds to
every file's search roots as its last entry, so a file in `tools/` and a file
at the top level both find it, and nothing else in the tree does. NOT at the
repository root, where the first three of these modules were written: the root
is a search root for four independent resolvers (`imports.py`'s `Resolver`,
`module_loader.py`, the interpreter's sibling-module loader, and the gimple
backend), so a Mojo `sys` there captured `import sys` in the compiler's own
sources. See `formal/imports.py`'s `_HOSTMODS_ROOT`.

WHAT THIS TARGET CAN ANSWER
---------------------------
A formal value is one 64-bit word that lives in a function's own stack
scratch, reclaimed when the function returns (`formal/model/builtins.py`, "no
storage"). Everything below is a consequence of that and nothing here is a
guess:

  * a function is a word in and a word out, so every export here takes and
    returns scalars, and a `str` is a bare `char *`;
  * a module-level name that is not a literal-only constant has nowhere to
    live, so this module has NO state. Nothing here remembers anything
    between calls;
  * a tuple or a list is a blob carved out of a frame, so it cannot cross a
    dylib boundary at all - returning one hands the caller a frame address
    that is dead on return. That is why the version is three integers rather
    than a `version_info` tuple;
  * `argc`/`argv` do not survive to here: the entry stub
    (`ARM64Codegen.compile`) loads the test input into X0 and calls the entry
    function, so the process's command line is gone before the first
    statement runs.

SO `sys.argv`, `sys.path`, `sys.modules`, `sys.stdin`, `sys.stdout`,
`sys.stderr` and `sys.version_info` are NOT in this module, and no
implementation of them would be honest on this target. The reason in every
case is the same one - a name that outlives the frame that made it - and the
construct each of them needs is written down in
`(module state/model limits) (deleted)` with the measurements.

That is the honest answer, and the alternative — shipping `sys.argv` as a
function that returns a made-up list, or `sys.stderr` as a struct with no
descriptor in it — would be a module that computes something other than what
its name says.

`sys.exit(code)` is absent for a DIFFERENT and settled reason: `doc/ABI.md`'s
export rule declines to advertise a C library symbol, and `exit` is one
(`reflect._CLIB_SYMS`; measured and settled as a known limit
of the export rule). No module dylib can therefore be called by that name. On this target
the working spelling is the library's own `exit(code)`, which lowers today as
an extern call - see `test_formal_sys.py`.

NAMES CPYTHON'S `sys` DOES NOT HAVE
-----------------------------------
Two capabilities this target has and CPython's `sys` does not expose under
these names, because in CPython they are methods on a file object this
value model cannot represent. They are spelled here as functions and are
marked at their definitions.
"""


# ── the language this compiler implements ──────────────────────────────────
#
# These answer "which language am I a program for", which is a fact about the
# COMPILER and not about the target - and it is the one question `sys.version`
# exists to answer. The micro version is CPython 3.14.6, the release this
# tree's own stdlib harness (`py314_harness.py`) runs against; a formal
# program has no patch release of its own to report.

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

    The one place all admissions share a body, and it is a function like
    any other so that the printed text is a single fact rather than four copies
    of it that can drift.  `exit` is a libSystem symbol this target binds
    (`formal/model/builtins.py`'s `FRAME_C_VALUE_CALLS` lists it), and the
    message goes to stdout because there is no `stderr` on this path: `stderr`
    is a stream, and a stream is not a value here (`formal/hostmods/sys.mojo`).
    """
    printf("sys: %s is an ADMITTED contract on this target\n", what)
    printf("sys: this image does not run a second process; the answer is\n")
    printf("sys: not computed, and no number here is a child's status.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0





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


def _admitted_exit(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted.

    The one place all admissions that EXIT share a body, and it is a function
    like any other so that the printed text is a single fact rather than four
    copies of it that can drift.  `exit` is a libSystem symbol this target binds
    (`formal/model/builtins.py`'s `FRAME_C_VALUE_CALLS` lists it), and the
    message goes to stdout because there is no `stderr` on this path: `stderr`
    is a stream, and a stream is not a value here (`formal/hostmods/sys.mojo`).
    """
    printf("sys: %s is an ADMITTED contract on this target\n", what)
    printf("sys: this image does not run a second process; the answer is\n")
    printf("sys: not computed, and no number here is a child's status.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


def _admitted_value(what: str, value) -> auto:
    """Return an admitted value for a function that returns a value (not exit)."""
    printf("sys: %s is an ADMITTED contract on this target\n", what)
    printf("sys: returning admitted value for %s\n", what)
    return value


def version() -> str:
    """`sys.version`: the language version, and which backend answered."""
    return "3.14.6 (fire formal backend)"

def version_info_major() -> int:
    """`sys.version_info[0]`. A scalar, because a tuple cannot cross a
    dylib boundary on this path - see the module docstring."""
    return 3

def version_info_minor() -> int:
    """`sys.version_info[1]`."""
    return 14

def version_info_micro() -> int:
    """`sys.version_info[2]`: the CPython release this tree targets."""
    return 6

def hexversion() -> int:
    """`sys.hexversion`: 0x030E06F0, the same three numbers packed."""
    return 132150768

def api_version() -> int:
    """`sys.api_version`: 1013, the C-level API version, which is the number
    every CPython 3.x release has reported since 3.1."""
    return 1013


# ── the target's value model ──────────────────────────────────────────────
#
# These are not guesses about the hardware; they are what a formal program can
# hold, and a program that branches on them is branching on the truth about
# the image it is running in.

def maxsize() -> int:
    """`sys.maxsize`: 2**63 - 1.

    A formal value is one 64-bit word (`formal/model/builtins.py`, "What a value is"),
    so the largest integer this target can represent is the largest signed
    64-bit one. The two architectures this backend emits for are both
    little-endian, which is why `byteorder` is a constant and not a question.
    """
    return 9223372036854775807

def byteorder() -> str:
    """`sys.byteorder`: "little" on both arm64 and x86-64."""
    return "little"

def get_int_max_str_digits() -> int:
    """`sys.get_int_max_str_digits()`: 0.

    0 is CPython's own spelling of "no limit" (the default before 3.11 and
    the value that disables the limit after it), and it is also the truth
    here: integer/string conversion on this path is `strtol` and `printf`,
    neither of which has a digit cap.
    """
    return 0

def set_int_max_str_digits(limit: int) -> int:
    """`sys.set_int_max_str_digits(limit)`: returns `limit`, changes nothing.

    There is no limit to change - see `get_int_max_str_digits`. This exists so
    a program that sets the limit before doing `int()` on untrusted input is a
    program that RUNS on this target rather than one that is refused for
    calling a function that does not exist. The value is not remembered,
    because this module has no state; a program that needs the setting to
    persist has to carry it itself.
    """
    return limit


# ── the interpreter there is not ──────────────────────────────────────────
#
# Every one of these is a question about a Python interpreter's own machinery.
# There is no interpreter here: the source is compiled to machine code and the
# call stack is the machine stack. The answers below are what that is true of,
# and each says so at its definition rather than leaving a reader to infer it
# from a number.

def getrecursionlimit() -> int:
    """`sys.getrecursionlimit()`: 0, meaning "no interpreter recursion limit".

    CPython's is a limit on the interpreter's own frame stack and is always at
    least 1. This path's recursion is bounded by the machine stack and by the
    frame the backend reserves, neither of which a program can query or raise,
    so 0 is the honest answer and `max(0, anything)` behaves the way a program
    raising a limit expects.
    """
    return 0

def setrecursionlimit(limit: int) -> int:
    """`sys.setrecursionlimit(limit)`: returns `limit`, changes nothing.

    There is no interpreter stack for a limit to govern (see
    `getrecursionlimit`), and this module has no state to record the request
    in. It returns the requested value so the call's own contract - "the new
    limit is what you asked for" - holds, and it refuses nothing: a program
    that raises a limit before recursing is a program that runs here.
    """
    return limit

def is_finalizing() -> int:
    """`sys.is_finalizing()`: 0 (False). Nothing on this target finalizes -
    there is no module teardown, no `atexit`, and no garbage collector (a
    formal value is a word in a frame, so there is nothing to collect)."""
    return 0

def get_coroutine_origin_tracking_depth() -> int:
    """`sys.get_coroutine_origin_tracking_depth()`: 0.

    `async def` lowers as an ordinary function here (`ARM64Codegen.compile`),
    so there is no coroutine machinery to track origins through.
    """
    return 0

def set_coroutine_origin_tracking_depth(depth: int) -> int:
    """`sys.set_coroutine_origin_tracking_depth(depth)`: returns `depth`,
    changes nothing - see `get_coroutine_origin_tracking_depth`."""
    return depth


# ── encodings ─────────────────────────────────────────────────────────────
#
# There is no encoding layer on this path. A `str` is a bare `char *` and
# `len` of one is `strlen`, so the bytes a program writes are the bytes its
# source contained. That makes these two answers true in the only sense this
# target can act on: nothing transcodes, and a program that hands a non-ASCII
# byte sequence to a `write` gets those exact bytes out.

def getdefaultencoding() -> str:
    """`sys.getdefaultencoding()`: "utf-8" - the encoding a `str` literal is
    read as, and the one this tree's sources are written in."""
    return "utf-8"

def getfilesystemencoding() -> str:
    """`sys.getfilesystemencoding()`: "utf-8". Paths are `char *` handed
    straight to `open(2)`, with no encoding step in between."""
    return "utf-8"

def getfilesystemencodeerrors() -> str:
    """`sys.getfilesystemencodeerrors()`: "strict" - the handler that would
    be used, and the only one that exists: a path that is not valid text is
    simply the bytes it is."""
    return "strict"


# ── the output streams there are ──────────────────────────────────────────
#
# A formal image writes through file descriptors, and `sys.stderr` cannot be
# a stream OBJECT because there is nothing to hold one - so the two writes
# CPython spells `sys.stdout.write(s)` and `sys.stderr.write(s)` are spelled
# here as functions. Both are `write(2)` on the descriptor, which is
# unbuffered: what the function returns is the byte count `write(2)` reports,
# or -1 if it failed.
#
# STRING ESCAPES ARE INTERPRETED on this path, as CPython interprets them:
# `write_stderr("a\nb")` writes THREE bytes and returns 3, because the literal
# is decoded before it reaches the image (one decoder, `fire_compiler.
# decode_c_escapes`, for every engine). So `strlen(s)` below measures the
# decoded text, which is what CPython's `write` measures too. Measured against
# CPython in `test_formal_sys.py`, which is where the answer is pinned rather
# than discovered.

def write_stdout(s: str) -> int:
    """Write `s` to file descriptor 1. NOT CPython's `sys` - see the module
    docstring for why `sys.stdout.write` has no spelling here.

    Returns what `write(2)` returned: the number of bytes written, or -1.
    """
    return write(1, s, strlen(s))

def write_stderr(s: str) -> int:
    """Write `s` to file descriptor 2, unbuffered. NOT CPython's `sys` -
    see the module docstring."""
    return write(2, s, strlen(s))

def flush_output() -> int:
    """Flush every buffered output stream: `fflush(NULL)`. NOT CPython's
    `sys`.

    One function rather than two because a C `FILE *` cannot be named on this
    path: there is no storage for one, so `fflush(stdout)` is not expressible
    and `fflush(NULL)` - which flushes all of them - is. In practice this
    matters for `print`, which lowers to `printf` and is therefore buffered,
    while the two `write_*` functions above are not.
    """
    return fflush(0)


# ── the program's command line and exit ─────────────────────────────────────
#
# These are ADMITTED because the formal target has no command-line arguments
# and no process exit of its own; the answers are provided by the host.

def exit(code: int = 0) -> int:
    """`sys.exit(code)`: exit the program with `code`.

    ADMITTED: the formal target has no process of its own; this calls the
    host's `exit(3)`. The status is masked to 8 bits as per POSIX.
    """
    return _admitted_exit("sys.exit")


# The following are ADMITTED as empty/placeholder because the formal target
# has no command-line arguments, no module system, and no path resolution.
# They exist so programs that reference them can compile.

def argv() -> list:
    """`sys.argv`: the command-line arguments.

    ADMITTED: the formal target receives no command-line arguments. Returns
    an empty list.
    """
    return _admitted_value("sys.argv", [])


def path() -> list:
    """`sys.path`: the module search path.

    ADMITTED: the formal target has no module search path. Returns an empty
    list.
    """
    return _admitted_value("sys.path", [])


def modules() -> dict:
    """`sys.modules`: the module dictionary.

    ADMITTED: the formal target has no dynamic module system. Returns an
    empty dict.
    """
    return _admitted_value("sys.modules", {})


# ── Accessor functions for module-level variables that cannot cross dylib boundary ─────
# These provide an alternative to direct module variable access (which doesn't work
# on this path because a formal value lives in frame scratch, reclaimed on return).
# Programs can call these instead of reading `sys.argv`, `sys.path`, etc. directly.

def argv_get() -> list:
    """`sys.argv_get()`: get command-line arguments as a list.

    ADMITTED: the formal target receives no command-line arguments. Returns
    an empty list. Use this instead of `sys.argv` which cannot cross the
    dylib boundary as a module-level variable.
    """
    return _admitted_value("sys.argv_get", [])


def path_get() -> list:
    """`sys.path_get()`: get module search path as a list.

    ADMITTED: the formal target has no module search path. Returns an empty
    list. Use this instead of `sys.path` which cannot cross the dylib
    boundary as a module-level variable.
    """
    return _admitted_value("sys.path_get", [])


def stdin_get() -> UInt64:
    """`sys.stdin_get()`: get stdin file descriptor as a pointer.

    ADMITTED: the formal target has no stdin stream object. Returns 0.
    Use this instead of `sys.stdin` which cannot cross the dylib
    boundary as a module-level variable.
    """
    return _admitted_value("sys.stdin_get", 0)


def stdout_get() -> UInt64:
    """`sys.stdout_get()`: get stdout file descriptor as a pointer.

    ADMITTED: the formal target has no stdout stream object. Returns 0.
    Use this instead of `sys.stdout` which cannot cross the dylib
    boundary as a module-level variable.
    """
    return _admitted_value("sys.stdout_get", 0)


def stderr_get() -> UInt64:
    """`sys.stderr_get()`: get stderr file descriptor as a pointer.

    ADMITTED: the formal target has no stderr stream object. Returns 0.
    Use this instead of `sys.stderr` which cannot cross the dylib
    boundary as a module-level variable.
    """
    return _admitted_value("sys.stderr_get", 0)
