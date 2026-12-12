#!/usr/bin/env python3
"""Build `os` and `os.path` for the formal backend and RUN them, against
CPython's own answers.

    python3 test_formal_os.py [-v] [group ...]

Why an oracle rather than a table of expected strings. `os.path` here is a
transcription of CPython's `posixpath`/`genericpath` — `dirname`, `basename`,
`split`, `splitext`, `normpath`, `join`, `relpath` — and a transcription is
exactly the kind of thing that is right on the inputs you tried and wrong on
the one you did not. So every case below is run TWICE: once through
`python3 fire.py build --formal --no-prove` and executed, and once through the
`posixpath` in this process, and the two answers have to be equal. Nothing in
this file states what `dirname("a/b/")` is; it asks.

The same argument applies to the filesystem half, with the oracle being the
real filesystem: the program under test creates, renames, chmods and removes a
fixture tree, and the assertions are made afterwards by `os.path.exists`,
`os.stat` and friends in this process. A module that computed a plausible
number instead of doing the operation cannot pass that.

Building and RUNNING, not building. `test_formal.py` typechecks the generated
proof and never executes the image, and an entire class of Mach-O emission bug
can be green there; every case here exits with a status this file checks.

Groups: `strings`, `posixpath`, `fs`, `env`, `dirs`, `blob`, `inplace`. With no
argument, all of them. `posixpath` is the `strings` corpus and the same oracle
under CPython's other name for the same module, which is what a re-export needs
to be measured rather than assumed. `inplace` is the one that builds nothing:
`os.path`'s `join` once wrote past the end of a `malloc`'d block on its
trailing-separator branch, answered correctly, and passed every differential in
this file — so the property it checks is the property a corpus cannot see.
"""
import argparse
import os
import posixpath
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import BudgetExceeded, run_captured  # noqa: E402

# The `~name` half of `expanduser` reads the PASSWORD DATABASE, so the name it
# is asked about has to be a user this machine has. `root` is the one every
# POSIX has; `getpass.getuser()` is the one this session is, so the test is not
# green only on a host where root's home directory is `/var/root`. Both are
# read here and interpolated into the generated program rather than written into
# it, because a literal user name in a Mojo source is a test that fails on
# every machine but this one.
USER_TILDE = "~" + pwd.getpwuid(os.getuid()).pw_name
USER_HOME = pwd.getpwuid(os.getuid()).pw_dir

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
# `BUILD_TIMEOUT` is this file's COMPILE budget and keeps its wall clock. Every
# image run goes through `run_captured` -> `exec_budget.run_program`, bounded by
# CPU time (`RUN_CPU_BUDGET_S`, 10 s against images that execute in
# milliseconds). The wall budget it replaces was `RUN_TIMEOUT = 60`, and a
# loaded machine reaches a wall bound with a healthy image: the 2026-12-09 gate
# reported a 0.15 s program as `timed out after 120 seconds` (see
# `exec_budget.py`), and inside a test file that reads as a defect in the
# module under test, which here is `os`.
BUILD_TIMEOUT = 300

# The strings every path case is run over. Chosen for the shapes rather than
# for the words: an empty path, a bare name, one separator, two adjacent
# separators, a trailing separator, a leading separator, a doubled leading
# separator (which CPython's `split` treats as significant and a naive
# transcription does not), a dot file, a leading run of dots, a name that is
# only dots, a `.` component, a `..` component, a `..` that has nothing to pop,
# and a path with an extension in a directory component rather than in the
# name.
#
# The four `//`-shaped entries at the end are the POSIX classes the ROOT rule
# turns on, and they are here because `realpath` and `splitroot_root` are two
# functions that take different answers for the same input: CPython's `normpath`
# KEEPS an exactly-two leading slash and CPython's `realpath` DROPS it, so a
# corpus with only `"//a"` cannot tell the two rules apart. `"//a/b"` is the
# same class with a tail, `"///a"` and `"////"` are the two that are NOT the
# POSIX case, and `""`/`"/"` are in the corpus already.
STRINGS = [
    "", "a", "a/b", "a/b/c", "/", "//", "///", "/a", "//a", "a/", "a//",
    "a/b/", "a/./b", "a/../b", "a/b/..", "a/..", "..", ".", "./", "../..",
    "a/b/c.txt", "a.b/c", "/a/b/", "x/y.tar.gz", "...", "..a", "a..b",
    "a/b.c/d", "dir.d/file", "a b/c d", "-", "a/-",
    "//a/b", "///a", "////",
]

# (label, the call with one %s, the CPython answer as a tuple, "s" or "i")
#
# `s` prints the value as a string and compares it with `[%s]`; `i` prints it
# as an integer, which is what a predicate has to be compared as — `printf`
# with `%s` on a word prints a pointer, and a test that used it would be
# comparing addresses.
ONE_ARG_CASES = [
    ("dirname", "dirname(%s)", lambda a: (posixpath.dirname(a),), "s"),
    ("basename", "basename(%s)", lambda a: (posixpath.basename(a),), "s"),
    ("split", "split(%s)", lambda a: posixpath.split(a), "s"),
    ("splitext", "splitext(%s)", lambda a: posixpath.splitext(a), "s"),
    ("normpath", "normpath(%s)", lambda a: (posixpath.normpath(a),), "s"),
    ("isabs", "isabs(%s)", lambda a: (int(posixpath.isabs(a)),), "i"),
    ("splitdrive", "splitdrive(%s)", lambda a: posixpath.splitdrive(a), "s"),
    # `realpath` is in this corpus rather than only in the `fs` group's one
    # case because it is CWD-RELATIVE for every path that does not resolve, and
    # so is `normpath`'s answer for those paths: a corpus that could not run it
    # over `//a`, `a/b` and `..` would not have found the `//` divergence,
    # which is exactly the corpus gap that hid it.
    ("realpath", "realpath(%s)", lambda a: (posixpath.realpath(a),), "s"),
    # The ROOT, as one word: `splitroot`'s element 1, not element 0 — the drive
    # is `""` on this target for every path, so element 0 would answer `""` for
    # an absolute path and look right for a relative one.
    ("splitroot_root", "splitroot_root(%s)",
     lambda a: (posixpath.splitroot(a)[1],), "s"),
]


def commonprefix2(a, b):
    """`posixpath.commonprefix` over TWO strings.

    CPython only exposes it for a list, and this module takes two arguments —
    a variadic `*paths` is refused on this path, and a list would need a
    length known at build time. This is CPython's own body, transcribed:

        s1 = min(m)
        for i, c in enumerate(s1):
            if c != m[i][i]:
                return s1[:i]
        return s1

    which is a character-wise comparison, NOT a path-component one — so
    `commonprefix("a/b", "a/c")` is `"a/"` and not `"a"`, and the test asserts
    the module agrees about that too.
    """
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return a[:i]
    return a[:n]


# Where CPython RAISES and this module has no exception to raise, the answer it
# gives instead is pinned here rather than left in a docstring — a documented
# deviation that nothing checks is a claim, and this is the only one in the
# module. `posixpath.relpath("")` is a `ValueError`; here an empty `path` is
# the working directory, so `relpath("", "a")` is `".."`, which is what
# `relpath` says when the two paths are the same one and one is below the
# other. There is no `try`/`except` on this path at all (FORMAL.md phase 7).
DEVIATION_CASES = [
    ("relpath-empty", 'relpath("", "a")', ".."),
]


# The two-argument functions, each with its own set of pairs.
#
# `join` is run over a cross product rather than over one list, because the
# interesting behaviour is in the INTERACTION: an absolute second component
# discards the first, an empty first component contributes no separator, and a
# trailing separator on the first is not doubled. One list of hand-picked pairs
# would miss the case where the two halves come from different rules.
JOIN_SECONDS = ["", "b", "b/c", "/abs", ".", "..", "a/", "a//", "a/./b",
                "a/../b", "b.c", "/", "x/"]
JOIN_FIRSTS = ["a", "a/b", "/a", "", ".", "a/", "/"]

RELPAIRS = [("a/b/c", "a"), ("a/b/c", "/a"), ("/a/b", "/a/b/c"), ("/a", "/a"),
            (".", "a/b"), ("a", "a"), ("a/..", "a/b"), ("/a/b/../c", "/a"),
            ("/x/y/z", "/x"), ("x", "/"), ("a//b", "/a//b"),
            ("a/b", ""), (".", "."), ("/", "/")]

PREFIX_PAIRS = [("abcd", "abcd"), ("abcd", "abxx"), ("abxx", "abcd"),
                ("a/b", "a/c"), ("", "x"), ("x", ""), ("", ""),
                ("/a/b", "/a/c"), ("abc", "ab"), ("ab", "abc")]

TWO_ARG_CASES = [
    ("join", "join(%s, %s)", posixpath.join,
     [(a, b) for a in JOIN_FIRSTS for b in JOIN_SECONDS]),
    ("relpath", "relpath(%s, %s)", posixpath.relpath, RELPAIRS),
    ("commonprefix", "commonprefix(%s, %s)", commonprefix2, PREFIX_PAIRS),
]


# The OMITTED-argument spelling of a function CPython gives a default: the
# one-argument `relpath(path)` must materialize `start="."` across the dylib
# boundary. The corpus is the first elements of `RELPAIRS` — the paths already
# exercised with an explicit `start` — and it is its own list because
# `posixpath.relpath("")` raises `ValueError` and the one-argument form is a
# different question from `DEVIATION_CASES` above.
DEFAULT_CASES = [
    ("relpath-default", "relpath(%s)",
     lambda a: (posixpath.relpath(a),), "s", [p[0] for p in RELPAIRS]),
]


def mojo_string(s):
    """A Mojo string literal for `s`.

    The four escapes a path can contain that a Mojo literal has to spell, and
    nothing else: a fixture path with a quote or a backslash in it would
    otherwise be a source-level difference between the two runs, which is the
    kind of difference an oracle must not have.
    """
    out = s.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + out + '"'


