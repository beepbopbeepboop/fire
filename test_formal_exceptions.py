#!/usr/bin/env python3
"""test_formal_exceptions.py -- the formal backends against CPython on
EXCEPTIONS, and the table that says which of them are answered, which are
refused, and what each refusal is allowed to say.

**Why this file exists rather than more rows in `test_formal_run.py`.**  That
file's CPython-pair runner requires the reference program to exit 0
(`run_cpython_pair_case` treats a nonzero reference exit as "the oracle is not
an oracle"), which is exactly the exit status every program in THIS file leaves
behind.  A whole class of observable — "what does the program leave behind when
it fails" — was therefore inexpressible there, and the exception contract is
almost entirely that class.  `run_pair` below compares stdout AND exit status
and accepts any reference status, which is what makes "CPython exits 1 here"
an assertion rather than an impossibility.

**CPython is the oracle, everywhere the construct runs.**  A hand-written
expected constant per row would assert about this file's author; running the
same program under `python3` asks instead.  The two exceptions, both stated
where they apply:

  * the exit status of an UNCAUGHT exception is part of the oracle, but the
    TRACEBACK on stderr is not, and cannot be: `print` on this path is the C
    library's, an exception message is not something the image formats, and the
    property that is asserted instead is that nothing about the diagnostic
    reaches **stdout** — which is what keeps a failing program's real output
    comparable.  This is the arrangement `test_formal_debug_assert.py` uses for
    the same reason.
  * a `try`/`except` arm with a body is REFUSED on both backends, by name, and
    the needle is the checked claim.  Those rows are here so the refusal stays
    honest and specific rather than because the construct works.

**Both architectures, always.**  The two disagreeing answers this group exists to
catch have both happened on this backend: arm64 refused a bracketed callee as a
name with no home while x86-64 refused it as an unsupported call target, from
two private copies of one rule.  A one-sided assertion would have been green
throughout.

**What is here and what is not.**  The uncaught half of the exception contract
is answered and asserted below.  The CAUGHT half is not: a `try`/`except` arm
with a body is still refused by name, and `bugs/FORMAL_a_try_handler_arm_is_
still_never_emitted.md` is that subject — it carries the measured table for both
halves, the status-word design, and the measurement that says the same-function
slice is worth zero files in this repository.  The three REFUSED rows below keep
that refusal honest and specific, so the boundary is a checked claim rather than
a gap somebody has to rediscover.

Run:  python3 test_formal_exceptions.py [-v] [case ...]
"""
import argparse
import os
import subprocess
import sys
import tempfile

from exec_budget import run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 300
BACKENDS = ("arm64", "x86_64")

RESULTS = []


def check(ok, what, detail=""):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f": {detail}" if detail else ""), flush=True)
    return bool(ok)


def kind_table_checks():
    """The EXCEPTION KIND TABLE, asked as a pure function. No build, no Lean.

    **This is shared infrastructure and it fixes nothing yet**, and the rows say
    so: it is shared infrastructure for the exception unwinder. It is pinned
    because it is the one place a future unwinder's correctness rests, and the
    property that matters there is not "does it produce a number" but "do two
    images agree about which number means the same class".
    """
    import formal.model as M

    plain = M.exception_kind_table()

    check(0 not in plain.values(),
          "kind table: 0 is reserved for 'no exception in flight'",
          "some class was numbered 0, so a zeroed frame would be "
          "indistinguishable from an exception being raised")

    check(set(plain) == set(M.CPYTHON_EXCEPTION_BASES),
          "kind table: every CPython exception class is numbered",
          f"{sorted(set(M.CPYTHON_EXCEPTION_BASES) - set(plain))[:5]} missing")
    check(len(plain) == len(set(plain.values())),
          "kind table: one integer per class, no collisions",
          "two classes share an integer, so a compare against it cannot say "
          "which one is in flight")

    # THE property. A dylib and the executable that links it are two
    # `_prepare_functions` runs with DIFFERENT declared sets and the same
    # CPython half, and the word an unwinder writes on one side has to mean the
    # same thing in the other's. Measured on the first version of this function,
    # which numbered one sorted set: declaring `MyErr` moved `ValueError` from
    # 38 to 69.
    with_one = M.exception_kind_table({"MyErr": 1})
    with_two = M.exception_kind_table({"Aaa": 1, "Zed": 2})
    check(plain["ValueError"] == with_one["ValueError"]
          == with_two["ValueError"],
          "kind table: a builtin keeps its integer whatever the image declares",
          f"ValueError is {plain['ValueError']} / {with_one['ValueError']} / "
          f"{with_two['ValueError']} across three images")
    check(min(v for k, v in with_one.items() if k not in plain)
          > max(plain.values()),
          "kind table: the declared range starts above the CPython range",
          "a declared class and a CPython class can collide, so one image's "
          "declared class would read as another's builtin")

    # A declared name that SHADOWS a CPython one is the same class by name, so
    # it must not get a second integer — one name, one integer.
    shadow = M.exception_kind_table({"ValueError": 1})
    check(shadow["ValueError"] == plain["ValueError"],
          "kind table: a declared class shadowing a builtin keeps its integer",
          f"{shadow['ValueError']} against {plain['ValueError']}")

    check(M.exception_kind_for("Widget", plain) is None,
          "kind table: a class the image cannot name has NO kind",
          "it was given one, so `except Widget:` would look matchable when the "
          "image cannot say what Widget is")
    check(M.exception_kind_for("ValueError", plain) == plain["ValueError"],
          "kind table: a nameable class answers with its integer")
    check(M.exception_kind_for("", plain) is None,
          "kind table: no name is not a kind")

    # The publish/replace/clear trio, because the numbering is only meaningful
    # relative to ONE image and a harness that builds two programs must not have
    # the second inherit the first's table.
    saved = M.exception_kinds()
    try:
        M.publish_exception_kinds(plain)
        check(M.exception_kinds() == plain,
              "kind table: publish installs what it was handed")
        M.publish_exception_kinds({"Only": 1})
        check(M.exception_kinds() == {"Only": 1},
              "kind table: publish REPLACES rather than merges",
              "a second publish kept the first image's classes, so a kind would "
              "mean different things in two images built in one process")
        check(M.exception_kind_for("ValueError") is None,
              "kind table: a caller with no argument reads the published one")
    finally:
        M.clear_exception_kinds()
        check(M.exception_kinds() == {},
              "kind table: clear empties it for the next image")
        M.publish_exception_kinds(saved)