# The record terminator. NOT a newline, and for a reason that does not expire:
# a separator this suite can read back WITHOUT asking whether the image decoded
# a literal. `@@` is two bytes that a real newline cannot collide with, so every
# program in this file emits its records back to back and this token is what
# separates them. The `printf` string-escape question behind the old wording is
# recorded in the pointer value model work (see commits), and `test_formal_run.py`'s
# harness cases avoid line-structured output for the same reason.
REC = "@@"


def emit_case(label, ai, call, kind, nparts):
    """The lines of Mojo that evaluate one case and print it.

    The printed form is `label|argindex|partindex|value` followed by `REC`, with
    a string value wrapped in `[...]` so that an empty one is visible and a
    value containing a `|` cannot be confused with two fields.
    """
    if nparts == 1:
        body = [f"    r = {call}"]
        fmt = "[%s]" if kind == "s" else "%d"
        body.append(f'    printf("{label}|{ai}|0|{fmt}{REC}", r)')
    else:
        body = [f"    p0, p1 = {call}"]
        for k in (0, 1):
            body.append(f'    printf("{label}|{ai}|{k}|[%s]{REC}", p{k})')
    return body


def render(values, kind):
    return f"[{values}]" if kind == "s" else str(values)


def build_strings_program(module="os.path"):
    """The whole `strings` group as one program, plus the expected output.

    One program rather than one per case: the module is compiled once, so a
    hundred cases cost one build, and a failure in the module is reported once
    with its message instead of a hundred times as a timeout.

    `module` is the SPELLING the program imports from, and the only thing it
    changes: the corpus, the emitted calls and every expected answer are the
    same, and the oracle is this process's own `posixpath` either way. That is
    what makes the `posixpath` group a measurement of the RE-EXPORT rather than a
    second copy of the corpus — see `group_posixpath`.
    """
    imports = sorted({c[1].split("(")[0] for c in ONE_ARG_CASES}
                     | {c[0] for c in TWO_ARG_CASES}
                     | {c[1].split("(")[0] for c in DEFAULT_CASES})
    lines = [f"from {module} import " + ", ".join(imports), "",
             "def main(n):"]
    expected = []
    for label, tmpl, py, kind in ONE_ARG_CASES:
        for ai, a in enumerate(STRINGS):
            want = py(a)
            lines += emit_case(label, ai, tmpl % mojo_string(a), kind, len(want))
            for k, v in enumerate(want):
                expected.append(f"{label}|{ai}|{k}|{render(v, kind)}")
    for label, tmpl, py, pairs in TWO_ARG_CASES:
        for ai, (a, b) in enumerate(pairs):
            want = (py(a, b),)
            lines += emit_case(label, ai, tmpl % (mojo_string(a),
                                                  mojo_string(b)), "s", 1)
            expected.append(f"{label}|{ai}|0|[{want[0]}]")
    for label, call, want in DEVIATION_CASES:
        lines += emit_case(label, 0, call, "s", 1)
        expected.append(f"{label}|0|0|[{want}]")
    for label, tmpl, py, kind, corpus in DEFAULT_CASES:
        for ai, a in enumerate(corpus):
            want = py(a)
            lines += emit_case(label, ai, tmpl % mojo_string(a), kind, len(want))
            for k, v in enumerate(want):
                expected.append(f"{label}|{ai}|{k}|{render(v, kind)}")
    lines.append("    return 0")
    return "\n".join(lines) + "\n", expected


FS_PROGRAM = """\
from os import getcwd, chdir, makedirs, mkdir, rmdir, remove, unlink
from os import rename, replace, chmod, getenv, putenv, unsetenv
from os.path import exists, isfile, isdir, getsize, join, abspath, realpath
from os.path import relpath, expanduser

# One record per fact, so that a key never contains a space: the harness
# splits a record on its first space and a key with one in it would be
# mis-parsed rather than mis-compared.
def show(tag, p):
    printf("%s-exists=%d@@", tag, exists(p))
    printf("%s-isfile=%d@@", tag, isfile(p))
    printf("%s-isdir=%d@@", tag, isdir(p))

def main(n):
    root = {root}
    # ── the four predicates, on the four shapes a path can have ──
    show("file", join(root, "f.txt"))
    show("dir", join(root, "d"))
    show("missing", join(root, "nope"))
    show("under-missing", join(root, "nope/deeper"))
    printf("size=%d@@", getsize(join(root, "f.txt")))
    printf("size-missing=%d@@", getsize(join(root, "nope")))
    # ── making and removing directories ──
    printf("mkdir=%d@@", mkdir(join(root, "one"), 511))
    printf("mkdir-again=%d@@", mkdir(join(root, "one"), 511))
    printf("makedirs=%d@@", makedirs(join(root, "a/b/c"), 511))
    show("made", join(root, "a/b/c"))
    printf("makedirs-again=%d@@", makedirs(join(root, "a/b/c"), 511))
    printf("makedirs-deep=%d@@", makedirs(join(root, "a/b/c/d/e"), 511))
    printf("makedirs-kept=%d@@", makedirs(join(root, "p/q/r"), 511))
    # The OMITTED-argument spelling, which is CPython's one-argument form: the
    # default is materialized at the call site from the callee's own
    # declaration (`formal/imports.py::external_declarations`). A default that
    # did not survive the dylib boundary would leave the argument register
    # holding whatever the caller last put there, so a `mode` of 0 here would
    # make a real directory nobody can enter.
    printf("mkdir-default=%d@@", mkdir(join(root, "one-default")))
    printf("makedirs-default=%d@@", makedirs(join(root, "q/r/s")))
    show("made-default", join(root, "q/r/s"))
    show("made-deep", join(root, "p/q/r"))
    # The mode OMITTED, which is CPython's `mode=0o777` default. The oracle
    # for the mode is a directory CPython's own `os.mkdir`/`os.makedirs`
    # create with THEIR defaults, checked from outside after the run.
    printf("mkdir-default=%d@@", mkdir(join(root, "def-one")))
    printf("makedirs-default=%d@@", makedirs(join(root, "def/a/b")))
    printf("rmdir=%d@@", rmdir(join(root, "a/b/c/d/e")))
    show("removed", join(root, "a/b/c/d/e"))
    printf("rmdir-missing=%d@@", rmdir(join(root, "a/b/c/d/e")))
    # A second deep tree, which is NOT removed: the checks above run before
    # the rmdir, so nothing this process can ask afterwards would confirm
    # them. Every path the oracle checks after the run is one the program
    # leaves behind.
    printf("remove=%d@@", remove(join(root, "f.txt")))
    show("removed-file", join(root, "f.txt"))
    printf("remove-again=%d@@", remove(join(root, "f.txt")))
    # ── renaming, and the atomic-overwrite spelling ──
    # `rename` and `replace` each get their own pair, and neither the source
    # nor the destination of a `replace` is touched again afterwards, so the
    # state the program leaves is the state the oracle can check.
    printf("touch=%d@@", write_file(join(root, "x1")))
    printf("rename=%d@@", rename(join(root, "x1"), join(root, "x2")))
    show("gone", join(root, "x1"))
    # A second rename whose result is never touched again, so that the state
    # the program LEAVES is the state this process can check afterwards. A
    # check made mid-program and a check made after it are different
    # assertions, and only the second one can have a real filesystem behind it.
    printf("touch4=%d@@", write_file(join(root, "z1")))
    printf("rename2=%d@@", rename(join(root, "z1"), join(root, "z2")))
    show("renamed", join(root, "z2"))
    show("gone2", join(root, "z1"))
    printf("touch2=%d@@", write_file(join(root, "y1")))
    printf("touch3=%d@@", write_file(join(root, "y2")))
    printf("replace=%d@@", replace(join(root, "y1"), join(root, "y2")))
    show("replaced-away", join(root, "y1"))
    show("replaced", join(root, "y2"))
    printf("unlink=%d@@", unlink(join(root, "x2")))
    show("unlinked", join(root, "x2"))
    printf("unlinked-size=%d@@", getsize(join(root, "x2")))
    # ── permissions, checked by the caller with os.stat ──
    printf("chmod=%d@@", chmod(join(root, "perm"), 384))
    printf("chmod-missing=%d@@", chmod(join(root, "no-such"), 384))
    # ── the working directory, and coming back from it ──
    printf("cwd-rel=[%s]@@", relpath(join(root, "a"), getcwd()))
    # `start` omitted, so this is CPython's one-argument `os.path.relpath`,
    # whose default `start` is `os.curdir` — the process's own directory.
    printf("relpath-omitted=[%s]@@", relpath(join(root, "a/b")))
    printf("chdir=%d@@", chdir(join(root, "a")))
    printf("cwd-in=%s@@", getcwd())
    printf("chdir-back=%d@@", chdir(root))
    printf("chdir-missing=%d@@", chdir(join(root, "nope")))
    # ── abspath and realpath of a path that is already absolute ──
    printf("abspath=%s@@", abspath("/x/./y/../z"))
    printf("realpath=%s@@", realpath("/"))
    # `expanduser`, against `$HOME`.
    printf("expanduser-tilde=[%s]@@", expanduser("~"))
    printf("expanduser-slash=[%s]@@", expanduser("~/sub"))
    printf("expanduser-other=[%s]@@", expanduser("~someone/sub"))
    # A `~name` for a user that EXISTS, which is a different code path from the
    # one above and used to be missing from this file entirely: `~someone`
    # resolves to nothing on any machine, so the branch that consults the
    # password database was never entered here and a model that answered every
    # `~name` unchanged would have passed. The two names are computed by this
    # process and interpolated, because they have to be users THIS machine has
    # — `root` for the one every POSIX has, and `getpass.getuser()` for the
    # one this session is, so the test is not green only on a host with root.
    printf("expanduser-named=[%s]@@", expanduser("~root"))
    printf("expanduser-named-slash=[%s]@@", expanduser("~root/sub"))
    printf("expanduser-self=[%s]@@", expanduser({user_tilde}))
    printf("expanduser-named-mid=[%s]@@", expanduser("~root/a/b"))
    printf("expanduser-abs=[%s]@@", expanduser("/abs"))
    # The two answers are PRINTED and compared by this process rather than
    # compared by the program. `rp == ap` is a real bug on this path, and not
    # one this test should be asserting around: the `==` of two values whose
    # kinds are both unclassified is an ADDRESS comparison, so two identical
    # strings compare unequal (FORMAL_string_equality_of_two_unclassified_words).
    # Comparing the printed strings here is also the stronger assertion — it
    # pins the fallback's actual value rather than a boolean derived from it.
    printf("realpath-missing=[%s]@@", realpath(join(root, "no-such")))
    printf("abspath-missing=[%s]@@", abspath(join(root, "no-such")))
    return 0


def write_file(p):
    h = open(p, "w")
    h.write("0123456789")
    h.close()
    return 0
"""


def build_env_program():
    """`getenv`/`putenv`/`unsetenv`, including the three cases that are easy to
    get wrong: a variable that is set to the empty string (which is not the
    same as unset), a variable that is not set at all (which takes the
    default), and a name that does not look like a name."""
    return """\
from os import getenv, getenv_or, putenv, unsetenv

def main(n):
    printf("unset-default=[%s]@@", getenv("FORMAL_OS_DEFINITELY_UNSET"))
    printf("unset-explicit=[%s]@@", getenv_or("FORMAL_OS_DEFINITELY_UNSET", "d"))
    printf("put=%d@@", putenv("FORMAL_OS_PROBE", "hello"))
    printf("get=[%s]@@", getenv("FORMAL_OS_PROBE"))
    printf("put-empty=%d@@", putenv("FORMAL_OS_PROBE", ""))
    printf("get-empty=[%s]@@", getenv("FORMAL_OS_PROBE"))
    printf("get-empty-default=[%s]@@", getenv_or("FORMAL_OS_PROBE", "d"))
    printf("overwrite=%d@@", putenv("FORMAL_OS_PROBE", "second"))
    printf("get2=[%s]@@", getenv("FORMAL_OS_PROBE"))
    printf("unset=%d@@", unsetenv("FORMAL_OS_PROBE"))
    printf("get3=[%s]@@", getenv("FORMAL_OS_PROBE"))
    printf("get3-default=[%s]@@", getenv_or("FORMAL_OS_PROBE", "gone"))
    printf("unset-again=%d@@", unsetenv("FORMAL_OS_PROBE"))
    return 0
"""


def build(src, out, cwd=None, backend=None):
    """Build `src` for the host's architecture, or for `backend` when given.

    The parameter exists for the REFUSAL rows, which are asserted on both
    architectures: a refusal raised by a shared build pass is one message for
    both, and the group that asserts it should be saying so rather than letting
    a one-sided check stand in for it. Answered rows still build for the host
    alone, because running a second image per row is not what this file is for.
    """
    cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove", "-o", out,
           src]
    if backend:
        cmd.append(f"--backend={backend}")
    p = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT, cwd=cwd or HERE)
    return p.returncode, (p.stderr or p.stdout or "")