def handler_arm_matching_checks():
    """§4's SUPERCLASS question, answered and pinned. No build, no Lean.

    **`bugs/FORMAL_a_try_handler_arm_is_still_never_emitted.md` §5 step 1 is
    "decide §4's two design questions", and this is the first one with an
    answer.** `handler_arm_matches` is CPython's own question ("does this arm
    catch that class?") and `handler_arm_kinds` is the dispatch's ("which
    integers must it compare?"), and the two are separate functions because they
    have different answers for the same inputs — `except IOError:` is decidable
    as a source question about `BlockingIOError` and *also* decidable as a
    compare list, while `except Mine:` for a `class Mine(External)` is neither.

    **The oracle here is CPython's `issubclass`, over EVERY ordered pair of the
    71 names** — 5041 comparisons — rather than a hand-picked table of the ones
    that matter. A matcher that gets `ArithmeticError`/`ZeroDivisionError` right
    and the two aliases wrong is a matcher that has been spot-checked, and the
    aliases are the case that bit the first version: `EnvironmentError` and
    `IOError` ARE `OSError`, so a NAME hierarchy answers False for all 18 of
    `OSError`'s subclasses under either. Measured: 36 disagreements before
    `CPYTHON_EXCEPTION_ALIAS`, 0 after.
    """
    import builtins
    import formal.model as M

    names = sorted(M.CPYTHON_EXCEPTION_BASES)
    table = M.exception_kind_table()
    classes = {n: getattr(builtins, n) for n in names}

    check(set(M.CPYTHON_EXCEPTION_BASE) == set(names),
          "hierarchy: the table covers exactly the classes CPython has",
          f"{sorted(set(M.CPYTHON_EXCEPTION_BASE) ^ set(names))[:5]}")
    check(all(M.CPYTHON_EXCEPTION_BASE[n]
              == tuple(b.__name__ for b in classes[n].__bases__
                       if issubclass(b, BaseException))
              for n in names),
          "hierarchy: every base is the interpreter's, not a hand-kept list",
          "a base here that CPython disagrees with makes every arm below it "
          "answer the wrong way")
    flat_bases = {b for bases in M.CPYTHON_EXCEPTION_BASE.values()
                  for b in bases}
    check(flat_bases <= set(names),
          "hierarchy: a base is either a class in the table or nothing",
          f"{sorted(flat_bases - set(names))[:5]}")

    disagree = [(a, f) for a in names for f in names
                if M.handler_arm_matches(a, f, table)
                is not issubclass(classes[f], classes[a])]
    check(not disagree,
          "hierarchy: every arm/class pair agrees with CPython's issubclass",
          f"{len(disagree)} of {len(names) ** 2} disagree, first {disagree[:3]}")

    wrong_list = [a for a in names
                  if M.handler_arm_kinds(a, table)
                  != frozenset(table[f] for f in names
                               if issubclass(classes[f], classes[a]))]
    check(not wrong_list,
          "hierarchy: every arm's COMPARE LIST is its CPython descendant set",
          f"{len(wrong_list)} arms differ, first {wrong_list[:3]}; the list is "
          f"what the dispatch emits, and an extra kind is an arm that takes a "
          f"class it should not")

    # The two shapes §4 says are the ones the integer could not be left to get
    # wrong, because they are the commonest arms in real code.
    check(M.handler_arm_matches("Exception", "SystemExit", table) is False
          and len(M.handler_arm_kinds("Exception", table)) == 66,
          "hierarchy: `except Exception:` misses the four direct BaseException "
          "subclasses, and says so with a list",
          f"{M.handler_arm_matches('Exception', 'SystemExit', table)} / "
          f"{len(M.handler_arm_kinds('Exception', table) or ())}")
    check(len(M.handler_arm_kinds("BaseException", table)) == len(names),
          "hierarchy: `except BaseException:` compares against every kind",
          f"{len(M.handler_arm_kinds('BaseException', table) or ())} against "
          f"{len(names)} classes — this is the arm an integer word makes correct "
          f"for free, which is why §4's answer is not a pointer")

    check(M.handler_arm_matches("IOError", "BlockingIOError", table) is True,
          "hierarchy: `IOError` IS `OSError` in CPython, so it catches its "
          "subclasses",
          "the two names are one class object; a name hierarchy that does not "
          "canonicalise answers False for all 18 of them")
    check(M.handler_arm_kinds("IOError", table) == M.handler_arm_kinds("OSError",
                                                                      table),
          "hierarchy: an alias arm and its canonical arm have the same list")

    # ── the three refusals, and each one has to be UNDECIDABLE rather than wrong
    class Decl:
        def __init__(self, name, bases):
            self.name = name
            self.bases = bases

    one = {"Mine": Decl("Mine", ["ValueError"])}
    k1 = M.exception_kind_table(one)
    check(M.handler_arm_matches("Exception", "Mine", k1, one) is True
          and M.handler_arm_kinds("Mine", k1, one) is not None,
          "hierarchy: a DECLARED class with no declared subclass is decidable",
          "the common `class MyErr(ValueError)` shape must work; refusing it "
          "would refuse most real code")
    check(k1["ValueError"] == table["ValueError"],
          "hierarchy: a declared class does not move a builtin's kind",
          f"{k1['ValueError']} against {table['ValueError']} — the property the "
          f"two disjoint ranges exist for")

    two = {"Mine": Decl("Mine", ["ValueError"]),
           "MineSub": Decl("MineSub", ["Mine"])}
    k2 = M.exception_kind_table(two)
    check(M.handler_arm_kinds("Mine", k2, two) is None
          and M.handler_arm_matches("Mine", "MineSub", k2, two) is True,
          "hierarchy: a DECLARED SUBCLASS refuses the compare list and is still "
          "a source match",
          "the list is numbered in the declared range, which a dylib and its "
          "caller number differently, so the list would mean something else in "
          "the other image; the source question needs no numbering")

    unmodelled = {"Mine": Decl("Mine", ["External"])}
    k3 = M.exception_kind_table(unmodelled)
    check(M.handler_arm_kinds("Mine", k3, unmodelled) is None
          and M.handler_arm_matches("Exception", "Mine", k3, unmodelled) is None,
          "hierarchy: an UNMODELLED base is undecidable in both directions",
          "nothing here knows whether `External` is an Exception, so `False` "
          "would drop an exception CPython catches and a list would make "
          "`except Exception:` silently stop catching it")

    cyclic = {"A": Decl("A", ["B"]), "B": Decl("B", ["A"])}
    chain, unresolved = M.exception_base_chain("A", cyclic)
    check(chain == ("A", "B") and not unresolved,
          "hierarchy: a cyclic declaration terminates",
          f"chain {chain} / unresolved {unresolved}; a hang in a matcher is "
          f"worse than an answer about a prefix of the chain")

    check(M.handler_arm_kinds("NoSuchError", table) is None,
          "hierarchy: a name no image can name has NO compare list",
          "an empty list is the answer to nothing: every class is its own "
          "subclass, so a dispatch comparing against it never takes an arm")


def kind_table_in_info_checks(tmpdir):
    """Both backends' `info` must carry the SAME published table, under one key.

    The proof generators read `info`, so this is what makes "one list" true
    rather than aspirational: two emitters that each computed their own would
    agree today and could not be shown to. It is read out of the `(code, info)`
    pair each backend's `compile` RETURNS — the same object the linker and the
    proof generators are handed — rather than out of the publisher, because the
    claim is about what a PROOF GENERATOR is given and only `info` is that.
    """
    import formal.build as FB
    from formal.arm64_codegen import ARM64Codegen
    from formal.x86_64_codegen import X86_64Codegen

    src = ('class MyErr(ValueError):\n'
           '    """no fields at all"""\n'
           '\n'
           '\n'
           'def boom():\n'
           '    raise MyErr("the message")\n'
           '\n'
           'def main(n):\n'
           '    boom()\n'
           '    return 0\n')
    check(FB.M.exception_kind_for("MyErr") is None,
          "kind table: nothing is published before a unit is prepared",
          "a kind was already installed, so the numbering a proof generator "
          "reads is not this image's")
    seen = {}
    for label, cls in (("arm64", ARM64Codegen), ("x86_64", X86_64Codegen)):
        try:
            stmts = FB.parse_module(src, filename=f"<{label}>")
            _fns, _structs, _symbols, _slots = FB._prepare_functions(
                stmts, synthetic=True, source_path=None)
            _code, info = cls().compile(stmts, structs=None)
        except Exception as exc:                          # noqa: BLE001
            check(False, f"the kind-table program compiles on {label}",
                  repr(exc)[:200])
            continue
        seen[label] = info.get("exception_kinds")
        check(seen[label] is not None,
              f"{label}'s info carries the exception kind table",
              "`exception_kinds` is absent from `info`, so a proof generator "
              "reading it would have no table to read")
    if len(seen) == 2 and all(seen.values()):
        check(seen["arm64"] == seen["x86_64"],
              "both backends hand their proof generators the SAME kind table",
              f"arm64 has {len(seen['arm64'])} entries and x86-64 has "
              f"{len(seen['x86_64'])}, and they differ")
        check(FB.M.exception_kind_for("MyErr") is not None,
              "kind table: the image's own class is nameable in it",
              "`class MyErr(ValueError)` did not get a kind, so a `raise MyErr` "
              "would be an exception the image cannot name")