def run(out, cwd=None):
    """`(rc, stdout, stderr)` for one image.

    A wedge or a starved child raises `exec_budget.BudgetExceeded` rather than
    reporting a number here, exactly as a wall timeout used to escape: `main`
    reports the GROUP as failed with the reason and the other groups still run.
    """
    p = run_captured([out], cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def parse(text):
    """`{key: value}` from the program's `label|index|part|value` records.

    Split on the record terminator rather than on lines, for the reason `REC`
    gives: the records are separated by a token rather than by a decoded byte,
    so reading them does not ask whether the image decoded a literal.
    """
    out = {}
    for chunk in text.split(REC):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        m = re.match(r"^([a-z_-]+)\|(\d+)\|(\d+)\|(.*)$", chunk)
        if m:
            out[(m.group(1), int(m.group(2)), int(m.group(3)))] = m.group(4)
        else:
            out[("?", 0, 0)] = chunk
    return out


def group_strings(tmpdir, verbose):
    src = os.path.join(tmpdir, "os_strings.mojo")
    program, expected = render_strings_program()
    with open(src, "w") as f:
        f.write(program)
    out = os.path.join(tmpdir, "os_strings")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    rc, stdout, stderr = run(out)
    if rc != 0:
        return False, f"exit {rc}, stderr {stderr.strip()[:200]!r}"
    got = parse(stdout)
    want = {}
    for line in expected:
        label, ai, part, value = line.split("|", 3)
        want[(label, int(ai), int(part))] = value
    bad = []
    for key in sorted(want, key=lambda k: (k[0], k[1], k[2])):
        if key not in got:
            bad.append(f"{key}: CPython says {want[key]!r}, the module printed "
                       f"NOTHING")
        elif got[key] != want[key]:
            bad.append(f"{key}: CPython says {want[key]!r}, the module says "
                       f"{got[key]!r}")
    if bad:
        return False, ("%d of %d answers differ from CPython's:\n      %s"
                       % (len(bad), len(want), "\n      ".join(bad[:20])))
    if verbose:
        print(f"      {len(want)} answers identical to CPython")
    return True, ""


def render_strings_program():
    return build_strings_program()


def group_posixpath(tmpdir, verbose):
    """`posixpath` — the SAME corpus, the SAME oracle, the other SPELLING.

    `formal/hostmods/posixpath.mojo` re-exports `os/path/__init__.mojo` under
    CPython's own name for it, so what this group asserts is that the
    RE-EXPORT is honest: every name it publishes reaches the same code, over the
    whole corpus and against the same CPython answers. A re-export is the one
    kind of module where "it built" says almost nothing — a name bound to the
    wrong function, or to nothing at all, still builds — so the differential is
    the whole of the test and there is deliberately no second corpus to keep in
    step: a divergence here is a wiring defect, and the corpus is already the one
    `os.path` is measured with.
    """
    src = os.path.join(tmpdir, "posixpath_strings.mojo")
    program, expected = build_strings_program("posixpath")
    with open(src, "w") as f:
        f.write(program)
    out = os.path.join(tmpdir, "posixpath_strings")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    rc, stdout, stderr = run(out)
    if rc != 0:
        return False, f"exit {rc}, stderr {stderr.strip()[:200]!r}"
    got = parse(stdout)
    want = {}
    for line in expected:
        label, ai, part, value = line.split("|", 3)
        want[(label, int(ai), int(part))] = value
    bad = []
    for key in sorted(want, key=lambda k: (k[0], k[1], k[2])):
        if key not in got:
            bad.append(f"{key}: CPython says {want[key]!r}, `posixpath` printed "
                       f"NOTHING")
        elif got[key] != want[key]:
            bad.append(f"{key}: CPython says {want[key]!r}, `posixpath` says "
                       f"{got[key]!r}")
    if bad:
        return False, ("%d of %d answers differ from CPython's:\n      %s"
                       % (len(bad), len(want), "\n      ".join(bad[:20])))
    if verbose:
        print(f"      {len(want)} answers identical to CPython, through the "
              f"`posixpath` spelling")
    return True, ""


def make_fixture(tmpdir):
    """The tree the `fs` group operates on, created by THIS process so that
    `os.stat` afterwards has something real to check.

    `realpath` because `/var/folders/…` and `/tmp` are symbolic links on
    macOS: the program prints absolute paths, and comparing those against
    CPython's un-resolved spelling would be a difference in the ORACLE rather
    than in the module.
    """
    root = os.path.realpath(os.path.join(tmpdir, "fx"))
    os.makedirs(os.path.join(root, "d"))
    with open(os.path.join(root, "f.txt"), "w") as f:
        f.write("0123456789")
    with open(os.path.join(root, "perm"), "w") as f:
        f.write("x")
    return root


def group_fs(tmpdir, verbose):
    root = make_fixture(tmpdir)

    def p(*parts):
        return os.path.join(root, *parts)

    # What the filesystem says BEFORE the program runs. Half the assertions
    # have to be taken here rather than after: the program deletes `f.txt` and
    # renames the rest, so asking `os.path.exists` afterwards would be asking
    # about the state the program left rather than the state it was given.
    def facts(tag, path):
        return {f"{tag}-exists": str(int(os.path.exists(path))),
                f"{tag}-isfile": str(int(os.path.isfile(path))),
                f"{tag}-isdir": str(int(os.path.isdir(path)))}

    want = {}
    want.update(facts("file", p("f.txt")))
    want.update(facts("dir", p("d")))
    want.update(facts("missing", p("nope")))
    want.update(facts("under-missing", p("nope", "deeper")))
    want["size"] = str(os.path.getsize(p("f.txt")))
    want["size-missing"] = "-1"
    src = os.path.join(tmpdir, "os_fs.mojo")
    with open(src, "w") as f:
        f.write(FS_PROGRAM.format(root=mojo_string(root),
                                  user_tilde=mojo_string(USER_TILDE)))
    out = os.path.join(tmpdir, "os_fs")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    rc, stdout, stderr = run(out)
    if rc != 0:
        return False, f"exit {rc}, stderr {stderr.strip()[:200]!r}"
    got = parse_kv(stdout)

    # …and what it says AFTER, for everything the program itself produced.
    want.update({
        "mkdir": "0",                 # it made this one
        "mkdir-again": "-1",          # EEXIST
        "makedirs": "0",
        "makedirs-again": "0",        # exist_ok: already there is not an error
        "makedirs-deep": "0",
        "rmdir": "0",
        "rmdir-missing": "-1",
        "remove": "0",
        "remove-again": "-1",
        "touch2": "0",
        "touch3": "0",
        "rename": "0",
        "replace": "0",
        "unlink": "0",
        "makedirs-kept": "0",
        "mkdir-default": "0",         # the mode OMITTED is CPython's 0o777
        "makedirs-default": "0",
        "chmod": "0",
        "chmod-missing": "-1",
        "cwd-rel": f"[{posixpath.relpath(p('a'), os.getcwd())}]",
        "relpath-omitted": f"[{posixpath.relpath(p('a', 'b'))}]",
        "chdir": "0",
        "cwd-in": p("a"),
        "chdir-back": "0",
        "chdir-missing": "-1",
        "abspath": posixpath.normpath("/x/./y/../z"),
        "realpath": posixpath.realpath("/"),
        "realpath-missing": f"[{posixpath.abspath(p('no-such'))}]",
        "abspath-missing": f"[{posixpath.abspath(p('no-such'))}]",
        "unlinked-size": "-1",
        "expanduser-tilde": f"[{os.environ['HOME']}]",
        "expanduser-slash": f"[{os.path.join(os.environ['HOME'], 'sub')}]",
        # A `~name` for a user that does NOT exist is returned unchanged, which
        # is what CPython does when it cannot resolve the name either. So is
        # this a check of the password database or not? It is a check of the
        # REFUSAL: the two cases below are the ones that read it, and they read
        # it through `pwd`, so the three together are the whole decision.
        "expanduser-other": "[~someone/sub]",
        "expanduser-named": f"[{pwd.getpwnam('root').pw_dir}]",
        "expanduser-named-slash":
            f"[{pwd.getpwnam('root').pw_dir}/sub]",
        "expanduser-self": f"[{USER_HOME}]",
        "expanduser-named-mid":
            f"[{pwd.getpwnam('root').pw_dir}/a/b]",
        "expanduser-abs": "[/abs]",
    })
    for tag, path in (("made", p("a", "b", "c")),
                      ("made-deep", p("p", "q", "r")),
                      ("made-default", p("q", "r", "s")),
                      ("removed", p("a", "b", "c", "d", "e")),
                      ("removed-file", p("f.txt")),
                      ("gone", p("x1")), ("renamed", p("z2")),
                      ("gone2", p("z1")),
                      ("replaced", p("y2")), ("replaced-away", p("y1")),
                      ("unlinked", p("x2"))):
        want.update(facts(tag, path))
    bad = []
    for k in sorted(want):
        if k not in got:
            bad.append(f"{k}: the module printed nothing for it")
        elif got[k] != want[k]:
            bad.append(f"{k}: module says {got[k]!r}, the filesystem says "
                       f"{want[k]!r}")
    # The mode is checked from OUTSIDE, after the program ran: 384 is 0600.
    try:
        mode = stat.S_IMODE(os.stat(p("perm")).st_mode)
    except OSError as e:
        bad.append(f"chmod produced no file to stat: {e}")
    else:
        if mode != 0o600:
            bad.append(f"chmod(…, 384) left mode {mode:o}, expected 600")
    # The mode OMITTED, compared against CPython's own default. The oracle is
    # a directory CPython's `os.mkdir`/`os.makedirs` create with THEIR
    # defaults, so the comparison is of the two defaults rather than of a
    # number typed here — the umask masks both the same way.
    for tag, ref, made in (
            ("mkdir", p("ref-default"), p("def-one")),
            ("makedirs", p("ref-default-tree"), p("def"))):
        try:
            if tag == "mkdir":
                os.mkdir(ref)
            else:
                os.makedirs(os.path.join(ref, "a", "b"))
            a = stat.S_IMODE(os.stat(ref).st_mode)
            b = stat.S_IMODE(os.stat(made).st_mode)
        except OSError as e:
            bad.append(f"{tag} default-mode comparison could not run: {e}")
            continue
        if a != b:
            bad.append(f"{tag} with the mode OMITTED left mode {b:o}, "
                       f"CPython's own default left {a:o}")
    if bad:
        return False, ("%d disagreements with the filesystem:\n      %s"
                       % (len(bad), "\n      ".join(bad[:20])))
    if verbose:
        print(f"      {len(want)} operations agree with the real filesystem")
    return True, ""


def group_env(tmpdir, verbose):
    src = os.path.join(tmpdir, "os_env.mojo")
    with open(src, "w") as f:
        f.write(build_env_program())
    out = os.path.join(tmpdir, "os_env")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    env = dict(os.environ)
    env.pop("FORMAL_OS_PROBE", None)
    p = run_captured([out], cwd=tmpdir, env=env)
    if p.returncode != 0:
        return False, f"exit {p.returncode}, stderr {p.stderr.strip()[:200]!r}"
    got = parse_kv(p.stdout)
    # CPython's own answers, in the same order, on the same starting state.
    name = "FORMAL_OS_PROBE"
    os.environ.pop(name, None)
    # Bracketed because the program prints `[%s]`, and an empty value has to
    # be visible as `[]` rather than as nothing at all.
    ref = {
        "unset-default": f"[{os.environ.get(name, '')}]",
        "unset-explicit": f"[{os.environ.get(name, 'd')}]",
        "put": "0",
        "get": "[hello]",
        "put-empty": "0",
        "get-empty": "[]",
        "get-empty-default": "[]",
        "overwrite": "0",
        "get2": "[second]",
        "unset": "0",
        "get3": "[]",
        "get3-default": "[gone]",
        # `unsetenv` on a variable that is not set is 0 on this target, and 0
        # is what the C library returns. CPython has no `unsetenv` at all —
        # `del os.environ[k]` raises `KeyError` — so there is no CPython answer
        # to compare against and the module's own answer is pinned here.
        "unset-again": "0",
    }
    bad = [f"{k}: module says {got.get(k)!r}, CPython says {v!r}"
           for k, v in ref.items() if got.get(k) != v]
    if bad:
        return False, ("%d disagreements with os.environ:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print(f"      {len(ref)} environment answers identical to CPython")
    return True, ""


def group_dirs(tmpdir, verbose):
    """`os.sep()` and the rest of the constants, which are FUNCTIONS here.

    A separate group because these are the ones whose SPELLING had to change:
    a module-level name is not exported as a word across a dylib boundary, so
    CPython's `os.sep` is `sep()` here. The test is that each one returns what
    the constant is, and the group exists so the deviation is pinned rather
    than merely documented.
    """
    src = os.path.join(tmpdir, "os_dirs.mojo")
    with open(src, "w") as f:
        f.write("""\
from os import sep, curdir, pardir, extsep, pathsep, linesep, devnull
from os.path import join, isabs, normpath, join_all, commonprefix
# `os` re-exports the four predicates CPython's `genericpath` defines, so
# BOTH `os.exists` and `os.path.exists` reach ONE definition. Checked in this
# group because its program imports none of those four names from `os.path`,
# and `from os.path import exists as e` would NOT do: an alias in a from-import
# is not honoured for a call into another image
# (FORMAL_from_import_alias_dangles_the_call).
from os import exists, isdir, isfile, getsize

def main(n):
    printf("sep=[%s]@@", sep())
    printf("curdir=[%s]@@", curdir())
    printf("pardir=[%s]@@", pardir())
    printf("extsep=[%s]@@", extsep())
    printf("pathsep=[%s]@@", pathsep())
    printf("linesep=[%s]@@", linesep())
    printf("devnull=[%s]@@", devnull())
    printf("join-sep=[%s]@@", join("a", "b"))
    printf("isabs-root=%d@@", isabs(sep()))
    printf("isabs-rel=%d@@", isabs(curdir()))
    printf("isabs-pardir=%d@@", isabs(pardir()))
    printf("normpath-dot=[%s]@@", normpath(join(curdir(), pardir())))
    xs = ["a", "b", "c"]
    printf("join_all=[%s]@@", join_all(xs))
    ys = ["only"]
    printf("join_all-one=[%s]@@", join_all(ys))
    printf("cp=[%s]@@", commonprefix("abcd", "abxx"))
    printf("reexists-tmp=%d@@", exists("/tmp"))
    printf("reisdir-tmp=%d@@", isdir("/tmp"))
    printf("reisdir-root=%d@@", isdir("/"))
    printf("reisfile-tmp=%d@@", isfile("/tmp"))
    printf("reisfile-devnull=%d@@", isfile(devnull()))
    printf("resize-devnull-ok=%d@@", 1 if getsize(devnull()) >= 0 else 0)
    printf("resize-missing=%d@@", getsize(join(sep(), "no-such-xyz")))
    return 0
""")
    out = os.path.join(tmpdir, "os_dirs")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    rc, stdout, stderr = run(out)
    if rc != 0:
        return False, f"exit {rc}, stderr {stderr.strip()[:200]!r}"
    ref = {
        "sep": f"[{os.sep}]",
        "curdir": f"[{os.curdir}]",
        "pardir": f"[{os.pardir}]",
        "extsep": f"[{os.extsep}]",
        "pathsep": f"[{os.pathsep}]",
        "linesep": f"[{os.linesep}]",
        "devnull": f"[{os.devnull}]",
        "join-sep": f"[{os.path.join('a', 'b')}]",
        "isabs-root": "1",
        "isabs-rel": "0",
        "isabs-pardir": "0",
        "normpath-dot": f"[{posixpath.normpath(posixpath.join(os.curdir, os.pardir))}]",
        "join_all": "[a/b/c]",
        "join_all-one": "[only]",
        "cp": f"[{posixpath.commonprefix(['abcd', 'abxx'])}]",
        "reexists-tmp": str(int(os.path.exists("/tmp"))),
        "reisdir-tmp": str(int(os.path.isdir("/tmp"))),
        "reisdir-root": str(int(os.path.isdir("/"))),
        "reisfile-tmp": str(int(os.path.isfile("/tmp"))),
        # `/dev/null` was where the `isfile` DEVIATION used to be pinned: this
        # module's `isfile` was `exists(p) and not isdir(p)`, which is
        # CPython's answer for a regular file, a directory, a link to either
        # and a path that is not there, and 1 where CPython says 0 for a
        # device node, a FIFO or a socket. It is `S_ISREG(st_mode)` read out of
        # the buffer `stat` fills now
        # (“FORMAL_stat_out_parameter_is_unreadable: `isfile` cannot be exact”), so this line is
        # CPython's own answer and a disagreement is a failure rather than a
        # documented exception. The `stat` group below is where the other two
        # of those three shapes are checked.
        "reisfile-devnull": str(int(os.path.isfile(os.devnull))),
        "resize-devnull-ok": "1",
        "resize-missing": "-1",
    }
    got = parse_kv(stdout)
    bad = [f"{k}: module says {got.get(k)!r}, CPython says {v!r}"
           for k, v in ref.items() if got.get(k) != v]
    if bad:
        return False, ("%d disagreements with the constants:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print(f"      {len(ref)} constants match CPython's values")
    return True, ""


def parse_kv(text):
    """`{key: value}` from `key=value@@` records.

    A key may contain one space (`makedirs-deep`, `isabs-root`), so the split
    is on the FIRST space, not the last — and a key never contains `=`, which
    is what makes one rule enough for both groups.
    """
    got = {}
    for chunk in text.split(REC):
        chunk = chunk.strip("\n").strip()
        if not chunk:
            continue
        k, sep, v = chunk.partition("=")
        if not sep:
            k, _, v = chunk.partition(" ")
        got[k] = v
    return got


BLOB_PROGRAM = """\
from os._syscalls import str_alloc, str_put
from re import escape
from os import listdir, listdir_len, listdir_get, listdir_free

# A CALLER-SUBSCRIPTABLE BLOB, and the two conventions a "blob" actually is.
#
# This is the capability a `collections.Counter` would be built on: `str_alloc`
# mallocs inside the dylib and hands back a POINTER, and this file writes
# through it with `p[i] = ...` and reads it back with `p[i]`.  Neither is a call
# into the module and neither is refused.
#
# Three things this group pins, each of which was measured and each of which is
# a place a reader gets it wrong:
#
#   1. THE LOCAL MUST BE ANNOTATED, and an unannotated one is now REFUSED
#      rather than quietly wrong.  `os._syscalls.str_alloc` is declared
#      `-> str`, so `var p = str_alloc(8)` says nothing about bytes and its
#      subscript is a CHARACTER read, which an image holding a non-ASCII
#      literal refuses by name.  `re.escape` is declared
#      `-> Pointer[UInt8]`, whose manifest signature is `uint8_t *` — not a
#      kind this path carries into an unannotated local — so `r[0]` used to
#      address the LOCAL's own storage: measured 0/0 where the buffer holds
#      65/66, while `printf("%s", r)` in the same program printed `AB`
#      correctly, and `r[0] = 90` built, ran and exited 0 writing to a slot
#      nothing reads.  A subscript through such a name is refused by name now
#      (BLOB_UNTYPED_PROGRAM below); the annotated spelling is the answer, and
#      BOTH arms here carry it — `var p: Pointer[UInt8]` and
#      `var annotated: Pointer[UInt8]`, answering 65/66.
#   2. THERE ARE TWO CONVENTIONS, not one.  `str_alloc` is RAW: byte 0 is byte
#      0.  `listdir` is HEADERED: byte 0 is the entry COUNT and byte `1 + i` is
#      entry `i`'s `malloc`'d pointer.  A container keyed on 0 collides with the
#      header, and the collision is silent.
#   3. THE HEADERED ONE IS NOT STORE-SAFE, and that is now REFUSED rather than
#      discovered at run time.  `listdir_free` frees `names[1 + i]` as a
#      pointer, so writing an integer into an entry word left the module freeing
#      a small integer: the build was silent and the program died in `free` with
#      SIGABRT, exit 134, on both architectures.  The `os` module now PUBLISHES
#      the convention (the `owned_blob` contract in its dylib manifest, declared
#      once in `formal/imports.py`'s `HOST_OWNED_BLOBS`) and an importer that
#      stores into such a blob is refused BY NAME, at the store, naming which
#      word is the count and which are the pointers.  BLOB_STORE_PROGRAM below is
#      that program, and this group asserts the refusal on both architectures as
#      well as the answers above.
def main(n):
    # -- the raw convention ------------------------------------------------
    # ANNOTATED, and that is the whole of what changed here on 2026-10-05.  The
    # spelling below was `var p = str_alloc(64)`, which says nothing about what
    # `p` holds, so the only evidence was `str_alloc`'s own `-> str` — and a
    # `str` whose subscript is a CHARACTER read is refused by name in an image
    # that holds a non-ASCII literal (`model.string_element_refusal`), which is
    # exactly right: this program asks for BYTES.  Declaring the buffer is what
    # says so, and it is the same declaration the `escape` arm below has carried
    # since it was written, for the same reason.  Measured on both
    # architectures, before and after: the unannotated spelling is refused with
    # that message and this one answers 65/66 exactly as before — the answers
    # did not move, the program stopped misdeclaring itself.
    var p: Pointer[UInt8] = str_alloc(64)
    p[0] = 65
    p[1] = 66
    p[2] = 0
    printf("b0=%d@@", p[0])
    printf("b1=%d@@", p[1])
    printf("reread=%d@@", p[1])
    printf("untouched=%d@@", p[40])
    # The module's own writer agrees with what the caller wrote by subscript,
    # which is what makes this one buffer and not two private ones.
    printf("put=%d@@", str_put(p, 0, "ZZ", 2))

    # -- the annotation the pointer convention needs -----------------------
    # `escape` is declared `-> Pointer[UInt8]`, so the local must say so, and the
    # unannotated spelling is a REFUSAL now rather than a silent 0/0 (see
    # BLOB_UNTYPED_PROGRAM, which is that program).
    var annotated: Pointer[UInt8] = escape("AB")
    printf("annotated=%d,%d@@", annotated[0], annotated[1])

    # -- the headered convention, read the way it is safe to read ----------
    var names = listdir({dirpath})
    var n_entries = listdir_len(names)
    printf("entries=%d@@", n_entries)
    printf("entry0=%s@@", listdir_get(names, 0))
    printf("entry1=%s@@", listdir_get(names, 1))
    # Out of range in both directions, because `listdir_get` defines both and a
    # blob has no bounds of its own for a caller to trip over.
    printf("oob=%s@@", listdir_get(names, n_entries))
    printf("neg=%s@@", listdir_get(names, -1))
    listdir_free(names)
    return 0
"""


BLOB_STORE_PROGRAM = """\
from os import listdir, listdir_len, listdir_free

# The defect `d9874a93` fixed: the build was silent on both architectures and the
# program died in the module's own `free` with SIGABRT, because word 1 of a
# `listdir` blob is entry 0's POINTER and `listdir_free` calls `free` on whatever
# word it finds there.
def main() -> Int:
    var names = listdir("{dirpath}")
    printf("before=%d", listdir_len(names))
    names[1] = 5
    printf("after=%d", listdir_len(names))
    listdir_free(names)
    printf("freed")
    return 0
"""


# The store inside a HELPER, which is the shape a `Counter`-shaped consumer is
# written as and the one that says the refusal is not a statement about the
# variable it names: `poke` never mentions `os`, and the evidence that its
# parameter is a module-owned blob is the CALL SITE in `main`.  Also the
# pass-through, for the same reason one hop further out: `grab` returns the blob
# and binds nothing else.
BLOB_STORE_HELPER_PROGRAM = """\
from os import listdir, listdir_free

def grab(path) -> Int:
    var names = listdir(path)
    return names

def poke(names) -> Int:
    names[0] = 1
    return 0

def main() -> Int:
    var names = grab("{dirpath}")
    poke(names)
    listdir_free(names)
    return 0
"""


# An UNTYPED binding of a cross-image POINTER, which used to be a silent wrong
# answer and is a refusal by name now.  Both halves of the pair, because they
# were different failures: the READ gave 0 where the buffer holds 65 while
# `printf("%s", r)` in the same program printed `AB`, and the STORE built, ran and
# exited 0 writing to a slot nothing reads.
BLOB_UNTYPED_PROGRAM = """\
from re import escape

def main() -> Int:
    var r = escape("AB")
    printf("%s", r)
    printf("%d,%d", r[0], r[1])
    r[1] = 90
    return 0
"""

# …and the SAME SPELLING through `os`, where the callee SAYS what it produces.
# This program used to sit in the REFUSAL table below, and it was asserting a
# refusal for a declaration `listdir` no longer has.  It was written when
# `listdir` was `-> int` — a declaration false about a value that is an address,
# and the reason an unannotated `names[0]` answered 704698368 (a heap address)
# where `listdir_len` says 2 — and then when it was `-> Pointer[Int64]`, where
# the manifest said `int64_t *` and this was refused "for the same reason and
# with the same repair".  It is `-> List[String]` now: one word pointing at
# `[count][element]…`, which is item 1 of
# `bugs/FORMAL_listdir_no_run_time_sequence.md`, so the word HAS a kind and the
# subscript lowers.  The refusal it asserted could not survive that, and it did
# not have to: it went red against `test_formal_os_backing.py`'s
# `listdir_is_a_python_level_list`, which is the row that pins the answer.
#
# What is left here is the CONTRAST, and it is the half worth asserting: the
# same three lines are REFUSED through `re.escape` above and ANSWERED through
# `os.listdir`, and the only difference is whether the callee's own declaration
# says something a manifest signature could not carry.
BLOB_UNTYPED_LISTDIR_PROGRAM = """\
from os import listdir, listdir_free

def main() -> Int:
    var names = listdir({dirpath})
    printf("%s", names[0])
    listdir_free(names)
    return 0
"""

# What each refusal has to NAME, and the facts a reader cannot get from the type:
# the subscript as the source spells it, and the module whose declaration says the
# value is a pointer.
BLOB_STORE_REFUSAL = "`names[1]` writes into a blob os OWNS"
BLOB_UNTYPED_REFUSAL = ("subscripts `r`, whose value came from `escape` in re "
                        "— and that export's own declaration is a POINTER")


def build_blob_program(tmpdir):
    """`BLOB_PROGRAM` with a fixture directory holding exactly two files.

    `listdir`'s answer is the real filesystem's, so the group asks the same
    question this file has asked everywhere else: build and RUN, and compare
    with what CPython says about the same directory.  A module that returned a
    plausible count rather than doing the listing could not pass.  Compared as
    a SET, because `listdir`'s own docstring says the order is the C library's
    and CPython's is not.
    """
    d = blob_fixture_dir(tmpdir)
    return BLOB_PROGRAM.replace("{dirpath}", mojo_string(d)), sorted(
        os.listdir(d))


def blob_fixture_dir(tmpdir):
    """The two-entry directory every blob program is pointed at.

    Split out of `build_blob_program` because the store programs are pointed at
    the same directory and must see the same two entries — `listdir_len`'s
    answer is the fixture's, and a store case that ran against a different
    directory would be measuring something else.
    """
    d = os.path.join(tmpdir, "blobdir")
    os.makedirs(d, exist_ok=True)
    for name in ("a.txt", "b.txt"):
        with open(os.path.join(d, name), "w") as f:
            f.write("x")
    return d


def group_blob(tmpdir, verbose):
    src = os.path.join(tmpdir, "os_blob.mojo")
    program, entries = build_blob_program(tmpdir)
    d = blob_fixture_dir(tmpdir)
    with open(src, "w") as f:
        f.write(program)
    out = os.path.join(tmpdir, "os_blob")
    rc, text = build(src, out)
    if rc != 0:
        return False, f"build failed: {text.strip()[-400:]}"
    rc, stdout, stderr = run(out)
    if rc != 0:
        return False, f"exit {rc}, stderr {stderr.strip()[:200]!r}"
    got = parse_kv(stdout)
    bad = []
    for k, v in {"b0": "65", "b1": "66", "reread": "66", "untouched": "0",
                 "put": "2", "entries": str(len(entries)),
                 "oob": "", "neg": "",
                 # `re.escape("AB")` is `AB`, so 65/66 -- through the
                 # ANNOTATED local, which is the spelling that works.
                 "annotated": "65,66"}.items():
        if got.get(k) != v:
            bad.append(f"{k}: module says {got.get(k)!r}, the case says {v!r}")
    for k, i in (("entry0", 0), ("entry1", 1)):
        if got.get(k) not in entries:
            bad.append(f"{k}: module says {got.get(k)!r}, which is not one of "
                       f"the directory's entries {entries}")
    if bad:
        return False, ("%d disagreements:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    # The store, which must be REFUSED rather than run: a build that accepts it
    # produces an image that aborts inside the module's own `free`, and the
    # assertion is the refusal's WORDS as well as its existence, because a
    # refusal that named the variable but not the owner would leave the reader
    # with `names` to stare at rather than with the convention.
    for label, program, needle in (
            ("os_blob_store", BLOB_STORE_PROGRAM, BLOB_STORE_REFUSAL),
            ("os_blob_store_helper", BLOB_STORE_HELPER_PROGRAM,
             "`names[0]` writes into a blob os OWNS"),
            ("os_blob_untyped", BLOB_UNTYPED_PROGRAM, BLOB_UNTYPED_REFUSAL),
    ):
        store_src = os.path.join(tmpdir, label + ".mojo")
        with open(store_src, "w") as f:
            f.write(program.replace("{dirpath}", mojo_string(d)))
        for backend in ("arm64", "x86_64"):
            rc, text = build(store_src, os.path.join(tmpdir, label), None,
                             backend)
            if rc == 0:
                return False, (f"{label} [{backend}]: built a store into a blob "
                               f"`os` owns; the image aborts in listdir_free "
                               f"with SIGABRT, so a build here is the wrong "
                               f"answer, not a passing one")
            if needle not in text:
                return False, (f"{label} [{backend}]: refused, but not naming "
                               f"the store and its owner ({needle!r}): "
                               f"{text.strip()[-300:]}")
    # …and the ANSWERED half of the contrast: the same unannotated subscript
    # through a callee whose declaration says `-> List[String]`. Checked against
    # the fixture's own entries rather than a recorded name, because `listdir`'s
    # order is the C library's and this process's `os.listdir` is not obliged to
    # match it — the membership is the claim, and it is the same claim the
    # `entry0`/`entry1` rows above make through the accessors.
    ld_src = os.path.join(tmpdir, "os_blob_untyped_listdir.mojo")
    with open(ld_src, "w") as f:
        f.write(BLOB_UNTYPED_LISTDIR_PROGRAM.replace("{dirpath}",
                                                     mojo_string(d)))
    for backend in ("arm64", "x86_64"):
        ld_out = os.path.join(tmpdir, "os_blob_untyped_listdir." + backend)
        rc, text = build(ld_src, ld_out, None, backend)
        if rc != 0:
            return False, (f"os_blob_untyped_listdir [{backend}]: refused, and "
                           f"the callee is declared `-> List[String]`, so the "
                           f"word has a kind and `names[0]` lowers "
                           f"(`bugs/FORMAL_listdir_no_run_time_sequence.md`'s "
                           f"item 1): {text.strip()[-300:]}")
        # Run through the SAME wrapper `run_case` uses for the other
        # architecture, because this file's `run` executes an image directly
        # and an x86-64 one needs Rosetta to start at all — and a row that
        # claims both machines and ran only one of them is the failure mode
        # every both-architecture row in this tree is written against.
        argv = (["arch", "-x86_64", ld_out] if backend == "x86_64"
                else [ld_out])
        proc = run_captured(argv)
        if proc.returncode != 0:
            return False, (f"os_blob_untyped_listdir [{backend}]: exit "
                           f"{proc.returncode}, stderr "
                           f"{proc.stderr.strip()[:200]!r}")
        printed = proc.stdout.strip()
        if printed not in entries:
            return False, (f"os_blob_untyped_listdir [{backend}]: printed "
                           f"{printed!r}, which is not one of the fixture's "
                           f"entries {entries} — `names[0]` read something "
                           f"that is not an entry of the directory `listdir` "
                           f"was asked about")
    if verbose:
        print(f"      9 blob facts; {len(entries)} directory entries, compared "
              f"as a set because listdir's order is the C library's; 2 stores "
              f"and 1 untyped subscript refused by name on both architectures, "
              f"and the same subscript ANSWERED through a callee that declares "
              f"a list")
    return True, ""


def group_inplace(tmpdir, verbose):
    """The only UNBOUNDED write in `formal/hostmods/` has no caller.

    Static, and it is static because nothing else can be: `os.path`'s `join`
    used to hand `str_append` a `str_dup(a)` — a block of `strlen(a) + 1`, room
    for `a` and its terminator and nothing else — and append `b` to it, so
    every byte of `b` and its own terminator landed past the end of the
    allocation. **`join`'s ANSWER stayed correct and every differential test of
    it passed**; the 84-case `strings` corpus below is the proof of that, and it
    has 14 cases through the trailing-separator branch. What showed it was a
    CALLER that overran on every entry of a walk:
    `formal/hostmods/glob.mojo`'s `**` under `recursive=True`, which aborted
    10 runs in 10 with `malloc: Heap corruption detected`, and
    `test_formal_glob.py`'s `listing` and `hidden` groups are its regression
    test.

    **A longer corpus cannot catch this class**, which is why this group exists
    instead of more cases: a wrong answer is what a differential test can see,
    and the defect had none. Nor can an allocation watcher —
    `formal/model.py` has no `malloc_size` and a probe for one is refused as a
    call to a name no module declares. What is left is the property itself, read
    off the source: `strcat` is the one write in `formal/hostmods/` that does
    not size what it writes, so it has to have no caller, and the
    `str_append(str_dup(…))` shape that was the bug must not be able to come
    back. (`bugs/FORMAL_os_path_join_overran_its_buffer_on_the_trailing_
    separator_branch.md` carried the measurement and is deleted with this.)
    """
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "formal", "hostmods")
    sources = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            if name.endswith(".mojo"):
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8", errors="replace") as f:
                    sources[os.path.relpath(path, root)] = f.read()
    if not sources:
        return False, (f"no `.mojo` under {root}, so this group measured "
                       f"nothing")

    def call_sites(needle):
        """The (file, line) of every line mentioning `needle`, minus a definition
        and minus a docstring line — the two places the name is not a CALL."""
        out = []
        for rel, text in sources.items():
            for i, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if needle not in line:
                    continue
                if stripped.startswith("def ") or stripped.startswith("#"):
                    continue
                out.append(f"{rel}:{i}: {stripped[:90]}")
        return out

    strcats = []
    for rel, text in sources.items():
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(r"\bstrcat\s*\(", line) and not line.strip().startswith("#"):
                strcats.append(f"{rel}:{i}: {line.strip()[:90]}")
    if len(strcats) != 1 or not strcats[0].startswith("os/_syscalls.mojo:"):
        return False, (f"`strcat(` appears at {strcats}, and the property this "
                       f"group checks is that it appears ONCE — in "
                       f"`_syscalls.mojo::str_append`, the one write in "
                       f"`formal/hostmods/` that does not size what it writes. "
                       f"A second one is a second unbounded write with no "
                       f"caller-shaped reason to exist")
    callers = call_sites("str_append")
    if callers:
        return False, (f"`str_append` is called at {callers}. It appends IN "
                       f"PLACE and nothing checks that the room is there, so "
                       f"every caller has to be a buffer with the append's room "
                       f"already reserved; `str_build(a, b)` is the spelling "
                       f"that sizes the allocation, and it is what almost every "
                       f"caller wants")
    shape = []
    for rel, text in sources.items():
        for i, line in enumerate(text.splitlines(), 1):
            # The COMMENT above `join`'s branch spells the forbidden shape out
            # in full, because that is where the reason it is forbidden lives —
            # so a scan that counted prose would fail on the fix.
            if line.strip().startswith("#"):
                continue
            if re.search(r"str_append\s*\(\s*str_dup\s*\(", line):
                shape.append(f"{rel}:{i}")
    if shape:
        return False, (f"{shape} calls `str_append(str_dup(…), …)`, which is "
                       f"the overrun exactly: `str_dup(a)` is `strlen(a) + 1` "
                       f"bytes, so every byte of the appended string and its "
                       f"terminator are written past the end of the allocation")
    if verbose:
        print(f"      1 unbounded write (`strcat`), 0 callers, 0 "
              f"`str_append(str_dup(…))` shapes, over {len(sources)} hostmod "
              f"sources")
    return True, ""


PROC_PROGRAM = """\
import os

def main():
    printf("pid=%d@@", os.getpid())
    printf("ppid=%d@@", os.getppid())
    printf("uid=%d@@", os.getuid())
    printf("pgid0=%d@@", os.getpgid(0))
    printf("pgidpid=%d@@", os.getpgid(os.getpid()))
    printf("cpus=%d@@", os.cpu_count())
    return 0
"""


def group_proc(tmpdir, verbose):
    """`getpid`/`getppid`/`getuid`/`getpgid`/`cpu_count`, against the OS.

    The test cannot compare a pid with its own, so it RUNS the image as a child
    and asks CPython about that child: the image's `getpid()` must equal the
    spawned child's pid, its `getppid()` must be THIS process, its `getpgid(0)`
    must equal this process's own group (inherited — which is why the run keeps
    the child in this process's session rather than its own), and `getuid`/
    `cpu_count` are the same numbers CPython reports. Both backends: the
    x86-64 image runs under Rosetta, which is the same kernel answering the
    same calls.
    """
    src = os.path.join(tmpdir, "os_proc.mojo")
    with open(src, "w") as f:
        f.write(PROC_PROGRAM)
    bad = []
    for backend, prefix in (("arm64", []), ("x86_64", ["arch", "-x86_64"])):
        out = os.path.join(tmpdir, f"os_proc_{backend}")
        rc, text = build(src, out, backend=backend)
        if rc != 0:
            return False, f"[{backend}] build failed: {text.strip()[-400:]}"
        # `new_session=False`: the group `getpgid` is asked about is the one the
        # child INHERITS. A child in a session of its own reports its own pid,
        # which is the leader row and the weaker one — an image that answered
        # `getpgid(0)` with `getpid()` would satisfy it.
        spawned = []
        try:
            child = run_captured(prefix + [out], cwd=tmpdir, new_session=False,
                                 on_start=spawned.append)
        except BudgetExceeded as e:
            return False, f"[{backend}] {e}"
        if child.returncode != 0:
            return False, f"[{backend}] exit {child.returncode}"
        got = parse_kv(child.stdout)
        ref = {
            # CPython's view of the CHILD: it was spawned directly, so for the
            # x86-64 case `arch` has exec'd into the image and kept the pid.
            "pid": str(spawned[0]),
            "ppid": str(os.getpid()),
            "uid": str(os.getuid()),
            # A child inherits its parent's process group, and it has exited by
            # the time it can be asked, so the reference is this process's own.
            "pgid0": str(os.getpgid(0)),
            "pgidpid": str(os.getpgid(0)),
            "cpus": str(os.cpu_count() or 1),
        }
        for k, v in ref.items():
            if got.get(k) != v:
                bad.append(f"[{backend}] {k}: image says {got.get(k)!r}, "
                           f"CPython says {v!r}")
    if bad:
        return False, ("%d disagreements:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print("      pid/ppid/uid/pgid/cpu_count agree with CPython on both "
              "backends")
    return True, ""


FSMETA_PROGRAM = """\
import os

def main():
    printf("acc_r=%d@@", os.access("{d}/f", os.R_OK()))
    printf("acc_w=%d@@", os.access("{d}/f", os.W_OK()))
    printf("acc_x=%d@@", os.access("{d}/f", os.X_OK()))
    printf("acc_none=%d@@", os.access("{d}/none", os.F_OK()))
    printf("sym=%d@@", os.symlink("{d}/f", "{d}/s"))
    printf("sym_again=%d@@", os.symlink("{d}/f", "{d}/s"))
    printf("lnk=%d@@", os.link("{d}/f", "{d}/h"))
    printf("lnk_none=%d@@", os.link("{d}/none", "{d}/h2"))
    printf("fifo=%d@@", os.mkfifo("{d}/q", 420))
    printf("ut=%d@@", os.utime("{d}/f", 1000000, 2000000))
    printf("ut_none=%d@@", os.utime("{d}/none", 1, 2))
    printf("um=%d@@", os.umask(18))
    printf("um2=%d@@", os.umask(18))
    return 0
"""


def group_fsmeta(tmpdir, verbose):
    """`access`/`symlink`/`link`/`mkfifo`/`utime`/`umask` and the `*_OK` values.

    The program performs each operation in a scratch directory and prints its
    status; the TEST then checks the EFFECT with CPython (`islink`/`readlink`,
    `st_nlink`, `S_ISFIFO`, `st_atime`/`st_mtime`), so a status that says 0 for
    an operation that did nothing is caught. Both backends, each in its own
    directory.
    """
    src_t = FSMETA_PROGRAM
    bad = []
    if (os.F_OK, os.R_OK, os.W_OK, os.X_OK) != (0, 4, 2, 1):
        return False, "the *_OK constants this module hard-codes differ from CPython's"
    for backend, prefix in (("arm64", []), ("x86_64", ["arch", "-x86_64"])):
        d = os.path.join(tmpdir, f"fsmeta_{backend}")
        os.makedirs(d)
        with open(os.path.join(d, "f"), "w") as fh:
            fh.write("x")
        os.chmod(os.path.join(d, "f"), 0o644)
        src = os.path.join(tmpdir, f"os_fsmeta_{backend}.mojo")
        with open(src, "w") as fh:
            fh.write(src_t.replace("{d}", d))
        out = os.path.join(tmpdir, f"os_fsmeta_{backend}")
        rc, text = build(src, out, backend=backend)
        if rc != 0:
            return False, f"[{backend}] build failed: {text.strip()[-400:]}"
        p = run_captured(prefix + [out], cwd=tmpdir)
        if p.returncode != 0:
            return False, f"[{backend}] exit {p.returncode}"
        got = parse_kv(p.stdout)
        f = os.path.join(d, "f")
        # the statuses, as CPython's own calls would have left the world
        want = {
            "acc_r": "1", "acc_w": "1", "acc_x": "0", "acc_none": "0",
            "sym": "0", "sym_again": "-1", "lnk": "0", "lnk_none": "-1",
            "fifo": "0", "ut": "0", "ut_none": "-1",
            # the process umask at the time: the module returns the PREVIOUS
            # mask, and the second call returns the one the first installed.
            "um2": "18",
        }
        for k, v in want.items():
            if got.get(k) != v:
                bad.append(f"[{backend}] {k}: image says {got.get(k)!r}, expected {v!r}")
        # the effects, read back with CPython
        s = os.path.join(d, "s")
        if not (os.path.islink(s) and os.readlink(s) == f):
            bad.append(f"[{backend}] symlink did not leave a link to {f}")
        if os.stat(f).st_nlink != 2 or not os.path.samefile(f, os.path.join(d, "h")):
            bad.append(f"[{backend}] link did not make a second name for the file")
        if not stat.S_ISFIFO(os.stat(os.path.join(d, "q")).st_mode):
            bad.append(f"[{backend}] mkfifo did not leave a FIFO")
        st = os.stat(f)
        if (int(st.st_atime), int(st.st_mtime)) != (1000000, 2000000):
            bad.append(f"[{backend}] utime left atime/mtime "
                       f"{int(st.st_atime)}/{int(st.st_mtime)}, wanted 1000000/2000000")
    if bad:
        return False, ("%d disagreements:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print("      access/symlink/link/mkfifo/utime/umask effects agree with "
              "CPython on both backends")
    return True, ""


STATTIMES_PROGRAM = """\
import os

def main():
    printf("at=%d@@", os.path.stat_atime("{f}", 1))
    printf("mt=%d@@", os.path.stat_mtime("{f}", 1))
    printf("ct=%d@@", os.path.stat_ctime("{f}", 1))
    printf("atns=%d@@", os.path.stat_atime_ns("{f}", 1))
    printf("mtns=%d@@", os.path.stat_mtime_ns("{f}", 1))
    printf("ctns=%d@@", os.path.stat_ctime_ns("{f}", 1))
    printf("gm=%d@@", os.path.getmtime_ns("{f}"))
    printf("lmt=%d@@", os.path.stat_mtime_ns("{l}", 0))
    printf("none=%d@@", os.path.stat_mtime_ns("{f}.none", 1))
    printf("sep=%s@@", os.path.sep())
    return 0
"""


def group_stattimes(tmpdir, verbose):
    """The `stat_*time` accessors, against `os.stat` at NANOSECOND precision.

    The times are set by the TEST (`os.utime(ns=...)`) to values with all nine
    digits significant, so a reader that dropped the nanoseconds, swapped the
    access and modification fields, or added the halves in the wrong order is
    caught. `st_ctime` cannot be set, so it is compared with what `os.stat`
    says right after. `lstat` of a symlink is the link's own time.
    """
    bad = []
    for backend, prefix in (("arm64", []), ("x86_64", ["arch", "-x86_64"])):
        d = os.path.join(tmpdir, f"stattimes_{backend}")
        os.makedirs(d)
        f = os.path.join(d, "f")
        link = os.path.join(d, "l")
        with open(f, "w") as fh:
            fh.write("x")
        os.utime(f, ns=(1500000000123456789, 1600000000987654321))
        os.symlink(f, link)
        src = os.path.join(tmpdir, f"os_stattimes_{backend}.mojo")
        with open(src, "w") as fh:
            fh.write(STATTIMES_PROGRAM.replace("{f}", f).replace("{l}", link))
        out = os.path.join(tmpdir, f"os_stattimes_{backend}")
        rc, text = build(src, out, backend=backend)
        if rc != 0:
            return False, f"[{backend}] build failed: {text.strip()[-400:]}"
        p = run_captured(prefix + [out], cwd=tmpdir)
        if p.returncode != 0:
            return False, f"[{backend}] exit {p.returncode}"
        got = parse_kv(p.stdout)
        st = os.stat(f)
        lst = os.lstat(link)
        want = {
            "at": str(int(st.st_atime_ns // 10**9)),
            "mt": str(int(st.st_mtime_ns // 10**9)),
            "ct": str(int(st.st_ctime_ns // 10**9)),
            "atns": str(st.st_atime_ns),
            "mtns": str(st.st_mtime_ns),
            "ctns": str(st.st_ctime_ns),
            "gm": str(st.st_mtime_ns),
            "lmt": str(lst.st_mtime_ns),
            "none": "-1",
            "sep": os.path.sep,
        }
        for k, v in want.items():
            if got.get(k) != v:
                bad.append(f"[{backend}] {k}: image says {got.get(k)!r}, CPython {v!r}")
        if want["atns"] != "1500000000123456789" or want["mtns"] != "1600000000987654321":
            bad.append(f"[{backend}] the fixture's own times were not set exactly")
    if bad:
        return False, ("%d disagreements:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print("      atime/mtime/ctime in seconds and nanoseconds, getmtime_ns, "
              "lstat of a link and sep agree with os.stat on both backends")
    return True, ""


PROC2_STATUS = """\
import os

def main():
    printf("self0=%d@@", os.kill(os.getpid(), 0))
    printf("dead=%d@@", os.kill({dead}, 0))
    printf("pg_none=%d@@", os.killpg({dead}, 0))
    printf("sid=%d@@", os.setsid())
    printf("pid=%d@@", os.getpid())
    printf("defpath=%s@@", os.defpath())
    return 0
"""
PROC2_KILL = """\
import os

def main():
    os.kill(os.getpid(), 15)
    printf("survived")
    return 0
"""
PROC2_KILLPG = """\
import os

def main():
    os.killpg(os.getpgid(0), 15)
    printf("survived")
    return 0
"""
PROC2_SETSID_LEADER = """\
import os

def main():
    printf("sid=%d@@", os.setsid())
    return 0
"""


def group_proc2(tmpdir, verbose):
    """`kill`/`killpg`/`setsid`/`defpath`, by what the OPERATING SYSTEM then does.

    Only processes this test spawned are ever signalled, and only by themselves:
    one image kills itself (`kill(getpid(), SIGTERM)`) and the test requires the
    wait status to be `-SIGTERM`; another is started as its own process-group
    leader and kills its group; `setsid` succeeds for an ordinary child (the
    new session id is its own pid) and fails for a group leader. A pid that
    has been reaped is the "no such process" case.
    """
    import signal
    bad = []
    dead = subprocess.Popen(["true"])
    dead.wait()
    for backend, prefix in (("arm64", []), ("x86_64", ["arch", "-x86_64"])):
        def run(name, text, new_session=False, **kw):
            src = os.path.join(tmpdir, f"{name}_{backend}.mojo")
            with open(src, "w") as fh:
                fh.write(text)
            out = os.path.join(tmpdir, f"{name}_{backend}")
            rc, msg = build(src, out, backend=backend)
            if rc != 0:
                raise RuntimeError(f"[{backend}] {name} build failed: {msg.strip()[-300:]}")
            # `new_session` defaults to FALSE here, unlike `run_captured`'s:
            # `p2_status` is the row that asks whether `setsid` succeeds for an
            # ordinary child, and it can only answer that when the child is not
            # already a session leader. The two rows that WANT a leader ask for
            # it by name.
            return run_captured(prefix + [out], cwd=tmpdir,
                                new_session=new_session, **kw)
        try:
            st = run("p2_status", PROC2_STATUS.replace("{dead}", str(dead.pid)))
            got = parse_kv(st.stdout)
            if st.returncode != 0:
                bad.append(f"[{backend}] status program exit {st.returncode}")
            if got.get("self0") != "0":
                bad.append(f"[{backend}] kill(self, 0) = {got.get('self0')!r}, wanted 0")
            if got.get("dead") != "-1" or got.get("pg_none") != "-1":
                bad.append(f"[{backend}] kill/killpg of a reaped pid = "
                           f"{got.get('dead')!r}/{got.get('pg_none')!r}, wanted -1/-1")
            if got.get("sid") != got.get("pid") or not got.get("pid"):
                bad.append(f"[{backend}] setsid() = {got.get('sid')!r} for pid "
                           f"{got.get('pid')!r}; a non-leader child gets its own pid")
            if got.get("defpath") != os.defpath:
                bad.append(f"[{backend}] defpath {got.get('defpath')!r} != {os.defpath!r}")
            k = run("p2_kill", PROC2_KILL)
            if k.returncode != -signal.SIGTERM:
                bad.append(f"[{backend}] kill(getpid(), SIGTERM) left exit status "
                           f"{k.returncode}, wanted {-signal.SIGTERM}")
            g = run("p2_killpg", PROC2_KILLPG, new_session=True)
            if g.returncode != -signal.SIGTERM:
                bad.append(f"[{backend}] killpg(own group, SIGTERM) left exit status "
                           f"{g.returncode}, wanted {-signal.SIGTERM}")
            s = run("p2_leader", PROC2_SETSID_LEADER, new_session=True)
            if parse_kv(s.stdout).get("sid") != "-1":
                bad.append(f"[{backend}] setsid() as a group leader = "
                           f"{parse_kv(s.stdout).get('sid')!r}, wanted -1")
        except RuntimeError as e:
            return False, str(e)
    if bad:
        return False, ("%d disagreements:\n      %s"
                       % (len(bad), "\n      ".join(bad)))
    if verbose:
        print("      kill/killpg/setsid/defpath behave as the OS reports on both backends")
    return True, ""


NOT_PROVIDED = [
    ("fork", "os.fork()"), ("waitpid", "os.waitpid(1, 0)"),
    ("system", "os.system(\"true\")"), ("urandom", "os.urandom(4)"),
    ("uname", "os.uname()"), ("fdopen", "os.fdopen(1)"),
    # file descriptors: no producer of a writable one exists (see the table)
    ("open", "os.open(\"x\", 0)"), ("close", "os.close(3)"),
    ("write", "os.write(1, \"x\")"), ("fsync", "os.fsync(3)"),
    ("ftruncate", "os.ftruncate(3, 0)"), ("dup2", "os.dup2(1, 2)"),
    ("pipe", "os.pipe()"),
]


def group_notprovided(tmpdir, verbose):
    """Every name `os/__init__.mojo` documents as NOT PROVIDED is refused by NAME.

    The failure this pins is the quiet one: a name that BUILDS (a stub, or
    another module's same-named function) and answers something. Measured
    2026-11-05 the refusal is `os.<name>(): \`os\` is a linked module but it
    exports no \`<name>\``, shared by every backend because it is raised before
    code generation; asserted on both architectures anyway.
    """
    bad = []
    for name, call in NOT_PROVIDED:
        src = os.path.join(tmpdir, f"np_{name}.mojo")
        with open(src, "w") as fh:
            fh.write(f"import os\n\ndef main():\n    var x = {call}\n    return 0\n")
        for backend in ("arm64", "x86_64"):
            rc, text = build(src, os.path.join(tmpdir, f"np_{name}_{backend}"),
                             backend=backend)
            needle = f"exports no `{name}`"
            if rc == 0:
                bad.append(f"[{backend}] os.{name} BUILT; it is documented as not provided")
            elif needle not in text:
                bad.append(f"[{backend}] os.{name} was refused, but not by name "
                           f"({needle!r} missing): {text.strip()[-200:]}")
    if bad:
        return False, ("%d problems:\n      %s" % (len(bad), "\n      ".join(bad)))
    if verbose:
        print(f"      {len(NOT_PROVIDED)} not-provided names refused by name on both backends")
    return True, ""


GROUPS = {
    "inplace": group_inplace,
    "strings": group_strings,
    "posixpath": group_posixpath,
    "fs": group_fs,
    "env": group_env,
    "proc": group_proc,
    "fsmeta": group_fsmeta,
    "stattimes": group_stattimes,
    "proc2": group_proc2,
    "notprovided": group_notprovided,
    "dirs": group_dirs,
    "blob": group_blob,
}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("groups", nargs="*", help="subset: " + ", ".join(GROUPS))
    args = ap.parse_args()
    if platform.machine() not in ("arm64", "aarch64"):
        print(f"SKIP: formal output is arm64-only, host is "
              f"{platform.machine()}")
        return 0
    names = args.groups or list(GROUPS)
    for n in names:
        if n not in GROUPS:
            print(f"ERROR: unknown group {n!r}; known: {sorted(GROUPS)}",
                  file=sys.stderr)
            return 2
    failed = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for name in names:
            try:
                ok, detail = GROUPS[name](tmpdir, args.verbose)
            except Exception as e:  # report, do not mask
                import traceback
                if args.verbose:
                    traceback.print_exc()
                ok, detail = False, f"{type(e).__name__}: {e}"
            print(("PASS " if ok else "FAIL ") + name + (
                ("  " + detail) if detail else ""))
            if not ok:
                failed.append(name)
    print(f"\n{len(names) - len(failed)}/{len(names)} groups passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