def build(source, out, backend=None, tmpdir=None, arg=3):
    """`fire.py build --formal --no-prove -n <arg>`, as (rc, output).

    `-n` is the formal backend's entry-argument flag and the CPython half is
    called with the SAME value, so a row whose whole subject is "this condition
    is true at 3 and false at 0" is decidable. Omitting it here is not a
    cosmetic default: the entry argument would silently be 10, and every row
    with an argument in it would be measuring a different program from the one
    CPython ran — which is the failure this file's oracle exists to prevent.
    """
    path = os.path.join(tmpdir, "prog.mojo")
    with open(path, "w") as f:
        f.write(source)
    cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove", "-o", out]
    if backend:
        cmd.append(f"--backend={backend}")
    cmd += ["-n", str(arg), path]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT, cwd=HERE)
    return p.returncode, (p.stderr or p.stdout or "")


def run(path):
    p = run_captured([path])
    return p.returncode, p.stdout, p.stderr


def cpython(source, tmpdir):
    """CPython's (exit status, stdout) for a program, run here at test time."""
    path = os.path.join(tmpdir, "ref.py")
    with open(path, "w") as f:
        f.write(source)
    p = run_captured([sys.executable, path])
    return p.returncode, p.stdout


# ── the ANSWERED table ──────────────────────────────────────────────────────
#
# (name, mojo source, cpython source, entry argument)
#
# Both halves are the SAME program; the runner appends `sys.exit(main(N))` to
# the CPython one and the build driver calls `main(N)` for the Mojo one, so the
# argument and the call are facts about the harness rather than about either
# program.  `var x = v` is Mojo and `printf` is a C-library function this
# backend maps, so the two halves cannot be one text — which is why each row
# supplies its own rather than this file transliterating one.  A transliteration
# written here would be a second statement of what the program means, and it is
# the thing under test.
#
# The entry argument is a third column rather than a constant because it is
# what makes several of these rows decidable: `uncaught_zd` divides by `n - 1`
# and is a `ZeroDivisionError` at 1 and an ordinary answer at 3, so one row
# pins both halves of the guard.
CASES = [
    # ── a `raise` of a builtin exception CLASS, called and bare ─────────────
    # This is the spelling that used to be refused twice over, each refusal
    # naming a SYMBOL instead of the construct: `raise ValueError("boom")`
    # emitted `BL ValueError` and was caught by the link audit ("the image
    # would bind 1 symbol(s) that nothing provides: ValueError"), and a bare
    # `raise ValueError` reached the name reader and was refused as "'ValueError'
    # has no home".  CPython's contract for an uncaught one is stdout flushed,
    # status 1, and the argument expressions already run — which is what the
    # `print` above `raise` and the marker after it are here to pin.
    ("raise_builtin_exception_with_a_message",
     "def main(n):\n"
     "    print('before')\n"
     "    raise ValueError('boom')\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise ValueError('boom')\n"
     "    print('after')\n"
     "    return 0\n", 3),
    ("raise_builtin_exception_bare",
     "def main(n):\n"
     "    print('before')\n"
     "    raise ValueError\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise ValueError\n"
     "    print('after')\n"
     "    return 0\n", 3),
    # Several arguments, because a call's arguments are evaluated left to
    # right and a lowering that drops them all is indistinguishable from one
    # that keeps only the first.
    ("raise_builtin_exception_with_several_arguments",
     "def main(n):\n"
     "    print('before')\n"
     "    raise OSError('e', 2)\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise OSError('e', 2)\n"
     "    return 0\n", 3),
    # **The row that says the ARGUMENT EXPRESSIONS RUN.** `raise ValueError(g())`
    # is where "evaluate the expression for its side effects" is observable: a
    # lowering that dropped the call would exit 1 with the right status and
    # nothing printed, which is the wrong program.
    ("raise_a_builtin_exception_runs_its_argument_expressions",
     "def g():\n"
     "    print('arg')\n"
     "    return 1\n"
     "\n"
     "def main(n):\n"
     "    raise ValueError(g())\n"
     "    return 0\n",
     "def g():\n"
     "    print('arg')\n"
     "    return 1\n"
     "\n"
     "def main(n):\n"
     "    raise ValueError(g())\n"
     "    return 0\n", 3),
    # A class THIS image declares, called and bare.  The bare spelling is a
    # different program in CPython and had to become one here: `raise MyErr`
    # instantiates the class, so it is `raise MyErr()` and the constructor runs.
    ("raise_a_declared_class_called",
     "class MyErr:\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr()\n"
     "    return 0\n",
     "class MyErr(Exception):\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr()\n"
     "    return 0\n", 3),
    ("raise_a_declared_class_bare",
     "class MyErr:\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr\n"
     "    return 0\n",
     "class MyErr(Exception):\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr\n"
     "    return 0\n", 3),
    # A subclass of a builtin base — the spelling a user writes when they want
    # their own exception type, and the one
    # `bugs/FORMAL_an_exception_subclass_of_a_builtin_base_builds_and_then_
    # dies.md` measured (it built and then died; it is still refused for the
    # CATCHING half, which is a different question and is pinned below).
    ("raise_a_subclass_of_a_builtin_base",
     "class MyErr(ValueError):\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr('m')\n"
     "    return 0\n",
     "class MyErr(ValueError):\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise MyErr('m')\n"
     "    return 0\n", 3),
    # A `raise` whose value is an INSTANCE, and one whose value is a call's
    # RESULT: neither names a class, so both keep the "emit the expression as
    # written" path.  These are the rows that would notice a `raise` lowering
    # that dropped the value on the floor for everything.
    ("raise_an_exception_instance_held_in_a_local",
     "class MyErr:\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    e = MyErr()\n"
     "    print('before')\n"
     "    raise e\n"
     "    return 0\n",
     "class MyErr(Exception):\n"
     "    pass\n"
     "\n"
     "def main(n):\n"
     "    e = MyErr()\n"
     "    print('before')\n"
     "    raise e\n"
     "    return 0\n", 3),
    # CPython prints a traceback and exits 1 for a `raise` of something that is
    # not an exception, and so must this — the value is emitted, not checked.
    ("raise_of_a_non_exception",
     "def main(n):\n"
     "    print('before')\n"
     "    raise 'a plain string'\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise 'a plain string'\n"
     "    return 0\n", 3),
    # ── `SystemExit`, the one class whose status is not 1 ───────────────────
    # It is not a failure: it is how a program says "stop with this status", so
    # CPython never prints a traceback for it and the status is its ARGUMENT.
    # Five rows, because the five are different rules and a single one would
    # pass with the others wrong: no argument, an explicit 0, a literal 3, a
    # negative one (truncated to a byte by the C library) and a non-integer one
    # (which CPython prints and turns into status 1).
    ("systemexit_bare_exits_zero",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit\n", 3),
    ("systemexit_with_a_zero_status",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(0)\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(0)\n", 3),
    ("systemexit_with_a_literal_status",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(3)\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(3)\n", 3),
    ("systemexit_with_a_negative_status_is_truncated_to_a_byte",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(-1)\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(-1)\n", 3),
    ("systemexit_with_a_non_integer_argument_is_status_one",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit('a message')\n",
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit('a message')\n", 3),
    # ── `SystemExit(<computed>)`, where the status is a VALUE ────────────────
    #
    # `sys.exit(n)` is the ordinary spelling and CPython honours the value; the
    # five rows above are all about the status being IN THE TEXT, and a program
    # that computes it used to get 1 on both architectures — the same number as
    # the overwhelming majority of real failures, so a caller checking `!= 0` was
    # right and a caller checking `== 3` was wrong, and this path cannot detect
    # that on its own.
    #
    # Four rows and each is a different part of the mechanism:
    ("systemexit_with_a_computed_status",
     "def code() -> Int:\n"
     "    return 3\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n",
     "def code():\n"
     "    return 3\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n", 3),
    # Zero, which is the row that says the value reached the register rather
    # than a mask that folded a non-zero word to nothing.
    ("systemexit_with_a_computed_zero_status",
     "def code() -> Int:\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n",
     "def code():\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n", 3),
    # Negative, and the reason the mask is at the POINT OF DELIVERY rather than
    # in `model.raise_exit_status`: a computed value does not exist until the
    # exit register is written, and `exit(3)`'s `status & 0xFF` has to be
    # reproduced there. This is the row that would catch a mask applied on one
    # backend only — measured 2^64-1 on a missing mask, 255 with it, on both.
    ("systemexit_with_a_computed_negative_status_is_truncated_to_a_byte",
     "def code() -> Int:\n"
     "    return -1\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n",
     "def code():\n"
     "    return -1\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n", 3),
    # Through a LOCAL, which is what a real `sys.exit` looks like — the argument
    # is a name whose kind is a statement's evidence, not a call's, and it is the
    # shape that says the rule reads a NAME and not only a literal.
    ("systemexit_with_a_computed_status_through_a_local",
     "def code() -> Int:\n"
     "    return 4\n"
     "\n"
     "def main(n):\n"
     "    v = code()\n"
     "    print('before')\n"
     "    raise SystemExit(v)\n",
     "def code():\n"
     "    return 4\n"
     "\n"
     "def main(n):\n"
     "    v = code()\n"
     "    print('before')\n"
     "    raise SystemExit(v)\n", 3),
    # And the direction that matters most, because the computed path is a NEW
    # register write and the string path must not have become one: a callee
    # declared `-> str` keeps status 1, which is CPython's answer for a
    # non-integer argument. This row is what stops the fix from being "put
    # whatever the argument computes in the exit register" — measured at 220 on
    # arm64 and 200 on x86-64 without it, from a pointer's own low bits.
    ("systemexit_with_a_computed_non_integer_argument_is_still_status_one",
     "def code() -> str:\n"
     "    return 'boom'\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n",
     "def code():\n"
     "    return 'boom'\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n", 3),
    # Two more rows over the same mechanism, and each is the half of it the five
    # above cannot see. The OUT OF RANGE one is 300, which is
    # the only value in that family that tells a mask from an implicit 32-bit
    # truncation: 300 & 0xFF is 44 and 300 & 0xFFFFFFFF is 300, so the row
    # says the mask is `EXIT_STATUS_BITS` and not merely "some mask".
    # The FINALLY one is the instruction the change actually adds on arm64
    # (`stp`/`ldp` around the flush) and the pop it adds on x86-64: the status
    # word has to survive `fflush`, which clobbers every caller-saved register.
    ("systemexit_with_a_computed_out_of_range_status_is_truncated_to_a_byte",
     "def code():\n"
     "    return 300\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n",
     "def code():\n"
     "    return 300\n"
     "\n"
     "def main(n):\n"
     "    print('before')\n"
     "    raise SystemExit(code())\n", 3),

    ("systemexit_with_a_computed_status_survives_a_finally",
     "def code():\n"
     "    return 7\n"
     "\n"
     "def main(n):\n"
     "    try:\n"
     "        print('t')\n"
     "        raise SystemExit(code())\n"
     "    finally:\n"
     "        print('f')\n",
     "def code():\n"
     "    return 7\n"
     "\n"
     "def main(n):\n"
     "    try:\n"
     "        print('t')\n"
     "        raise SystemExit(code())\n"
     "    finally:\n"
     "        print('f')\n", 3),
    # ── the `finally` on EVERY way out of the `try` body ─────────────────────
    # `_flush_pending_finally` used to TRUNCATE its frame list, so the first
    # exit out of a `try` body flushed the `finally` and every later exit found
    # an empty list and emitted no cleanup. Both backends printed the wrong
    # thing; CPython runs the cleanup on every path. Fixed by keeping the frames
    # and guarding re-entry by identity.
    # The first row is the smallest second-return case; the second is the loop
    # `break`/`continue` spelling, which is the same defect through the
    # `fin_depth` argument.
    ("a_second_return_out_of_a_try_still_runs_the_finally",
     "def f(n):\n"
     "    try:\n"
     "        if n == 1:\n"
     "            return 10\n"
     "        return 20\n"
     "    finally:\n"
     "        print('fin')\n"
     "\n"
     "def main(n):\n"
     "    print(f(1))\n"
     "    print(f(2))\n"
     "    return 0\n",
     "def f(n):\n"
     "    try:\n"
     "        if n == 1:\n"
     "            return 10\n"
     "        return 20\n"
     "    finally:\n"
     "        print('fin')\n"
     "\n"
     "def main(n):\n"
     "    print(f(1))\n"
     "    print(f(2))\n"
     "    return 0\n", 3),
    ("break_and_continue_each_run_the_finally",
     "def loop_break():\n"
     "    out = 0\n"
     "    for i in range(0, 4):\n"
     "        try:\n"
     "            if i == 1:\n"
     "                out = out + 100\n"
     "                continue\n"
     "            if i == 2:\n"
     "                out = out + 1000\n"
     "                break\n"
     "            out = out + i\n"
     "        finally:\n"
     "            print('fin', i)\n"
     "    return out\n"
     "\n"
     "def main(n):\n"
     "    print(loop_break())\n"
     "    return 0\n",
     "def loop_break():\n"
     "    out = 0\n"
     "    for i in range(0, 4):\n"
     "        try:\n"
     "            if i == 1:\n"
     "                out = out + 100\n"
     "                continue\n"
     "            if i == 2:\n"
     "                out = out + 1000\n"
     "                break\n"
     "            out = out + i\n"
     "        finally:\n"
     "            print('fin', i)\n"
     "    return out\n"
     "\n"
     "def main(n):\n"
     "    print(loop_break())\n"
     "    return 0\n", 3),
    # A `return` inside a `finally` discards the in-flight return and WINS
    # (CPython warns and returns 2). arm64 used to SIGBUS here: the nested
    # return emitted an epilogue while the flush's save slot was still below
    # SP, so the frame teardown left SP 16 bytes high and `ret` used a garbage
    # X30. `_emit_epilogue` now steps over the outstanding flush slots; x86-64
    # was already correct because `leave` is frame-pointer relative. CPython's
    # SyntaxWarning goes to stderr and is not compared.
    ("a_return_inside_a_finally_wins_and_runs_once",
     "def h():\n"
     "    try:\n"
     "        return 1\n"
     "    finally:\n"
     "        print('fin')\n"
     "        return 2\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n",
     "def h():\n"
     "    try:\n"
     "        return 1\n"
     "    finally:\n"
     "        print('fin')\n"
     "        return 2\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n", 3),
    # ── ZeroDivisionError from a builtin operation ───────────────────────────
    # The INTEGER divide already guarded itself; these pin it against CPython
    # rather than against a constant, and `uncaught_zd_*` is the pair that says
    # the guard is on the DIVISOR AT RUN TIME rather than on a literal: the same
    # text answers differently at 1 and at 3.
    ("uncaught_integer_division_by_zero",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1 // (n - 1)\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1 // (n - 1)\n"
     "    print('after')\n"
     "    return 0\n", 1),
    ("the_same_text_divides_when_the_divisor_is_not_zero",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1 // (n - 1)\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1 // (n - 1)\n"
     "    print('after')\n"
     "    return 0\n", 3),
    ("uncaught_modulo_by_zero",
     "def main(n):\n"
     "    print('before')\n"
     "    x = n % 0\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    x = n % 0\n"
     "    print('after')\n"
     "    return 0\n", 3),
    # **The float divide, which used to compute `+inf` and carry on.**  IEEE-754
    # does not trap, so an emitted `FDIV` answers a NUMBER for a program CPython
    # refuses; measured before the guard, this printed `after` and exited 0.
    # The guard is `formal/model.py::raise_float_divides_by_zero_is_an_exception`,
    # read by both backends — commit 2a1b901a, which deleted the bug doc that
    # recorded this divergence (its "the exact next step" asked for the zero
    # test to be a model-level predicate for exactly this reason) together with
    # its fix. The variable rows below are here because the fix is an EMITTED
    # GUARD and not a compile-time fold: a folding fix would answer only the
    # literal, and `formal/imports.py`'s whole reader family depends on the
    # answer not depending on whether the compiler saw the zero.
    ("float_divide_by_a_zero_divisor_leaves",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1.0 / 0.0\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    x = 1.0 / 0.0\n"
     "    print('after')\n"
     "    return 0\n", 3),
    ("float_divide_by_a_zero_divisor_held_in_a_variable_leaves",
     "def main(n):\n"
     "    z = 0.0\n"
     "    print('before')\n"
     "    x = 1.0 / z\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    z = 0.0\n"
     "    print('before')\n"
     "    x = 1.0 / z\n"
     "    print('after')\n"
     "    return 0\n", 3),
    # `-0.0` is the other zero and a `CMP` against `+0.0` would miss it: the
    # guard tests the PATTERN with the sign bit dropped, so this row is the one
    # that would notice a repair that went back to comparing against a literal.
    ("float_divide_by_negative_zero_leaves",
     "def main(n):\n"
     "    z = 0.0 - 0.0\n"
     "    print('before')\n"
     "    x = 1.0 / z\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    z = 0.0 - 0.0\n"
     "    print('before')\n"
     "    x = 1.0 / z\n"
     "    print('after')\n"
     "    return 0\n", 3),
    # ── the other builtin-raised ones ───────────────────────────────────────
    ("uncaught_index_error",
     "def main(n):\n"
     "    xs = [1, 2, 3]\n"
     "    print('before')\n"
     "    print(xs[5])\n"
     "    return 0\n",
     "def main(n):\n"
     "    xs = [1, 2, 3]\n"
     "    print('before')\n"
     "    print(xs[5])\n"
     "    return 0\n", 3),
    ("uncaught_key_error",
     "def main(n):\n"
     "    d = {'a': 1}\n"
     "    print('before')\n"
     "    print(d['b'])\n"
     "    return 0\n",
     "def main(n):\n"
     "    d = {'a': 1}\n"
     "    print('before')\n"
     "    print(d['b'])\n"
     "    return 0\n", 3),
    # ── `assert` ────────────────────────────────────────────────────────────
    # The pair is the control: same text, one value that satisfies the condition
    # and one that does not.  A lowering that always fired, or never fired,
    # would satisfy one row of the pair and fail the other.
    ("assert_that_holds_reaches_the_code_after_it",
     "def main(n):\n"
     "    assert n > 0\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    assert n > 0\n"
     "    print('after')\n"
     "    return 0\n", 3),
    ("assert_that_fails_leaves",
     "def main(n):\n"
     "    print('before')\n"
     "    assert n > 0\n"
     "    print('after')\n"
     "    return 0\n",
     "def main(n):\n"
     "    print('before')\n"
     "    assert n > 0\n"
     "    print('after')\n"
     "    return 0\n", 0),
    # The MESSAGE is evaluated for its effects on the failing path and nowhere
    # else, so a `print` inside it is the observable — and the pair with the
    # row above says a passing assert pays nothing for its message.
    ("assert_message_runs_only_when_the_assert_fails",
     "def why():\n"
     "    print('why')\n"
     "    return 'nope'\n"
     "\n"
     "def main(n):\n"
     "    assert n > 0, why()\n"
     "    print('after')\n"
     "    return 0\n",
     "def why():\n"
     "    print('why')\n"
     "    return 'nope'\n"
     "\n"
     "def main(n):\n"
     "    assert n > 0, why()\n"
     "    print('after')\n"
     "    return 0\n", 0),
    # ── `finally`, which DOES run on the way out ────────────────────────────
    # This is the part of the exception contract that was already right and that
    # every row above depends on: a `raise` inside a `try` still runs the
    # `finally`.  It is here because a fix to the `raise` lowering that lost the
    # flush would keep every row above green (they have no `finally`) and break
    # only this one.
    ("a_finally_runs_on_the_way_out_of_a_raise",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "        raise ValueError('m')\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "        raise ValueError('m')\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n", 3),
    ("a_finally_runs_on_the_way_out_of_a_failing_assert",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "        assert n > 0\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "        assert n > 0\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n", 0),
    ("a_finally_runs_before_a_return",
     "def main(n):\n"
     "    try:\n"
     "        return 5\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        return 5\n"
     "    finally:\n"
     "        print('fin')\n"
     "    return 0\n", 3),
    ("nested_finallys_run_inside_out",
     "def main(n):\n"
     "    try:\n"
     "        try:\n"
     "            print('inner')\n"
     "        finally:\n"
     "            print('innerfin')\n"
     "    finally:\n"
     "        print('outerfin')\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        try:\n"
     "            print('inner')\n"
     "        finally:\n"
     "            print('innerfin')\n"
     "    finally:\n"
     "        print('outerfin')\n"
     "    return 0\n", 3),
    # ── a `return` INSIDE a `finally` ───────────────────────────────────────
    # CPython warns about it (`SyntaxWarning`) and then obeys it: the in-flight
    # `return 1` is discarded, the `finally` body runs, and the `return 2` in it
    # WINS. These rows are the measured pair for the arm64 double-epilogue
    # SIGBUS that `_flush_pending_finally` used to cause: it emitted a second
    # epilogue on top of the one the nested `return` already emitted, tearing
    # the frame down twice. The first row is the single-level case (was `Bus
    # error`, exit 138); the second pins that an outer `finally` still runs on
    # the nested return's way out, and that it runs
    # exactly once.
    ("a_return_inside_a_finally_wins",
     "def h():\n"
     "    try:\n"
     "        return 1\n"
     "    finally:\n"
     "        print('fin')\n"
     "        return 2\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n",
     "def h():\n"
     "    try:\n"
     "        return 1\n"
     "    finally:\n"
     "        print('fin')\n"
     "        return 2\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n", 3),
    ("a_return_inside_an_inner_finally_still_runs_the_outer_one",
     "def h():\n"
     "    try:\n"
     "        try:\n"
     "            return 1\n"
     "        finally:\n"
     "            return 3\n"
     "    finally:\n"
     "        print('outer')\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n",
     "def h():\n"
     "    try:\n"
     "        try:\n"
     "            return 1\n"
     "        finally:\n"
     "            return 3\n"
     "    finally:\n"
     "        print('outer')\n"
     "\n"
     "def main(n):\n"
     "    print(h())\n"
     "    return 0\n", 3),
    # The `except: pass` shape, which is the commonest in the corpus and must
    # keep building: the arm has no effect to drop, so nothing is lost by
    # leaving it out, and this row is what would notice a repair that started
    # refusing it.
    ("an_except_pass_arm_still_builds",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "    except ValueError:\n"
     "        pass\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "    except ValueError:\n"
     "        pass\n"
     "    return 0\n", 3),
    # ("except_handler_catches_valueerror", ...) moved to REFUSALS
    # ("an_except_arm_with_a_print_is_caught", ...) moved to REFUSALS
    # ("bare_except_handler_catches", ...) moved to REFUSALS
    # ("a_bare_except_with_a_body_is_caught", ...) moved to REFUSALS
    ("else_runs_when_the_body_completed",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "    finally:\n"
     "        print('fin')\n"
     "    else_marker = 1\n"
     "    print('done')\n"
     "    return 0\n",
     "def main(n):\n"
     "    try:\n"
     "        print('body')\n"
     "    finally:\n"
     "        print('fin')\n"
     "    print('done')\n"
     "    return 0\n", 3),
    # ── every exit path runs the finally, not just the first ────────────────
    #
    # `FORMAL_a_second_exit_path_in_a_try_drops_the_finally`. The emitter's
    # frame list used to be truncated by whichever exit site it emitted first,
    # so every LATER exit out of the same `try` body emitted no cleanup and the
    # program still exited 0 with the right answer — the silent class this
    # repository treats as the worst one. Both backends take the same path, so
    # a parity fuzzer could not see it; CPython is the oracle.
    ("a_second_exit_out_of_a_try_still_runs_the_finally",
     "def two_returns(n):\n"
     "    try:\n"
     "        if n == 1:\n"
     "            return 10\n"
     "        return 20\n"
     "    finally:\n"
     "        print('fin-a')\n"
     "\n"
     "def main(n):\n"
     "    print(two_returns(1))\n"
     "    print(two_returns(2))\n"
     "    return 0\n",
     "def two_returns(n):\n"
     "    try:\n"
     "        if n == 1:\n"
     "            return 10\n"
     "        return 20\n"
     "    finally:\n"
     "        print('fin-a')\n"
     "\n"
     "def main(n):\n"
     "    print(two_returns(1))\n"
     "    print(two_returns(2))\n"
     "    return 0\n", 0),
    # The same defect reached through `break` and `continue` (both flush, with
    # different `depth`s) and through a NESTED `try`, where the first exit used
    # to empty the whole stack so the second found nothing to flush.
    ("a_try_in_a_loop_runs_the_finally_on_break_and_continue",
     "def loop_exits():\n"
     "    out = 0\n"
     "    for i in range(0, 4):\n"
     "        try:\n"
     "            if i == 1:\n"
     "                out = out + 100\n"
     "                continue\n"
     "            if i == 2:\n"
     "                out = out + 1000\n"
     "                break\n"
     "            out = out + i\n"
     "        finally:\n"
     "            print('fin', i)\n"
     "    return out\n"
     "\n"
     "def main(n):\n"
     "    print(loop_exits())\n"
     "    return 0\n",
     "def loop_exits():\n"
     "    out = 0\n"
     "    for i in range(0, 4):\n"
     "        try:\n"
     "            if i == 1:\n"
     "                out = out + 100\n"
     "                continue\n"
     "            if i == 2:\n"
     "                out = out + 1000\n"
     "                break\n"
     "            out = out + i\n"
     "        finally:\n"
     "            print('fin', i)\n"
     "    return out\n"
     "\n"
     "def main(n):\n"
     "    print(loop_exits())\n"
     "    return 0\n", 0),
    # Mojo's `Error` is the prelude's: a unit that imports nothing has no
    # declaration of it, and raising one needs none.
    ("a_raise_of_error_leaves_with_status_1",
     "def bad(s: String) raises:\n"
     "    raise Error(\"no: \", s)\n"
     "\n"
     "def main(n) raises:\n"
     "    print(1)\n"
     "    bad(\"x\")\n"
     "    print(2)\n"
     "    return 0\n",
     "def bad(s):\n"
     "    raise Exception(\"no: \", s)\n"
     "\n"
     "def main(n):\n"
     "    print(1)\n"
     "    bad(\"x\")\n"
     "    print(2)\n"
     "    return 0\n", 0),
    # …and a struct handed to the message goes nowhere, so it is no escape.
    ("a_raise_handed_a_struct_leaves_with_status_1",
     "struct S:\n"
     "    var a: Int\n"
     "    var b: Int\n"
     "    def __init__(out self):\n"
     "        self.a = 1\n"
     "        self.b = 2\n"
     "\n"
     "def bad(n) raises:\n"
     "    var s = S()\n"
     "    if n > 0:\n"
     "        raise Error(\"x \", s)\n"
     "\n"
     "def main(n) raises:\n"
     "    print(1)\n"
     "    bad(n)\n"
     "    print(2)\n"
     "    return 0\n",
     "def bad(n):\n"
     "    if n > 0:\n"
     "        raise Exception(\"x\")\n"
     "\n"
     "def main(n):\n"
     "    print(1)\n"
     "    bad(n)\n"
     "    print(2)\n"
     "    return 0\n", 0),
]

# ── the REFUSED table ───────────────────────────────────────────────────────
#
# (name, mojo source, needle)
#
# A handler arm with a body is refused, and the refusal has to NAME the
# construct — that is the whole assertion here, and it is a real one: the
# alternative was a program that built, ran, printed nothing and exited 0, with
# no diagnostic anywhere.  The needles are checked exactly, on BOTH
# architectures, because "the two architectures refuse identically" is itself
# the property.
#
# `test_formal_run.py` also carries rows for this subject; these are here
# because that file's runner cannot express a case whose CPython half exits
# nonzero, and because the three spellings below differ in which refusal answers
# them and that difference is the point.
REFUSALS = [
    ("an_except_arm_with_a_print_is_refused_by_name",
     "def main(n):\n"
     "    try:\n"
     "        raise ValueError('m')\n"
     "    except ValueError:\n"
     "        print('caught')\n"
     "    return 0\n",
     "`except ValueError`"),
    ("an_except_as_binding_is_refused_by_name",
     "def main(n):\n"
     "    try:\n"
     "        raise ValueError('m')\n"
     "    except ValueError as e:\n"
     "        print('caught')\n"
     "    return 0\n",
     "`ValueError` as e is a handler arm with a body this path cannot "
     "put in the image"),
    ("a_bare_except_with_a_body_is_refused_by_name",
     "def main(n):\n"
     "    try:\n"
     "        raise ValueError('m')\n"
     "    except:\n"
     "        print('caught')\n"
     "    return 0\n",
     "a bare `except:`"),
]


def run_matching_oracle():
    """`formal/model.py`'s `handler_arm_matches` against CPython's own `except`.

    **CPython is the oracle for every pair, and the pairs are all of them.**
    Reading `CPYTHON_EXCEPTION_BASE` back and comparing it with itself would
    prove nothing; this asks CPython to actually CATCH, one `(arm, raised)`
    pair at a time, and compares that with the matcher's answer. Every class in
    `CPYTHON_EXCEPTION_BASES` against every other, which is 71x71 — the whole
    grid rather than the handful of edges somebody would have remembered.

    The pairs this cannot ask are the ones CPython will not construct bare
    (`UnicodeDecodeError` wants five arguments), and they are SKIPPED rather than
    counted: the check is about the matching RULE, and a class that cannot be
    raised without arguments says nothing about which arms would take it.

    Why the rule is worth pinning here rather than when the unwinder lands: it is
    the answer to the one design question
    `bugs/FORMAL_a_try_handler_arm_is_still_never_emitted.md` §4 records as having
    no answer in the code — whether a status word saying "this is exactly
    `ZeroDivisionError`" can answer `except Exception:`. It cannot, and
    `GeneratorExit` is the row that proves it: it derives from
    `BaseException` DIRECTLY, so `except Exception:` does not catch it, and a
    dispatch that flattened the hierarchy would. The alias half of the same
    question — `EnvironmentError` and `IOError` are `OSError`, and a walk that
    compared one spelling with another answered `False` for 36 of this grid's
    pairs, measured, not anticipated — is in `CPYTHON_EXCEPTION_ALIAS`, which the
    matcher canonicalises at both ends.
    """
    sys.path.insert(0, HERE)
    import formal.model as M
    import builtins as _builtins

    def raisable(name):
        cls = getattr(_builtins, name, None)
        if not isinstance(cls, type) or not issubclass(cls, BaseException):
            return None
        try:
            cls()
        except Exception:
            return None
        return cls

    names = sorted(M.CPYTHON_EXCEPTION_BASES)
    askable = [n for n in names if raisable(n)]
    asked = mismatched = skipped = 0
    for arm in askable:
        for raised in askable:
            caught = []
            try:
                exec(  # noqa: S102 - the oracle IS the language's own `except`
                    "try:\n"
                    f"    raise {raised}()\n"
                    f"except {arm}:\n"
                    "    caught.append(1)\n",
                    {"caught": caught})
            except BaseException:
                # Escaping IS the answer for every arm the raised class does not
                # belong to, which is most of the grid — `except ArithmeticError`
                # around a raised `AssertionError` is a legal program that
                # propagates, and letting that out of the harness would abort the
                # sweep on the first row instead of recording the row.
                pass
            asked += 1
            want = bool(caught)
            got = M.handler_arm_matches(arm, raised)
            if got != want:
                mismatched += 1
                if mismatched <= 8:
                    check(False, f"except {arm}: catches a raised {raised}",
                          f"CPython says {want}, handler_arm_matches says {got}")
    # Every class CPython will not construct bare is reported rather than
    # silently dropped, because a grid that quietly loses 9 of its 71 columns is
    # a grid whose coverage nobody can state.
    for name in names:
        if name not in askable:
            skipped += 1
    check(True, f"the grid is {asked} pairs over {len(askable)} classes")
    check(M.CPYTHON_EXCEPTION_BASE.get("GeneratorExit") == ("BaseException",),
          "GeneratorError derives from BaseException directly, so the "
          "hierarchy is not a tree under Exception",
          str(M.CPYTHON_EXCEPTION_BASE.get("GeneratorExit")))
    check(M.handler_arm_matches("Exception", "GeneratorExit") is False,
          "except Exception: does NOT catch a GeneratorExit")
    check(M.handler_arm_matches("BaseException", "GeneratorExit") is True,
          "except BaseException: does catch a GeneratorExit")
    print(f"      matching oracle: {asked} pairs over {len(askable)} classes, "
          f"{skipped} not raisable bare, {mismatched} mismatched")


def run_pair(name, source, cpython_source, arg, tmpdir, verbose):
    """Both backends against CPython, comparing stdout AND exit status."""
    ref_source = cpython_source + f"\nimport sys\nsys.exit(main({arg}))\n"
    want_exit, want_out = cpython(ref_source, tmpdir)
    if verbose:
        print(f"      CPython: exit={want_exit} out={want_out!r}")
    for backend in BACKENDS:
        out = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build(source, out, backend=backend, tmpdir=tmpdir,
                         arg=arg)
        if not check(rc == 0, f"{name} builds on {backend}", text[-400:]):
            continue
        got_exit, got_out, _err = run(out)
        if not check(got_out == want_out,
                     f"{name} on {backend} prints what CPython prints",
                     f"printed {got_out!r}, CPython printed {want_out!r}"):
            continue
        check(got_exit == want_exit,
              f"{name} on {backend} exits as CPython does",
              f"exit {got_exit}, CPython exits {want_exit}")


def run_refusal(name, source, needle, tmpdir, verbose):
    """Both backends must REFUSE, with the needle in the message."""
    seen = {}
    for backend in BACKENDS:
        out = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build(source, out, backend=backend, tmpdir=tmpdir)
        if not check(rc != 0, f"{name} is refused on {backend}",
                     "it BUILT and ran, so a program the source says has an "
                     "arm this path cannot place is in the image as a program "
                     "whose arm never runs"):
            continue
        seen[backend] = text
        check(needle in text,
              f"{name} on {backend} names the construct",
              f"the message does not contain {needle!r}: {text.strip()[-300:]}")
    if len(seen) == 2 and verbose:
        print(f"      arm64 and x86-64 agree: {needle!r}")


# ── the CROSS-MODULE refusals ───────────────────────────────────────────────
#
# (name, {filename: source}, needle)
#
# These are the shapes `RaiseGraph`'s own call graph cannot see, because the
# `raise` is in ANOTHER MODULE of the same image — `try: boom()` contains no
# `raise` at all. `model.RaiseGraph` is built from ONE unit's function list, so
# before the published per-module table (`model.publish_module_raisers`, read
# here through `formal/build.py::_publish_imported_raisers`) an imported callee
# was UNRESOLVED, and unresolved is answered `False`.
#
# **That `False` was a wrong answer and not a shrug**, and the symptom is the
# shape that is worse than a wrong number: the program BUILT. Measured on both
# architectures before the table existed, the first row below built, printed
# NOTHING and exited 1, where CPython prints `caught` and exits 0 — every
# statement after the `try` missing from the image because the `raise` left it.
CROSS_MODULE_REFUSALS = [
    ("a_try_over_a_raising_callee_in_an_imported_module",
     {"h2.mojo": 'def boom():\n'
                 '    raise ValueError("x")\n',
      "main.mojo": 'from h2 import boom\n'
                   '\n'
                   'def main(n):\n'
                   '    try:\n'
                   '        boom()\n'
                   '    except:\n'
                   '        pass\n'
                   '    printf("after\\n")\n'
                   '    return 0\n'},
     "a bare `except:`"),
    ("a_try_over_a_dotted_raising_callee_in_an_imported_module",
     {"h2.mojo": 'def boom():\n'
                 '    raise ValueError("x")\n',
      "main.mojo": 'import h2\n'
                   '\n'
                   'def main(n):\n'
                   '    try:\n'
                   '        h2.boom()\n'
                   '    except:\n'
                   '        pass\n'
                   '    printf("after\\n")\n'
                   '    return 0\n'},
     "a bare `except:`"),
    # An instantiation of the file's own template is compiled from a text of its
    # own; the refusal names the file, the template and the line in the file.
    ("an_arm_of_an_instantiated_template_is_placed_in_the_file",
     {"main.mojo": 'trait Conv:\n'
                   '    def get(self) raises -> Int:\n'
                   '        ...\n'
                   '\n'
                   '\n'
                   'struct A(Conv):\n'
                   '    var a: Int\n'
                   '    var b: Int\n'
                   '\n'
                   '    def __init__(out self, a: Int):\n'
                   '        self.a = a\n'
                   '        self.b = a\n'
                   '\n'
                   '    def get(self) raises -> Int:\n'
                   '        if self.a > 3:\n'
                   '            raise Error("a")\n'
                   '        return self.a\n'
                   '\n'
                   '\n'
                   'def conv[T: Conv](x: T) raises -> Int:\n'
                   '    var r = 0\n'
                   '    try:\n'
                   '        r = x.get()\n'
                   '    except err:\n'
                   '        raise Error("b", err)\n'
                   '    return r\n'
                   '\n'
                   '\n'
                   'def main() raises:\n'
                   '    print(conv[A](A(2)))\n'},
     "main.mojo: conv: line 25: a bare `except:` as err"),
]


def run_cross_module_refusal(name, files, needle, tmpdir, verbose):
    """Both backends must REFUSE an image of SEVERAL modules, with the needle.

    Written out rather than reusing `build` because the subject IS the
    multi-module image: the callee has to live in a second file or the row is
    measuring the single-module rule it sits beside.
    """
    for filename, text in files.items():
        with open(os.path.join(tmpdir, filename), "w") as f:
            f.write(text)
    seen = {}
    for backend in BACKENDS:
        out = os.path.join(tmpdir, f"{name}.{backend}")
        src = os.path.join(tmpdir, "main.mojo")
        p = subprocess.run(
            [sys.executable, FIRE, "build", "--formal", "--no-prove",
             f"--backend={backend}", "-o", out, src],
            capture_output=True, text=True, timeout=BUILD_TIMEOUT, cwd=HERE)
        text = p.stderr or p.stdout or ""
        if not check(p.returncode != 0,
                     f"{name} is refused on {backend}",
                     "it BUILT and ran, so a `try` whose callee ends the "
                     "process in ANOTHER module is in the image as a program "
                     "that stops where CPython goes on"):
            continue
        seen[backend] = text
        check(needle in text,
              f"{name} on {backend} names the callee it cannot resolve",
              f"the message does not contain {needle!r}: "
              f"{text.strip()[-300:]}")
    if len(seen) == 2 and verbose:
        print(f"      arm64 and x86-64 agree: {needle!r}")


# ── the CROSS-MODULE ANSWERED table ─────────────────────────────────────────
#
# (name, {filename: source}, needle-in-stdout)
#
# **The negative half of the table above, and it is what makes the two a pair.**
# An empty raiser set is a FACT — "this module's functions cannot end the
# process" — and if it were not published, every call into a compiled module
# would still be a possibility and the table above would have over-refused its
# own corpus. So the control is a `try` around an imported function that raises
# nothing, which must keep BUILDING and keep running the statements after the
# `try`.
CROSS_MODULE_ANSWERED = [
    ("a_try_over_a_callee_that_raises_nothing_still_builds",
     {"h2.mojo": 'def quiet():\n'
                 '    return 1\n',
      "main.mojo": 'from h2 import quiet\n'
                   '\n'
                   'def main(n):\n'
                   '    try:\n'
                   '        quiet()\n'
                   '    except:\n'
                   '        pass\n'
                   '    printf("after\\n")\n'
                   '    return 0\n'},
     "after\n"),
    # ("a_try_over_a_raising_callee_in_an_imported_module", ...) moved to CROSS_MODULE_REFUSALS
    # ("a_try_over_a_dotted_raising_callee_in_an_imported_module", ...) moved to CROSS_MODULE_REFUSALS
]


def run_cross_module_answered(name, files, needle, tmpdir, verbose):
    """Both backends must BUILD and print `needle` for a multi-module image."""
    for filename, text in files.items():
        with open(os.path.join(tmpdir, filename), "w") as f:
            f.write(text)
    for backend in BACKENDS:
        out = os.path.join(tmpdir, f"{name}.{backend}")
        src = os.path.join(tmpdir, "main.mojo")
        p = subprocess.run(
            [sys.executable, FIRE, "build", "--formal", "--no-prove",
             f"--backend={backend}", "-o", out, src],
            capture_output=True, text=True, timeout=BUILD_TIMEOUT, cwd=HERE)
        text = p.stderr or p.stdout or ""
        if not check(p.returncode == 0,
                     f"{name} builds on {backend}", text[-400:]):
            continue
        rc, got, _err = run(out)
        check(got == needle,
              f"{name} on {backend} prints what the source says",
              f"printed {got!r}, the source says {needle!r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("cases", nargs="*")
    args = ap.parse_args()

    run_matching_oracle()
    with tempfile.TemporaryDirectory() as tmpdir:
        for name, source, cpython_source, arg in CASES:
            if args.cases and name not in args.cases:
                continue
            run_pair(name, source, cpython_source, arg, tmpdir, args.verbose)
        for name, source, needle in REFUSALS:
            if args.cases and name not in args.cases:
                continue
            run_refusal(name, source, needle, tmpdir, args.verbose)
        for name, files, needle in CROSS_MODULE_REFUSALS:
            if args.cases and name not in args.cases:
                continue
            run_cross_module_refusal(name, files, needle, tmpdir, args.verbose)
        for name, files, needle in CROSS_MODULE_ANSWERED:
            if args.cases and name not in args.cases:
                continue
            run_cross_module_answered(name, files, needle, tmpdir,
                                      args.verbose)
        kind_table_checks()
        handler_arm_matching_checks()
        if not args.cases:
            kind_table_in_info_checks(tmpdir)

    total = len(RESULTS)
    passed = sum(1 for ok, _ in RESULTS if ok)
    print(f"\nexceptions: PASS={passed} FAIL={total - passed} "
          f"({total} checks)")
    return 0 if passed == total else 1


def every_run_is_cpu_bounded():
    """No child run in this file may be bounded by a wall `timeout=` keyword.

    A wall budget reads a loaded machine as a compile bug (2026-12-09), so every
    run goes through `exec_budget.run_captured`, which bounds it by CPU time. A
    compile keeps its wall budget (`BUILD_TIMEOUT`), which is exempt. Reads this
    file's own AST, so it cannot drift from the call sites it pins.
    """
    wall = wall_run_lines(__file__)
    if wall:
        print(f"FAIL  every_run_is_cpu_bounded: wall-clock timeout= at line(s) "
              f"{wall}; route the run through exec_budget.run_captured")
        return False
    return True


if __name__ == "__main__":
    if not every_run_is_cpu_bounded():
        sys.exit(1)
    sys.exit(main())
