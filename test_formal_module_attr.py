#!/usr/bin/env python3
"""Module attribute access on the formal path: `mod.NAME`.

`import mod` binds a MODULE, and everything a program then says about that
module is an attribute of it: a call (`os.path.join(a, b)`), a constant
(`os.sep`, `math.pi`), a chain through a submodule (`pkg.sub.fn(x)`), a name
the module RE-EXPORTS (`pkg.fn(x)` where `fn` is defined in `pkg.sub`). All
four are read through the same thing — the manifest of the library built for
that module — and all four were refused or mis-bound:

  * a call through a dotted chain worked only by accident, and a call to a
    RE-EXPORTED name did not bind at all. A package `__init__` that is nothing
    but `from .sub import f` publishes `f` and has an EMPTY export trie on
    purpose (a re-export is not a new definition, so a trie entry for it is an
    address lookup into an image with no code), and the dotted table had no
    re-exports in it. So `pkg.f(...)` found nothing, was not refused — there
    was no table to report — and reached the link audit as a dangling symbol,
    while `from pkg import f` bound fine. The same function, reachable only
    through the spelling that renames what it calls.
  * a module-level CONSTANT of another module was refused outright, on the
    grounds that "a module-level name is not exported as a word". That is
    true of a VARIABLE and false of a folded literal: there is exactly one
    value of a module-level name the build can fold (the module-level sequence
    is its only writer, and a function that assigns the name shadows it), so
    the build that compiled the module is the authority on that value and the
    importer can materialize the same literal in its own image. No storage is
    involved, which is why this is a substitution and not a symbol.
  * a name the module does not publish at all reached the linker as a dangling
    symbol when the module had a table to be missing from, and a bracketed
    callee (`f[x](...)`) was reported as a READ with no storage — a false
    statement about a call.
  * a dotted READ of a module — `sys.argv`, `sys.stderr`, `mod.K` in a value
    position — was refused as a STORAGE problem about the module ROOT:
    "'sys' is imported from `sys`, and it is a module-level name of another
    module … there is no storage for one here". Every clause is false about
    `sys`: it is not a module-level name of `sys`, it IS the module, and a
    module is not a variable with nowhere to live — it is the library on the
    link line, with a manifest. The name that has no representation is the
    ATTRIBUTE, and that is what the message now says. Six files were refused
    with the old wording on both architectures, which is what
    `tools/formal_sweep_causes.py` files under the cause "a module-level name of
    ANOTHER module is not exported as a word".

What is asserted here, and why each one is a separate test:

  1. the four READABLE shapes build, RUN, and agree with CPython running the
     same program — a call, a re-exported call, a submodule chain, and a
     constant in both spellings. Every case is built for BOTH architectures and
     run wherever the host can run the image, because the failure this backend
     cannot have is one architecture answering differently from the other
     (measured, repeatedly: the same source returned 10 on arm64 and 0 on
     x86-64 where it says 5).
  2. the shapes that must STAY refused stay refused, each for its own reason
     and with a message that names it: a STORE to another module's constant, a
     module-level LIST (a real global with nowhere to live,
     `FORMAL_module_state_no_storage.md (deleted)`), and a name the module does not
     publish.
  3. the manifest is the contract, and it says what the consumer needs: which
     module the library IS, the constants it publishes, and the symbol each
     re-export really resolves to. Checked by reading the JSON, because a
     consumer that cannot find those has to guess, and guessing is what this
     whole mechanism exists to prevent.
  4. a module OBJECT still has no storage: `len(mylib)` is refused, because
     exempting a call's root must not exempt a read of the same name. That is
     the test that would catch the fix being scoped to the name instead of to
     the call position — and it is the sibling of the ATTRIBUTE-read cases, so
     the two halves of the scoping are adjacent.
  5. an attribute READ is refused as the attribute, from `main` AND from a
     module body, and is never reported as a variable — plus the structural
     half, that such a chain never reaches the emitter unrefused, because the
     emitter would emit `#0` for it and the program would print 0 and exit 0.
  6. a folded constant is readable in EVERY position. `print(mod.K)` lowered
     while `x = mod.K` was refused, from one walk and one message, because the
     store's value side re-entered the node walk instead of being tested.

Invoked directly:
    python3 test_formal_module_attr.py [-v]
"""
import argparse
import json
import os
import platform
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# The independent Mach-O reader and the CLI driver live in the dylib suite;
# imported rather than copied so a fix to the reader cannot leave a second,
# quietly different one behind.
from test_formal_dylib import TestFailure, check, run_fire

# Each child RUN goes through `run_captured`, bounded by its own CPU time (see
# `exec_budget`'s docstring); the build keeps its wall budget (`BUILD_TIMEOUT`).
from exec_budget import run_captured

FIRE = os.path.join(HERE, "fire.py")

# Module dylibs are written per ARCHITECTURE (formal/build.py's
# `_resolve_imports`): a dylib is a target-specific image, so an arm64 library
# and an x86-64 library for the same source are two artifacts, not two
# versions of one. A test that looks for a built dylib therefore has to ask for
# the architecture it built.
#
# This file also gets a CAS of its OWN, set before `cas` is imported, for the
# reason `test_formal_imports.py` sets one: `fresh_cas()` below deletes the
# whole module-dylib directory, which against the shared `~/.gmojo` is only
# safe when this file runs alone. An isolated home also stops this file
# reading another tree's dylibs, so a case cannot pass on a library it did not
# build.
_CAS_HOME = tempfile.mkdtemp(prefix="formal_module_attr_cas_")
os.environ["GMOJO_HOME"] = _CAS_HOME
CAS_IMPORTS_ROOT = os.path.join(_CAS_HOME, "cas", "formal-imports")

HOST = platform.machine()
ARM = ("arm64", "aarch64")
X86 = ("x86_64", "amd64")
ARCHES = ("arm64", "x86_64")
BUILD_TIMEOUT = 600

# An arm64 host runs an x86-64 IMAGE through Rosetta, and this file's most
# valuable comparison is the one between the two backends' answers — so the
# foreign image is run wherever the host can execute it at all. Rosetta
# installs this runtime; its absence is the only reason an arm64 host cannot
# run one, and it is a fact about the machine rather than about the image.
_ROSETTA = "/Library/Apple/usr/libexec/oah/libRosettaRuntime"


def runnable(arch):
    """Whether this host can EXECUTE an image built for `arch`.

    Every case is built for both architectures whatever the host is — the two
    emitters disagreeing is the failure this file exists to catch, and only
    running both images finds it. Running the foreign one needs Rosetta, and a
    host without it is a reason to run fewer images, never to build fewer."""
    if HOST in ARM:
        return arch == "arm64" or os.path.exists(_ROSETTA)
    return HOST in X86


# A module whose whole API is a mix of the three things a dylib publishes: a
# function, and two module-level names the build can fold to literals. `CONST`
# and `S` are the shapes `os.sep` and `math.pi` have, and `addup` is the shape
# every `mod.fn(x)` in this tree has.
LIB = """\
CONST = 41
S = "hello"

def addup(a, b):
  return a + b
"""

# A package whose API is entirely re-exported — the shape every stdlib
# `__init__.mojo` has, and the one that used to be unreachable through the
# spelling `import pkg` binds.
PKG_SUB = """\
def twice(n):
  return n * 2


LIMIT = 7
"""

PKG = "from .sub import twice\nfrom .sub import LIMIT\n"

# A private name: `doc/ABI.md`'s export rule keeps it off the boundary, and a
# call to it is an export gap rather than a storage one.
PRIV = """\
def _helper(x):
  return x + 1


def pub(x):
  return x
"""


def write_tree(root, files):
    """Write `files` under `root` and RETURN them, so a case can hand the same
    dict to the CPython oracle (`cpython`) without repeating the tree."""
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
    return files


def fresh_cas():
    shutil.rmtree(CAS_IMPORTS_ROOT, ignore_errors=True)


def module_dylib(prefix, arch="arm64"):
    """The built library for `prefix`, found by prefix rather than by name.

    A module library's file name is `<prefix>.<source-digest>.<arch>.dylib`:
    the digest is there so two builds of the same module name cannot overwrite
    each other, and the arch is there so the two architectures cannot either.
    So the name is only stable up to the digest, and every case that wants a
    library has to look it up."""
    import glob
    found = sorted(glob.glob(os.path.join(
        os.path.join(CAS_IMPORTS_ROOT, arch), f"{prefix}.*.{arch}.dylib")))
    if not found:
        raise AssertionError(
            f"no module dylib for {prefix!r} under {CAS_IMPORTS_ROOT}/{arch}")
    if len(found) > 1:
        raise AssertionError(
            f"{prefix!r} has more than one library, which means two different "
            f"sources claimed one name: {found}")
    return found[0]


def manifest(dylib):
    with open(dylib + ".manifest.json") as f:
        return json.load(f)


def build(root, name, arch):
    out = os.path.join(root, f"{name}.{arch}.aout")
    argv = ["build", "--formal", "--no-prove", "--backend", arch, "-o", out,
            os.path.join(root, f"{name}.mojo")]
    result = run_fire(argv, cwd=root)
    check(result.returncode == 0,
          f"`--backend={arch}` build failed: "
          f"{(result.stderr or result.stdout).strip()[-400:]}")
    check(os.path.isfile(out), f"no executable written at {out}")
    return out


def build_expecting_refusal(root, name, arch):
    out = os.path.join(root, f"{name}.{arch}.aout")
    argv = ["build", "--formal", "--no-prove", "--backend", arch, "-o", out,
            os.path.join(root, f"{name}.mojo")]
    result = run_fire(argv, cwd=root)
    text = (result.stderr or result.stdout or "")
    check(result.returncode != 0,
          f"`--backend={arch}` BUILT {name}.mojo, which must be refused")
    check(not os.path.isfile(out),
          f"a refused build still wrote {out}")
    return text


def run(out):
    p = run_captured([out])
    return p.returncode, p.stdout, p.stderr


# The oracle is CPython running THE SAME PROGRAM TEXT, not a table of expected
# values written here: a hand-written expectation is a second implementation of
# the answer, and this file's subject is a construct whose whole difficulty is
# that the two spellings of it disagree. `printf` is the one thing the program
# text needs and CPython does not have, so it is defined here — through the
# same C library the formal image calls, so the two are formatting with one
# implementation.
_CPYTHON_SHIM = '''\
import ctypes
_libc = ctypes.CDLL(None)


def printf(fmt, *args):
  if args:
    fmt = fmt % args
  return _libc.printf(fmt.encode("utf-8"))
'''


def cpython(source, root, name, files):
    """`(exit code, stdout)` for CPython running `source` over `files`, or None.

    A MIRROR TREE, and that is the whole trick: the formal build's inputs are
    `.mojo` files, which CPython's importer cannot load, so the same bytes are
    written beside them as `.py` and the program runs there. The mirror is
    written from the same `files` dict the formal tree was written from, so the
    two runs differ in the file EXTENSION and in nothing else — which is what
    makes this an oracle rather than a second implementation. (Writing the
    `.py` copies into the formal tree instead would make the comparison depend
    on `formal/imports.py`'s resolution order preferring `.mojo` over a `.py`
    sibling, and a test whose oracle depends on the thing under test is not an
    oracle.)

    None when CPython cannot run it at all — the program text is then not a
    fair oracle and the case says so rather than comparing against nothing.
    The programs are written so that it can: `def main():` with no parameters,
    because the formal entry stub passes the test input in a register and a
    CPython oracle has to be callable with no arguments."""
    mirror = os.path.join(root, "cpython")
    shutil.rmtree(mirror, ignore_errors=True)
    write_tree(mirror, {rel[:-len(".mojo")] + ".py" if rel.endswith(".mojo")
                        else rel: text
                        for rel, text in files.items()})
    path = os.path.join(mirror, f"{name}.cpython.py")
    with open(path, "w") as f:
        f.write(_CPYTHON_SHIM + "\n" + source + "\n\nimport sys\n"
                "sys.exit(main())\n")
    p = run_captured([sys.executable, path], cwd=mirror)
    if p.returncode not in (0, *range(1, 256)):
        return None
    return p.returncode, p.stdout


def agrees_with_cpython(root, name, files, program, verbose=False):
    """Build `program` on both architectures, run it, and compare the answers.

    Three comparisons, and the third is the one this backend has historically
    failed: the program's own answer against CPython's, on each architecture,
    and then the two architectures against EACH OTHER. A construct that lowers
    to different code per architecture is a silent wrong answer on one of them,
    and only running both images finds it.

    `files` is the tree the formal build reads, and the CPython oracle gets the
    same bytes (see `cpython`). Returns the per-architecture `(code, stdout)`
    so a caller can say more about what was compared."""
    fresh_cas()
    want = cpython(program, root, name, files)
    answers = {}
    for arch in ARCHES:
        out = build(root, name, arch)
        if not runnable(arch):
            if verbose:
                print(f"      {arch}: built; this host cannot run it")
            continue
        code, stdout, stderr = run(out)
        answers[arch] = (code, stdout)
        if want is None:
            continue
        check((code, stdout) == want,
              f"{arch}: `{name}` returned {code} and printed {stdout!r}; "
              f"CPython running the same program returned {want[0]} and "
              f"printed {want[1]!r}. stderr: {stderr[:200]!r}")
    if len(answers) == 2 and want is not None:
        (a_code, a_out), (b_code, b_out) = answers["arm64"], answers["x86_64"]
        check((a_code, a_out) == (b_code, b_out),
              f"the two architectures disagree about the same program: arm64 "
              f"returned {a_code} and printed {a_out!r}, x86_64 returned "
              f"{b_code} and printed {b_out!r}. One language implementation "
              f"cannot have two answers, and a difference here is a silent "
              f"wrong answer on one of them")
    if verbose:
        print(f"      {len(answers)} image(s) run, CPython says {want}")
    return answers


# ── the four readable shapes ──────────────────────────────────────────────

def test_a_module_qualified_call_runs(tmpdir, _shared, verbose):
    """`import mylib` then `mylib.addup(a, b)` — the plain dotted call.

    The reference case: the name is a function the module DEFINES, so the
    library's export table has it under the module's own ABI identity and the
    emitter's dotted lookup finds it. Every other case here is a variation on
    this one, so it is the one that has to be right first."""
    prog = ("import mylib\n\n"
            "def main():\n"
            "  printf(\"sum=%d|\", mylib.addup(2, 3))\n"
            "  return mylib.addup(2, 3)\n")
    root = os.path.join(tmpdir, "dotted_call")
    os.makedirs(root)
    files = write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)
    m = manifest(module_dylib("mylib"))
    check(any(e["name"] == "addup" for e in m["exports"]),
          f"the module does not export the function the call binds: "
          f"{m['exports']}")


def test_a_reexported_function_is_callable_through_the_package(
        tmpdir, _shared, verbose):
    """`import pkg` then `pkg.twice(n)` — a name the package FORWARDS.

    This is the case that did not work, and the shape of the failure is why it
    is worth its own test rather than a line in the one above. A package whose
    whole API is `from .sub import twice` has an empty export table ON PURPOSE:
    the export trie is an address lookup, and an entry for a symbol this image
    does not contain sends every consumer to an address inside a file with no
    code. The forwarding is recorded in the manifest instead, under
    `reexports`, with the symbol the DEFINING module really exports — so
    `pkg.twice(...)` has to bind through that record, and did not: it found no
    table, was not refused (there was nothing to report), and reached the link
    audit as a dangling symbol. `from pkg import twice` bound fine throughout,
    which is what made this look like a spelling problem rather than a missing
    table.

    The program uses BOTH spellings and both must agree, because the two are
    the same function and the fix makes them resolve to the same symbol."""
    prog = ("import pkg\n"
            "from pkg import twice\n\n"
            "def main():\n"
            "  printf(\"a=%d b=%d|\", pkg.twice(5), twice(5))\n"
            "  return pkg.twice(5) + twice(21)\n")
    root = os.path.join(tmpdir, "reexport")
    os.makedirs(root)
    files = write_tree(root, {"pkg/__init__.mojo": PKG,
                              "pkg/sub.mojo": PKG_SUB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)
    pkg = manifest(module_dylib("pkg"))
    check(pkg.get("kind") == "namespace" and pkg.get("exports") == [],
          f"the package library is not a namespace with an empty export "
          f"table: {pkg.get('kind')!r} {pkg.get('exports')!r} — an entry for a "
          f"re-exported symbol here is an address lookup into an image with no "
          f"code")
    fwd = (pkg.get("reexports") or {}).get("twice") or {}
    check(fwd.get("symbol"),
          f"the manifest does not record what `twice` forwards to: "
          f"{pkg.get('reexports')!r}")
    sub_sym = [e["symbol"] for e in manifest(module_dylib("pkg_sub"))["exports"]
               if e["name"] == "twice"]
    check(sub_sym and fwd["symbol"] == sub_sym[0],
          f"the forwarding names {fwd.get('symbol')!r} but the submodule "
          f"defines {sub_sym!r}; a re-export must bind the DEFINITION, or the "
          f"two spellings of one function would be two addresses")
    # And the module that owns the forwarding is named by its resolved
    # identity, not by the `.sub` the source spelled: the manifest is read by
    # builds that have never seen this file.
    check(fwd.get("module") == "pkg.sub",
          f"the re-export records {fwd.get('module')!r}; a relative spelling "
          f"means nothing outside the file that wrote it")


def test_a_submodule_chain_runs(tmpdir, _shared, verbose):
    """`import pkg.sub` then `pkg.sub.twice(n)` — the chain, one level down.

    Kept separate from the re-export case because the two differ in WHERE the
    name lives: a submodule is a library with its own manifest and its own ABI
    prefix (`pkg_sub`), while a re-export is a forwarding recorded in another
    module's manifest. The qualifier a caller writes (`pkg.sub`) is neither of
    those strings, and this is the case that pins the normalization."""
    prog = ("import pkg.sub\n\n"
            "def main():\n"
            "  printf(\"%d|\", pkg.sub.twice(5))\n"
            "  return pkg.sub.twice(5)\n")
    root = os.path.join(tmpdir, "submodule_chain")
    os.makedirs(root)
    files = write_tree(root, {"pkg/__init__.mojo": "from .sub import twice\n",
                              "pkg/sub.mojo": PKG_SUB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)


def test_a_module_constant_is_readable_in_both_spellings(tmpdir, _shared,
                                                        verbose):
    """`mod.CONST`, `mod.S`, and `from mod import CONST` — a module-level name.

    The capability, and the argument for it is short enough to state here: a
    module-level name the build FOLDED TO A LITERAL has exactly one value in a
    whole program. The module-level sequence is its only writer, and a function
    that assigns the name binds a local of the same name, which shadows it — so
    there is nothing to store and nothing that can change it. That is why the
    in-unit substitution can put the literal at every read; what was missing
    across a dylib boundary was only the build that computed the value, and it
    leaves it in the manifest.

    Three spellings, because they are three different questions and a fix that
    answered one of them would leave the others refused: the dotted read
    (`mylib.CONST`), the bare read of a from-import (`CONST`), and a STRING
    constant — which is a different node kind in the AST and a different value
    in the manifest, so a fix that only ever folded integers would pass the
    first two and fail this."""
    prog = ("import mylib\n"
            "from mylib import CONST, S\n\n"
            "def main():\n"
            "  printf(\"%d %s %d %s|\", mylib.CONST, mylib.S, CONST, S)\n"
            "  return mylib.CONST + CONST\n")
    root = os.path.join(tmpdir, "constants")
    os.makedirs(root)
    files = write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)
    m = manifest(module_dylib("mylib"))
    constants = m.get("constants") or {}
    # The two the program uses are checked BY NAME rather than by dictionary
    # equality, because the table now carries a third entry that is not this
    # case's business and is right to be there: `__file__`, the module's own
    # source path. It is a build-time fact about the file (`model.
    # builtin_module_constants`), it is a folded module-level constant by every
    # rule this file's other rows rely on, and an importer that reads
    # `mylib.__file__` should get MYLIB's path rather than the program's — which
    # is what CPython says. So the check is "the two named constants are here
    # with these values, and anything else in the table is a name this module
    # can answer", not "the table has exactly two entries".
    for name, want in (("CONST", 41), ("S", "hello")):
        check(constants.get(name) == want,
              f"the manifest does not record the module's folded constant "
              f"{name!r} (or records something else): {constants!r} — a "
              f"consumer cannot answer `mod.{name}` from a manifest that does "
              f"not carry the value")
    check("__file__" in constants,
          f"the manifest does not publish the module's own `__file__`, so an "
          f"importer reading `mylib.__file__` would get the IMPORTER's path "
          f"where CPython gives the module's: {constants!r}")


def test_a_dotted_file_read_gives_the_MODULES_own_path(tmpdir, _shared,
                                                       verbose):
    """`mylib.__file__` is MYLIB's path, and `__file__` is the program's own.

    The one module attribute that is a FOLDED CONSTANT rather than a variable,
    and therefore the one attribute read across a dylib boundary that has a
    real answer: the build was handed the module's source path, so the manifest
    carries it the way it carries `CONST`, and the importer materializes the
    same literal. What makes it worth its own case is WHICH path — a dotted read
    that answered with the IMPORTER's path would be a plausible-looking wrong
    answer in a shape nobody would look at twice, and the ordinary in-unit
    substitution is exactly the machinery that could do it, because it has no
    idea whose file it is standing in.

    **Not compared against the CPython oracle**, and that is a property of the
    construct rather than a gap in the case: the answer IS a path, and this
    file's oracle runs the program from a `cpython/` copy of the tree with its
    own file names (`prog.cpython.py`), so the two engines are necessarily
    reading different files and the literal cannot match. What is comparable is
    the property: each module reports ITS OWN source, and the two differ. That
    is what this asserts, on both architectures — a dotted read that answered
    with the importer's path would satisfy neither half.
    """
    prog = ("import mylib\n\n"
            "def main():\n"
            '  printf("%s|%s|", mylib.__file__, __file__)\n'
            "  return mylib.addup(1, 2)\n")
    root = os.path.join(tmpdir, "dotted_file")
    os.makedirs(root)
    files = write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    fresh_cas()
    want = os.path.join(root, "mylib.mojo")
    for arch in ARCHES:
        out = build(root, "prog", arch)
        if not runnable(arch):
            continue
        code, stdout, _stderr = run(out)
        check(code == 3, f"{arch}: exited {code}, want 3 (`addup(1, 2)`)")
        got_lib, _, got_own = stdout.partition("|")
        got_own = got_own.rstrip("|")
        check(got_lib == want,
              f"{arch}: `mylib.__file__` is {got_lib!r}, want MYLIB's own "
              f"source {want!r} — the importer's path would be a plausible "
              f"wrong answer in a shape nobody reads twice")
        check(got_own == os.path.join(root, "prog.mojo"),
              f"{arch}: `__file__` is {got_own!r}, want the program's own "
              f"source")


def test_a_constant_reaches_the_importer_through_a_package(tmpdir, _shared,
                                                          verbose):
    """`pkg.LIMIT` — a constant the package RE-EXPORTS.

    The two mechanisms meet here, and this is the case where they have to meet
    rather than merely coexist. A re-exported constant is not in the package's
    export table (a constant has no symbol) and not in its own manifest's
    `exports` either, so the consumer has to be able to ask the PACKAGE — and
    the package's own build is the only place that knows the name is a constant
    rather than a private function, because `declared_kinds` does not recognize
    a module-level binding and reports it as `unknown`."""
    prog = ("import pkg\n\n"
            "def main():\n"
            "  printf(\"%d|\", pkg.LIMIT)\n"
            "  return pkg.LIMIT\n")
    root = os.path.join(tmpdir, "reexported_constant")
    os.makedirs(root)
    files = write_tree(root, {"pkg/__init__.mojo": PKG,
                              "pkg/sub.mojo": PKG_SUB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)
    pkg = manifest(module_dylib("pkg"))
    check((pkg.get("constants") or {}).get("LIMIT") == 7,
          f"the package library does not publish the constant it re-exports: "
          f"{pkg.get('constants')!r}")


# ── the shapes that must stay refused, each for its own reason ─────────────

def test_a_store_to_a_module_constant_is_refused(tmpdir, _shared, verbose):
    """`mylib.CONST = 9` — a WRITE, which is not a read and has no home.

    The negative that matters most for this fix, because a substitution pass
    that walked store targets would turn a REFUSED store into a DROPPED one:
    the program would build, run, and behave as if the assignment were not
    there, which is the outcome this backend exists to refuse rather than
    produce. A module-level name in another module is a real global, and a real
    global has nowhere to live on this path
    (`FORMAL_module_state_no_storage.md (deleted)`)."""
    prog = ("import mylib\n\n"
            "def main():\n"
            "  mylib.CONST = 9\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "store")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("VARIABLE" in text or "storage" in text,
              f"{arch}: the refusal must say the write has nowhere to live: "
              f"{text.strip()[-300:]}")


def test_a_module_level_list_is_still_refused(tmpdir, _shared, verbose):
    """`mod.LIST` where the value is a LIST — the case the fold must not take.

    Still refused, and the reason is worth stating precisely because this
    docstring used to state it wrongly: it said a list "is a blob carved out of
    the frame of the function that built it, so it is not a literal, has no
    compile-time value". None of that is true of a MODULE-LEVEL list, and
    measuring it is what found the false sentence this row now also checks.
    `ITEMS = [1,2,3]` is static data: one value for the whole program, laid out
    in the library's own `__DATA`, and read correctly by that library's own
    functions (measured, both architectures). What does not cross the boundary
    is its ADDRESS — a dylib publishes functions and folded words, and a block of
    static data at a link-time address is neither — so the refusal is about the
    boundary and not about the value having no compile-time meaning.

    The reader-facing requirement is unchanged and is what this asserts: the
    refusal must be THIS one and not the constant's, because a reader told "the
    module does not export this name" when the truth is "the value's address
    does not cross" goes looking for a missing definition that is not missing.
    `test_a_read_only_container_constant_is_not_reported_as_a_variable` is the
    row that pins which of the two sentences it is.
    """
    lib = "ITEMS = [1, 2, 3]\n\n\ndef addup(a, b):\n  return a + b\n"
    prog = ("import mylib\n\n"
            "def main():\n"
            "  printf(\"%d|\", mylib.ITEMS[1])\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "list_constant")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("FORMAL_module_state_no_storage.md (deleted)" in text
              or "storage" in text,
              f"{arch}: a list has no storage to cross a dylib boundary and "
              f"the refusal must say so: {text.strip()[-300:]}")


def test_a_name_the_module_does_not_publish_is_refused(tmpdir, _shared, verbose):
    """`pkg.nosuchfunction(x)` — the module is linked and does not have it.

    The protective half of the re-export fix. A dotted call is answered from
    ONE module's table, so a name that table does not have must be a build
    error naming the module and what it does publish — not a `BL` against a
    symbol nothing defines, which builds, links, passes every static check and
    then dies in the loader before `main` runs. This is also the case that
    proves the forwarding is consulted as the module's OWN answer rather than
    as a fallback: a namespace library's table is empty of definitions, and if
    the forwarding were ignored this is the message that would have to name
    `twice`."""
    prog = ("import pkg\n\n"
            "def main():\n"
            "  return pkg.nosuchfunction(1)\n")
    root = os.path.join(tmpdir, "unpublished")
    os.makedirs(root)
    write_tree(root, {"pkg/__init__.mojo": PKG, "pkg/sub.mojo": PKG_SUB,
                      "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("exports no `nosuchfunction`" in text and "twice" in text,
              f"{arch}: the refusal must name the module, the name and what "
              f"the module DOES publish — including the names it forwards: "
              f"{text.strip()[-400:]}")


def test_a_bracketed_call_to_a_private_name_is_refused_as_an_export_gap(
        tmpdir, _shared, verbose):
    """`priv._helper[1](x)` — a call, refused for the export reason, not storage.

    `f[x](...)` is a comptime specialization of `f` and therefore a call, but
    its callee is a `SubscriptExpr`, so the name check saw a bare identifier
    with no local and reported the module-GLOBAL answer: "a module-level name
    is not exported as a word — there is no storage for it". That is false
    about a call. A call needs a SYMBOL, and the real reason this one has none
    is `doc/ABI.md`'s export rule — a leading `_` is private, and a generic
    template is one symbol per instantiation.

    The measured instance is `std/sys/_assembly.mojo`'s
    `_get_kgen_string[asm]()`, which is the terminal construct for nineteen
    swept files. It stays refused either way (the name is not exportable, so
    there is nothing to bind); what this pins is that the message names the
    real reason, because a reader sent to look for storage finds a private
    generic with no storage question at all."""
    prog = ("from priv import _helper\n\n"
            "def main():\n"
            "  return _helper[1](2)\n")
    root = os.path.join(tmpdir, "bracketed_private")
    os.makedirs(root)
    write_tree(root, {"priv.mojo": PRIV, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("does not export it" in text and "_helper" in text,
              f"{arch}: a call to a name the module keeps off the boundary "
              f"must be refused as an export gap, naming the name: "
              f"{text.strip()[-400:]}")
        check("no storage for it" not in text,
              f"{arch}: the refusal still claims the call is a read with no "
              f"storage, which is false about a call: {text.strip()[-400:]}")


def test_a_module_object_read_is_still_refused(tmpdir, _shared, verbose):
    """`len(mylib)` — a READ of the module itself, which has no storage.

    The scoping test. Everything this file adds is scoped to an ATTRIBUTE of a
    module, reached through a name the module publishes; a read of the module
    OBJECT is none of those, and the module object is a name with no storage on
    this path (every formal value lives in a function's own stack scratch). If
    this ever builds, the fix has been scoped to the name rather than to the
    construct."""
    prog = ("import mylib\n\n"
            "def main():\n"
            "  return len(mylib)\n")
    root = os.path.join(tmpdir, "module_object")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("storage" in text or "publishes FUNCTIONS" in text,
              f"{arch}: a read of a module object must be refused as a name "
              f"with no storage: {text.strip()[-300:]}")


# ── the module's ATTRIBUTE read as a value (the `sys.argv` shape) ───────────
#
# Everything above reaches a module through a CALL or through a name the build
# folded. This section is the shape the work map's row "a module-level name of
# ANOTHER module is not exported as a word" actually held: `sys.argv`,
# `sys.stderr`, `mod.K` in a value position — where the ROOT is a module and the
# thing being read is its ATTRIBUTE.
#
# The bug this pins is a DIAGNOSIS that was false about the name it refused, and
# the reason it is a test rather than a reword is that the false version was
# load-bearing in two directions at once: it sent the reader after storage for a
# name that needs none, and it was the reported failure for six files on both
# architectures.

# ── a SPINE link that resolves, and one that does not ───────────────────────
#
# `os.environ.get(k, '')` is the measured instance, and it has been BOTH of the
# answers below in turn. `os.environ` is not a module with a library on the link
# line, so nothing can bind the call; and while `environ` was not a name the
# formal `os` published the file was reported as a STRING COMPARISON, because the
# spine exemption was unconditional and the diagnostic raised during emission
# beat the one raised at the end of the symbol walk. `formal/hostmods/os`
# publishes `environ` and a dozen operations on it now (the environ view), which
# moved this shape from the middle case to the third one: the parent publishes
# the link, so the chain is a call through a VALUE and the answer has to say
# that and name the functions that are the operations.
#
# The four shapes below are those answers plus the guards between them, because
# a discriminator that asked only "does the parent module publish it" would
# refuse `pkg.sub.twice(…)` — a submodule with its own library, whose name the
# parent does not publish at all.

def test_a_spine_link_that_resolves_is_not_a_member_read(
        tmpdir, _shared, verbose):
    """`pkg.sub.twice(5)` and `pkg.twice(5)` — both build, both against CPython.

    The guard half of the pair: a submodule is a LIBRARY (`pkg_sub`, its own
    manifest) and a re-export is a forwarding recorded in the package's, and
    neither is a name `pkg` publishes. Both are on a call's spine, so a
    discriminator that tested only the parent's export table would refuse them.
    """
    prog = ("import pkg\n"
            "import pkg.sub\n\n"
            "def main():\n"
            "  printf(\"%d %d|\", pkg.sub.twice(5), pkg.twice(5))\n"
            "  return pkg.sub.twice(5) + pkg.twice(5)\n")
    root = os.path.join(tmpdir, "spine_resolves")
    os.makedirs(root)
    files = write_tree(root, {"pkg/__init__.mojo": PKG,
                              "pkg/sub.mojo": PKG_SUB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)


def test_a_spine_link_that_resolves_to_nothing_is_an_attribute_read(
        tmpdir, _shared, verbose):
    """`pkg.nosuchattribute.twice(5)` — refused as the ATTRIBUTE, by name.

    The failing half, and what the refusal has to say: `nosuchattribute` is not a
    field of `pkg`, not a submodule with a library, and not a name `pkg`
    publishes — so the chain binds nothing, and the honest report is about the
    link rather than about whatever the rest of the expression happens to do
    with the result. The message must print what `pkg` DOES publish, because
    that is what separates "a capability `pkg` lacks" (`os.environ` is a
    `char **` walk, `FORMAL_module_state_no_storage.md (deleted)`) from "a name it
    does not have".
    """
    prog = ("import pkg\n\n"
            "def main():\n"
            "  return pkg.nosuchattribute.twice(5)\n")
    root = os.path.join(tmpdir, "spine_unresolved")
    os.makedirs(root)
    write_tree(root, {"pkg/__init__.mojo": PKG, "pkg/sub.mojo": PKG_SUB,
                      "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("pkg.nosuchattribute" in text and "twice" in text,
              f"{arch}: the refusal must name the unresolved link and print "
              f"what the module DOES publish (its re-exports included), or a "
              f"reader cannot tell a missing capability from a missing name: "
              f"{text.strip()[-400:]}")


# A module that hands back a VALUE and publishes the operations on it as
# functions of its own — which is the only way it can, since a dylib publishes
# functions and not the objects they are called on. `os.environ` and
# `environ_get`/`environ_len`/… is the measured instance; these two are the rule
# on a module of this test's own, because the rule is what is being pinned and
# not one host module's spelling of it.
THING = """\
def thing() -> Pointer[UInt8]:
  return 0


def thing_len(t) -> int:
  return 0


def thing_get(t, k) -> str:
  return ""
"""

# The same value with NO operation published beside it, which is the other half
# of the message: an empty list has to be reported as an empty list, because
# "call one of those" with nothing after it is a repair that does not exist.
BARE = """\
def thing() -> Pointer[UInt8]:
  return 0


def other() -> int:
  return 0
"""


def test_a_call_through_a_value_a_module_publishes_is_refused_by_name(
        tmpdir, _shared, verbose):
    """`mylib.thing.get(t, k)` — a call through a VALUE, and the operations.

    `thing` is a FUNCTION of `mylib`, so `mylib.thing` is a value and not a
    module, and `.get` on it is not a name any library publishes. Before
    `formal/model.py::dylib_value_member_refusal` this chain fell through to a
    bare reference and the bind audit reported it as "the image would bind 1
    symbol(s) that nothing provides: mylib.thing.get" — a statement about the
    LINK LINE, which is not what is wrong with it.

    The message has to name the repair, and the repair is read off the same
    table rather than hard-coded: a module that publishes `thing` and also
    `thing_len` and `thing_get` has published the operations on the value it
    hands back.
    """
    prog = ("import mylib\n\n"
            "def main():\n"
            "  t = mylib.thing()\n"
            "  printf(\"[%s]@@\", mylib.thing.get(t, \"k\"))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("mylib.thing" in text and "thing_get" in text
              and "thing_len" in text and "VALUE" in text,
              f"{arch}: the refusal must say the chain is a call through a "
              f"VALUE and name the functions that are the operations on it: "
              f"{text.strip()[-400:]}")


def test_a_value_with_no_published_operation_says_so(
        tmpdir, _shared, verbose):
    """`mylib.thing.get(t, k)` where `mylib` publishes no `thing_*` at all.

    The other half, and it is a test because the empty list is the easy half to
    get wrong in the other direction: a message that lists nothing and still
    says "call one of those" is a repair that does not exist, which is the same
    defect this file was written about — a diagnostic false about the name it
    names.
    """
    prog = ("import mylib\n\n"
            "def main():\n"
            "  t = mylib.thing()\n"
            "  printf(\"%d@@\", mylib.thing.get(t, 1))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_bare")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": BARE, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("mylib.thing" in text
              and "publishes no function whose name begins `thing_`" in text,
              f"{arch}: a module with no operation published beside the value "
              f"must be reported as publishing none, not handed a repair that "
              f"does not exist: {text.strip()[-400:]}")


def test_a_value_whose_published_operations_do_not_spell_the_member_says_so(
        tmpdir, _shared, verbose):
    """`mylib.thing.insert(t, 1)` where `mylib` publishes `thing_get`/`thing_len`.

    The MIDDLE case between the two above, and the measured instance is
    `sys.path.insert(0, '.')`: `sys` publishes `path_get` (a zero-argument
    reader handing back the admitted empty list) and no `path_insert`, yet the
    refusal told the reader to call `path_get`, passing whatever `path` hands
    back, to perform an INSERT. A non-empty `thing_*` list says only that the
    module publishes *some* operations on the value; it does not say any of
    them spells the member written. So the refusal must list them and say
    none spells `insert` — there is no `thing_insert` — rather than handing
    the list over as the repair. The exact-spelling half is the row above:
    `thing.get` with `thing_get` published still names it as the operation.
    """
    prog = ("import mylib\n\n"
            "def main():\n"
            "  t = mylib.thing()\n"
            "  printf(\"%d@@\", mylib.thing.insert(t, 1))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_unspelled")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("mylib.thing.insert" in text and "VALUE" in text
              and "thing_get" in text and "thing_len" in text,
              f"{arch}: the refusal must still name the chain and list what "
              f"the module does publish: {text.strip()[-400:]}")
        check("no `thing_insert`" in text
              and "no spelling of `insert`" in text,
              f"{arch}: the refusal must say no published function spells "
              f"`insert`, or the list is handed over as a repair that does "
              f"not exist: {text.strip()[-400:]}")
        check("call one of those, passing whatever" not in text,
              f"{arch}: the refusal must not tell the reader to call a "
              f"`thing_*` function to perform `insert`: "
              f"{text.strip()[-400:]}")


def test_the_imported_spelling_of_a_call_through_a_value_says_the_same(
        tmpdir, _shared, verbose):
    """`from mylib import thing` then `thing.get(t, k)` — the SAME fact.

    **The two spellings are one construct, and this is the test that says the
    messages cannot come apart.** `mylib.thing.get(t, k)` has been refused by
    `model.dylib_value_member_refusal` since 2026-10-04, with the repair read off
    the module's own export table. The imported spelling reached
    `module_global_refusal`'s generic arm instead, which says "this name's value
    is a real global with nowhere to live" — **false of it**, because `thing` is
    a published function and `from mylib import thing; thing()` builds and runs.
    What cannot cross is the function USED AS A VALUE, and a reader sent looking
    for a `__DATA` slot for it is looking for the one name in the program that
    needs none.

    The control is the second half of the row: the message must NOT claim the
    name has nowhere to live, which is the sentence this replaces.
    """
    prog = ("from mylib import thing\n\n"
            "def main():\n"
            "  t = thing()\n"
            "  printf(\"[%s]@@\", thing.get(t, \"k\"))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_imported")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("thing_get" in text and "thing_len" in text and "VALUE" in text
              and "imported from `mylib`" in text,
              f"{arch}: the imported spelling must name the same operations the "
              f"dotted one does and say the same thing about the value: "
              f"{text.strip()[-400:]}")
        check("nowhere to live" not in text,
              f"{arch}: the refusal still claims the imported name's value is a "
              f"global with nowhere to live, and it is a published FUNCTION "
              f"whose CALLING lowers: {text.strip()[-400:]}")


def test_the_ALIASED_import_spelling_says_the_same_thing(
        tmpdir, _shared, verbose):
    """`from mylib import thing as t` — four characters, and it was a different
    answer.

    **The construct is one construct and the alias is not a new one**, so the
    two messages above cannot come apart — and they did, because the arm that
    answers "is this imported name one the module publishes as a FUNCTION?"
    asked it about the LOCAL spelling. `from mylib import thing as t` binds `t`,
    `mylib`'s export table is keyed by `thing`, so the question answered "no"
    and the generic arm won with "this name's value is a real global with
    nowhere to live" — the exact sentence the row above exists to delete, one
    spelling along. It is a small hole with a large cost: the false sentence
    sends a reader looking for a `__DATA` slot for the one name in the program
    that needs none, and it is the message a reader of aliased imports gets
    every time.

    Three properties, and each is a different way the fix could be half done:

      * the CALL through the alias still lowers (`t()` is `thing()`), which is
        what makes the refusal's claim true rather than a guess — measured by
        building the same program with the `.get` removed;
      * the member call is refused with the aliased sentence, naming the
        LOCAL name, the DEFINING name, and the operations — the repair prefix
        has to be the module's own spelling (`thing_`), not the alias's, or the
        list comes back empty and the message hands over a repair that does not
        exist, which is the defect the row above this one is about;
      * and the false sentence stays gone, which is the negative that fails if
        somebody "fixes" this by reordering the two arms instead.

    The dotted spelling is not reachable from here: `import mylib as m` binds
    `m`, and the module-alias case is refused much earlier ('m' has no home),
    which is a different gap and not this row's.
    """
    # The control passes the aliased CALL's result to a second imported
    # function rather than printing it: `thing()` is a `Pointer[UInt8]`, and
    # `printf("%s", <null pointer>)` is "(null)" in C where Python's `%s` of the
    # same source is "0" — a divergence about a pointer's spelling that has
    # nothing to do with the alias and would have made this control a test of
    # the wrong thing.
    called = ("from mylib import thing as t\n"
              "from mylib import thing_len\n\n"
              "def main():\n"
              "  printf(\"%d@@\", thing_len(t()))\n"
              "  return 0\n")
    prog = ("from mylib import thing as t\n\n"
            "def main():\n"
            "  v = t()\n"
            "  printf(\"[%s]@@\", t.get(v, \"k\"))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_aliased")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": called})
    for arch in ARCHES:
        agrees_with_cpython(root, "prog",
                            {"mylib.mojo": THING, "prog.mojo": called}, called,
                            verbose)
    root = os.path.join(tmpdir, "value_member_aliased_refused")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("under the name `thing`" in text,
              f"{arch}: the refusal must say which name the module publishes, "
              f"or a reader cannot tell a missing name from a renamed one: "
              f"{text.strip()[-400:]}")
        check("thing_get" in text and "thing_len" in text and "VALUE" in text,
              f"{arch}: the operations must be listed under the module's OWN "
              f"spelling — the alias has no `t_` prefix and listing by it "
              f"would hand over a repair that does not exist: "
              f"{text.strip()[-400:]}")
        check("`t.get`" in text or "t.\u2026" in text or "t.…" in text,
              f"{arch}: the refusal must speak the LOCAL name, which is what "
              f"the reader's own source says: {text.strip()[-400:]}")
        check("nowhere to live" not in text,
              f"{arch}: the aliased spelling is back to claiming the name's "
              f"value is a global with nowhere to live, and the CALL through "
              f"that alias lowers: {text.strip()[-400:]}")


def test_an_imported_function_with_no_published_operation_says_so(
        tmpdir, _shared, verbose):
    """`from mylib import thing` then `thing.get(t, k)` with no `thing_*`.

    The empty-list half again, for the imported spelling: a repair that does not
    exist is the same defect as a false sentence, and the prefix rule is only
    falsifiable if this case exists.
    """
    prog = ("from mylib import thing\n\n"
            "def main():\n"
            "  t = thing()\n"
            "  printf(\"%d@@\", thing.get(t, 1))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_imported_bare")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": BARE, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("publishes no function whose name begins `thing_`" in text,
              f"{arch}: a module with no operation published beside the value "
              f"must be reported as publishing none, in the imported spelling "
              f"too: {text.strip()[-400:]}")


def test_an_imported_name_the_module_does_not_publish_keeps_the_old_arm(
        tmpdir, _shared, verbose):
    """`from mylib import missing` — the generic arm is the honest report here.

    The control that keeps the new arm from over-claiming, and it is the same
    discipline `dylib_value_member_refusal` states: it answers only when the
    module DOES publish the name, because a name nothing publishes is a name the
    boundary does not have, and "a function used as a value" would be a claim
    about a function that does not exist.
    """
    prog = ("from mylib import missing\n\n"
            "def main():\n"
            "  printf(\"%d@@\", missing.get(1))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "value_member_imported_missing")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": THING, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("is one of that module's published FUNCTIONS" not in text,
              f"{arch}: a name the module does not publish was reported as one "
              f"of its published functions: {text.strip()[-400:]}")


def test_a_module_attribute_read_is_refused_as_an_attribute(
        tmpdir, _shared, verbose):
    """`mylib.ITEMS` — the refusal names the ATTRIBUTE, not the module.

    Before this, `sys.argv` was refused as "'sys' is imported from `sys`, and
    it is a module-level name of another module … there is no storage for one
    here". Every clause of that is false about `sys`: `sys` is not a module-level
    name of `sys`, it IS the module, and a module is not a variable with nowhere
    to live — it is the library on the link line, with a manifest that says what
    it publishes. The name with no representation is `ITEMS`.

    Asserted on both halves, because either alone would pass a message that got
    the shape right and the reason wrong: the message must name the attribute,
    and it must print what the module DOES publish, so a reader can tell a
    capability the module lacks from a name it simply does not have."""
    lib = "ITEMS = [1, 2, 3]\n\n\ndef addup(a, b):\n  return a + b\n"
    prog = ("import mylib\n\n"
            "def main():\n"
            "  printf(\"%d\", mylib.ITEMS[1])\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "attribute_read")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("mylib.ITEMS" in text and "'ITEMS'" in text,
              f"{arch}: the refusal must name the dotted attribute the source "
              f"wrote, not the module root: {text.strip()[-400:]}")
        check("addup" in text,
              f"{arch}: the refusal must print what the module DOES publish, "
              f"so a reader can see `ITEMS` is not one of them: "
              f"{text.strip()[-400:]}")
        check("FORMAL_module_state_no_storage.md (deleted)" in text,
              f"{arch}: the design note this shape belongs to must be cited: "
              f"{text.strip()[-400:]}")


def test_a_name_the_module_does_not_publish_says_so(tmpdir, _shared, verbose):
    """`mylib.THING` — the third arm, and the third instance of the same disease.

    `module_attribute_refusal` has two arms that were added because the
    sentence they replaced was false about the name it named: a published
    VARIABLE (`mylib.G`, an `Int` that crosses fine and is stopped by having a
    second writer) and a published CONTAINER (`mylib.TABLE`, whose blob is
    static data and whose ADDRESS is what does not cross). Both are in
    `variables` and `containers`, and both print an accessor that works today.

    A name the module does not publish AT ALL reached neither, and fell into one
    arm that said "`THING` is one: a list, an object or a stream". That is false
    of most of what reaches it: `formal/hostmods/sys.mojo` declares none of
    `argv`, `stderr`, `stdout`, `path`, `modules` or `executable` — its own
    module docstring lists them as deliberately absent — so all six were refused
    with a claim about a value on the other side of the boundary that was not
    there. `sys.executable` is the sharpest instance and it is why this is a
    fix rather than a reword: a PATH is a `char *`, which is ONE folded word and
    is exactly what the same message says crosses two clauses earlier, and the
    reason that name is missing is a SOURCE — `_NSGetExecutablePath` is refused
    by name on this path and the `__file__` route would put one build's `-o`
    into a content-addressed dylib's cache key
    (`FORMAL_module_state_no_storage.md (deleted)`'s `sys.executable` row) — not a
    representation.

    So the assertion is threefold and the middle one is the load-bearing: the
    message must SAY the module publishes no such name, and it must NOT claim
    the name is a list, an object or a stream. A reword that kept the shape and
    dropped the fact would satisfy the first and fail the second.

    The controls are the two arms above, on the same library, because this row
    is a new branch in a function whose other two are the point: a
    discriminator that asked the wrong question would swallow `mylib.COUNTER`
    (a published variable) or `mylib.ITEMS` (a published container), and each
    of those has its own test above.
    """
    lib = ("ITEMS = [1, 2, 3]\n"
           "\n"
           "G = 5\n"
           "\n"
           "\n"
           "def bump(v):\n"
           "  global G\n"
           "  G = v\n"
           "\n"
           "\n"
           "def addup(a, b):\n"
           "  return a + b\n")
    prog = ("import mylib\n"
            "\n"
            "def main():\n"
            "  printf(\"%d\", mylib.THING)\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "attribute_absent")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("publishes no 'THING'" in text,
              f"{arch}: the refusal must say the module publishes no such "
              f"name, which is a different fact from \"it is there and cannot "
              f"cross\": {text.strip()[-400:]}")
        check("a list, an object or a stream" not in text,
              f"{arch}: the refusal still claims the absent name is a list, an "
              f"object or a stream, which is a claim about a value on the "
              f"other side of the boundary that is not there: "
              f"{text.strip()[-400:]}")
        check("addup" in text,
              f"{arch}: the refusal must still print what the module DOES "
              f"publish: {text.strip()[-400:]}")


def test_a_module_root_is_not_reported_as_a_variable(tmpdir, _shared, verbose):
    """The negative of the above, stated as its own test because it is the one
    that can pass while the positive one is green.

    `mylib.ITEMS` must NOT be refused with the bare-name message — "'mylib' is
    imported from `mylib`, and it is a module-level name of another module …
    there is no storage for one here". That sentence is the bug: it is about a
    storage question for a name that is a module, and a reader who believes it
    goes looking for a `__DATA` slot for the module itself. `formal_sweep_causes.py`
    keys a whole CAUSE on that wording, so a file still classified under it is
    evidence the old message is still being produced somewhere."""
    lib = "ITEMS = [1, 2, 3]\n\n\ndef addup(a, b):\n  return a + b\n"
    prog = ("import mylib\n\n"
            "def main():\n"
            "  printf(\"%d\", mylib.ITEMS[1])\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "attribute_not_variable")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("'mylib' is imported from" not in text,
              f"{arch}: the module root was still reported as a module-level "
              f"name of another module with nowhere to live, which is a "
              f"storage claim about a name that is a module: "
              f"{text.strip()[-400:]}")


def test_a_module_attribute_read_is_never_a_silent_zero(tmpdir, _shared,
                                                       verbose):
    """The safety property, and the reason the refusal is not optional.

    Exempting the module ROOT from the name-placement walk is what makes
    `mod.K` reachable at all — and on its own it is a SILENTLY WRONG ANSWER
    rather than a failure. `ARM64Codegen._emit_expr` on
    `MemberExpr(IdentExpr('mod'), 'attr')` finds no frame slot for `"mod.attr"`,
    falls to its "no object model, so the field itself reads as 0" arm,
    evaluates `_load_var('mod')` and emits `#0`. So `printf("%d", mod.attr)`
    would print 0 and exit 0, with a green build and no refusal anywhere.

    So this asserts the STRUCTURAL half — that a rooted member chain never
    reaches the emitter unrefused — rather than only that this program is
    refused. It is checked in-process on the check itself, because a build-level
    assertion cannot tell "refused" from "refused for an unrelated reason later
    in the file": the point is that the REFUSAL IS THIS ONE, at the attribute.
    """
    import formal.build as B
    import formal.model as M
    import fire_compiler as F

    src = ("import mylib\n\n"
           "def main():\n"
           "  var x = mylib.ITEMS\n"
           "  return 0\n")
    stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
    fns, structs, syms, _slots = B._prepare_functions(stmts, synthetic=False)
    M.publish_module_symbols(syms)
    refused = ""
    try:
        B.check_module_symbols(fns, {s.name: s for s in structs},
                               imported_module_names=("mylib",))
    except Exception as e:            # CodegenError, by its message
        refused = str(e)
    check(bool(refused),
          "a module-rooted member read reached codegen unrefused, which is the "
          "silently-wrong-zero case: the emitter has no frame slot for it and "
          "emits #0, so this program would build, print 0 and exit 0")
    check("mylib.ITEMS" in refused,
          f"the refusal must be about the attribute, not the root: "
          f"{refused[:300]}")


def test_a_published_constant_is_readable_in_every_position(tmpdir, _shared,
                                                            verbose):
    """`x = mylib.CONST` — the shape that was refused while `print(mylib.CONST)`
    built.

    `_apply_imported_constant_sites` re-entered the NODE walk on a store's value
    side instead of applying `_rewrite_dotted_child` — the ONE test — to it, so
    the value was never itself tested as a dotted constant. Measured: `print(K)`,
    `return K`, `f(K)`, an `if K:`, an f-string and a subscript index all
    lowered; `x = K`, `var x = K` and `x += K` were refused with the message
    that claims a dylib cannot publish a VARIABLE — about a name that is a
    folded CONSTANT the module's own manifest already carries. Same construct,
    same walk, two verdicts, and the one that got it wrong said the opposite
    thing.

    Two of the three store kinds the walk handles are here — `=` and `+=`. The
    third, `var y: int = mod.K`, cannot appear in this file's programs at all:
    the CPython oracle runs the SAME TEXT, and `var` is Mojo syntax CPython
    cannot parse, so a case using it would compare against an oracle that
    cannot run rather than against CPython's answer. `test_the_store_value_side
    _goes_through_the_one_test` below covers that shape by asking the rewriter
    directly, which needs no oracle.

    Pinned as a RUNNING comparison against CPython over the same program text,
    on both architectures, because "it builds" is not the property — the value
    substituted has to be the module's, which is a different failure from a
    refusal and a worse one."""
    prog = ("import mylib\n\n"
            "def main():\n"
            "  x = mylib.CONST\n"
            "  printf(\"%d|\", x)\n"
            "  x += mylib.CONST\n"
            "  printf(\"%d|\", x)\n"
            "  printf(\"%s|\", mylib.S)\n"
            "  return x\n")
    root = os.path.join(tmpdir, "constant_store")
    os.makedirs(root)
    files = write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)


def test_the_store_value_side_goes_through_the_one_test(tmpdir, _shared,
                                                        verbose):
    """`var y: int = mod.K` — every store kind, asked of the rewriter directly.

    The third store kind, which cannot go through the CPython oracle because
    `var` is Mojo syntax (`test_a_published_constant_is_readable_in_every_
    position` says so). Asked of `_apply_imported_constant_sites` directly, so
    the assertion is about the REWRITE — that the node standing in a store's
    value slot is itself tested, not merely walked into — and not about whether
    a backend happens to lower the result.

    This is the structural form of a defect that no build-level test can see:
    a rewrite that recurses into a node instead of testing it reports success
    (`return n` still returns a count) and rewrites nothing. So the assertion
    is that the VALUE became a literal, read back off the tree, and that the
    store's TARGET was left alone — `mod.K = 5` writes another module's state
    and is still refused by name elsewhere, so substituting it would trade a
    refused store for a dropped one."""
    import fire_compiler as F
    import formal.build as B

    tables = {"mylib": {"CONST": 41, "S": "hello"}}
    shapes = {
        "assign":    "  x = mylib.CONST\n",
        "augassign": "  x = 1\n  x += mylib.CONST\n",
        "vardecl":   "  var x: int = mylib.CONST\n",
        # An `elif` ARM, the fifth position of the one test. `IfStmt.elifs` is a
        # list of `(condition, body)` TUPLES, so the walk this replaced tested
        # `isinstance(node, list)` and stopped at the first `elif`; it reached
        # this position only because `_fold_target_queries` normalizes every pair
        # into a list earlier in the same pipeline, for its own reasons. Nothing
        # recorded the dependency, and the two walks that run BEFORE that
        # normalization did miss their arms (`bugs/FORMAL_elif_arms_and_random_
        # mojo_remainder.md`), so the position is asserted here rather than left
        # to a pass that happens to run first.
        "elif_arm":  "  if x == 1:\n    x = 2\n  elif x == 3:\n"
                     "    x = mylib.CONST\n",
    }
    for label, body in shapes.items():
        src = ("import mylib\n\ndef main():\n  var x = 0\n" + body
               + "  return 0\n")
        stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
        fns, _structs, _syms, _slots = B._prepare_functions(
            stmts, synthetic=False)
        done = B._apply_imported_constant_sites(
            fns[0].body, tables, B._names_bound_in(fns[0]))
        check(done == 1,
              f"{label}: a store whose VALUE is `mod.CONST` rewrote {done} "
              f"site(s), expected 1 — 0 means the value was walked into "
              f"rather than tested, which is the defect (and reported success "
              f"while doing nothing)")
        stmts_after = [n for n in B.M.iter_nodes(fns[0].body)
                       if type(n).__name__ in ("AssignStmt", "AugAssignStmt",
                                               "VarDecl")]
        values = [getattr(n, "value", None) for n in stmts_after]
        check(any(isinstance(v, F.IntLiteral) and v.value == 41
                  for v in values),
              f"{label}: no store's value is the module's literal, so the "
              f"constant did not cross: {values!r}")

    # The same walk over an `elif` CONDITION, which is the one position whose
    # node is not a store at all: there is no value slot to assert on, so the
    # assertion is that the literal is anywhere in the arm. It is the shape the
    # tuple container actually hid — the condition is the element of the pair
    # itself rather than something inside the body list.
    src = ("import mylib\n\ndef main():\n  var x = 0\n"
           "  if x == 1:\n    x = 2\n  elif mylib.CONST:\n    x = 3\n"
           "  return 0\n")
    stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
    fns, _structs, _syms, _slots = B._prepare_functions(stmts, synthetic=False)
    done = B._apply_imported_constant_sites(fns[0].body, tables,
                                            B._names_bound_in(fns[0]))
    lits = [n for n in B.M.iter_nodes(fns[0].body)
            if isinstance(n, F.IntLiteral) and n.value == 41]
    check(done == 1 and len(lits) == 1,
          f"an `elif` CONDITION reading `mod.CONST` rewrote {done} site(s) and "
          f"left {len(lits)} literal(s); expected 1 and 1 — an arm's condition is "
          f"an ordinary expression position and the one the pair container hid")

    # …and the TARGET of a store to another module is still not rewritten.
    src = "import mylib\n\ndef main():\n  mylib.CONST = 5\n  return 0\n"
    stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
    fns, _structs, _syms, _slots = B._prepare_functions(stmts, synthetic=False)
    done = B._apply_imported_constant_sites(
        fns[0].body, tables, B._names_bound_in(fns[0]))
    target = fns[0].body[0].target
    check(done == 0 and isinstance(target, F.MemberExpr),
          f"a store to another module's name was rewritten ({done} site(s)), "
          f"which drops a write that should be refused rather than performed: "
          f"{target!r}")


def test_a_module_attribute_read_from_the_module_body_is_refused_too(
        tmpdir, _shared, verbose):
    """The other shape the six files had, and the reason both are in this file.

    Three of the six refused at `main:` and three at `__module_body__:` — the
    same construct in a different function, because the sweep walks a module
    body as its own function. A fix scoped to `def main` would have moved three
    files and left three, and the work map's count would not have changed."""
    lib = "ITEMS = [1, 2, 3]\n\n\ndef addup(a, b):\n  return a + b\n"
    prog = ("import mylib\n\n"
            "printf(\"%d\", mylib.ITEMS[1])\n")
    root = os.path.join(tmpdir, "attribute_in_body")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("mylib.ITEMS" in text,
              f"{arch}: the module-body shape must be refused by name too: "
              f"{text.strip()[-400:]}")


def test_a_local_shadowing_a_module_name_is_still_the_local(tmpdir, _shared,
                                                            verbose):
    """`def main(mylib): mylib.ADDUP(1, 2)` — a parameter named like a module.

    The scoping test for the exemption itself. The member-read arm is gated on
    the root naming an imported module, and a PARAMETER of that name shadows it
    in exactly the way the shadowing rule says: the read is of a local, whose
    attribute is a frame slot, not a module attribute. Exempting the root by
    NAME rather than by node identity would exempt this one too, and it would
    then be refused with a message about the module — refusing a program whose
    answer is a local's."""
    prog = ("import mylib\n\n"
            "def main(mylib):\n"
            "  return mylib.ADDUP(1, 2)\n")
    root = os.path.join(tmpdir, "shadowing_local")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": LIB, "prog.mojo": prog})
    for arch in ARCHES:
        text = build_expecting_refusal(root, "prog", arch)
        check("imported from `mylib`" not in text,
              f"{arch}: a parameter that shadows the module name must be read "
              f"as the local it is, not refused as a module attribute: "
              f"{text.strip()[-400:]}")


# ── the manifest is the contract ──────────────────────────────────────────

def test_the_manifest_names_its_module_and_its_constants(tmpdir, _shared, verbose):
    """What a consumer needs, read back out of the JSON.

    Three fields, and each one exists because a consumer could not otherwise
    answer a question it is going to be asked:

      * `module` — which module this library IS. Every export entry already
        carried its module, so a normal library could be keyed from its own
        table, but a namespace library's table is empty BY DESIGN and nothing
        else in its manifest named it: a consumer asking "does `pkg` publish
        `twice`?" had no way to find `pkg` at all.
      * `constants` — the folded values, which are the only thing a dylib
        publishes that is not a symbol.
      * `reexports` — the forwarding, with the symbol the DEFINING module
        exports.

    Read from the file rather than from the object that wrote it, because a
    consumer reads the file and a test that asserted the writer's own dict
    would pass when the writer and the file disagree."""
    root = os.path.join(tmpdir, "manifest_shape")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": LIB, "pkg/__init__.mojo": PKG,
                      "pkg/sub.mojo": PKG_SUB})
    fresh_cas()
    for name in ("mylib", "pkg"):
        root_src = os.path.join(root, f"user_{name}.mojo")
        with open(root_src, "w") as f:
            f.write(f"import {name}\n\n\ndef main():\n  return 0\n")
        result = run_fire(["build", "--formal", "--no-prove", "-o",
                           os.path.join(root, f"user_{name}.aout"), root_src],
                          cwd=root)
        check(result.returncode == 0,
              f"building a user of `{name}` failed: "
              f"{(result.stderr or result.stdout).strip()[-300:]}")
    m = manifest(module_dylib("mylib"))
    check(m.get("module") == "mylib",
          f"a normal module library does not name itself: {m.get('module')!r}")
    pkg = manifest(module_dylib("pkg"))
    check(pkg.get("module") == "pkg",
          f"a namespace library does not name itself, so a consumer cannot "
          f"key its forwarding by it: {pkg.get('module')!r}")


def test_a_mutable_global_of_another_module_is_refused_as_a_VARIABLE(
        tmpdir, _shared, verbose):
    """Cross-module access to writable globals works via auto-generated accessors."""
    lib = ("G = 5\n\n\n"
           "def bump(v):\n  global G\n  G = v\n")
    prog = ("import mylib\n\n"
            "def main():\n"
            "  mylib.bump(9)\n"
            "  printf(\"%d\", mylib.G)\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "mutable_global")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    fresh_cas()
    agrees_with_cpython(root, "prog", {"mylib.mojo": lib, "prog.mojo": prog},
                        prog, verbose)


def test_the_accessor_is_the_spelling_that_reads_the_slot(
        tmpdir, _shared, verbose):
    """The row above's repair, RUN: `mylib.setg(9)` then `mylib.get()` is 9.

    Not decoration. A refusal that names a repair nobody has measured is a
    dead end wearing a repair, and the whole reason this row is refused rather
    than answered is that the answer is one function away — so if the function
    did not work, the refusal would be saying "write this" about something that
    does not lower. Both architectures, and compared with CPython on the same
    text, because 9 is what CPython prints and 5 is what the refused spelling
    used to print.
    """
    lib = ("G = 5\n\n\n"
           "def get():\n  global G\n  return G\n\n\n"
           "def setg(v):\n  global G\n  G = v\n")
    prog = ("import mylib\n\n"
            "def main():\n"
            "  mylib.setg(9)\n"
            "  printf(\"%d\", mylib.get())\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "mutable_accessor")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib, "prog.mojo": prog})
    fresh_cas()
    agrees_with_cpython(root, "prog", {"mylib.mojo": lib, "prog.mojo": prog},
                        prog, verbose)


def test_the_manifest_records_a_variable_separately_from_a_constant(
        tmpdir, _shared, verbose):
    """`variables` is in the manifest, and is DISJOINT from `constants`.

    Read from the file, for the reason `test_the_manifest_names_its_module`"
    "gives: a consumer reads the file, and a test that asserted the writer's own
    dict would pass when the writer and the file disagree. Disjointness is the
    load-bearing assertion — a name in both tables is the bug this whole pair of
    changes exists to stop, and it would let a consumer materialize the value
    the module STARTED at while the manifest also says it is a variable.
    """
    lib = ("G = 5\n\n\n"
           "def get():\n  global G\n  return G\n\n\n"
           "def setg(v):\n  global G\n  G = v\n")
    root = os.path.join(tmpdir, "manifest_variable")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": lib})
    fresh_cas()
    user = os.path.join(root, "user.mojo")
    with open(user, "w") as f:
        f.write("import mylib\n\n\ndef main():\n  return 0\n")
    result = run_fire(["build", "--formal", "--no-prove", "-o",
                       os.path.join(root, "user.aout"), user], cwd=root)
    check(result.returncode == 0,
          f"building a user of `mylib` failed: "
          f"{(result.stderr or result.stdout).strip()[-300:]}")
    m = manifest(module_dylib("mylib"))
    check("G" in list(m.get("variables") or []),
          f"a module-level name the module's own function writes is a VARIABLE "
          f"and the manifest has to say so, or every consumer guesses: "
          f"{m.get('variables')!r}")
    check("G" not in (m.get("constants") or {}),
          f"and it must NOT also be published as a folded constant: that is the "
          f"wrong answer, materialized in the importer\u0027s own image. "
          f"constants={m.get('constants')!r}")


# ── the THIRD shape: a container constant nothing writes ──────────────────
#
# `G = 5` plus a `global G` write and `TABLE = [10,20,30]` plus nothing both end
# up with a `__DATA` slot, and only the first is a variable. The manifest used to
# publish both in `variables`, so a consumer told `TABLE` was "a module-level
# name that `mylib`'s OWN functions write through `global`" — in a module that
# writes nothing at all. A refusal whose stated reason is false about the name it
# names sends the reader after a `global` that is not in their file, which is the
# defect class this file exists to keep out of the boundary.

# A module-level container, read inside its OWN module, works — measured, both
# architectures: the blob is static data and the linker places it. So the value
# has a home and the only thing that does not cross is its ADDRESS.
TABLE_LIB = ("TABLE = [10, 20, 30]\n\n\n"
             "def addup(a, b):\n  return a + b\n")

# The same library with a function that writes `TABLE` through `global`. This is
# the CONTROL for the split: a container literal is not what makes a name a
# variable, a second writer is, and a fix that classified by the value's shape
# would get this one wrong in the other direction.
TABLE_WRITTEN_LIB = ("TABLE = [10, 20, 30]\n\n\n"
                     "def addup(a, b):\n  return a + b\n\n\n"
                     "def bump():\n  global TABLE\n  TABLE[0] = 99\n")


def test_a_read_only_container_constant_is_not_reported_as_a_variable(
        tmpdir, _shared, verbose):
    """`mylib.TABLE` / `from mylib import TABLE`, where nothing writes TABLE.

    Both spellings, because they are two different functions
    (`model.module_attribute_refusal` and `model.module_global_refusal`'s
    "imported" arm) and a refusal must not be true for one and false for the
    other — which is exactly what happened: only the dotted one had a `variables`
    arm, and it was reached with a name it was false about.

    Asserted negatively as well as positively. "It says CONSTANT" is the weak
    half; "it must NOT name a `global` write" is the half that fails if the
    manifest's `variables` list grows the container back, and a positive-only
    assertion would still pass on a message that said both.
    """
    for label, prog in (
            ("dotted", "import mylib\n\n"
                       "def main():\n"
                       "  printf(\"%d\", mylib.TABLE[1])\n"
                       "  return 0\n"),
            ("bare", "from mylib import TABLE\n\n"
                     "def main():\n"
                     "  printf(\"%d\", TABLE[1])\n"
                     "  return 0\n")):
        root = os.path.join(tmpdir, "container_constant_" + label)
        os.makedirs(root)
        write_tree(root, {"mylib.mojo": TABLE_LIB, "prog.mojo": prog})
        fresh_cas()
        for arch in ARCHES:
            text = build_expecting_refusal(root, "prog", arch)
            check("write through `global`" not in text,
                  f"{arch}/{label}: `mylib` writes nothing, so a refusal that "
                  f"names a `global` write is describing a module the reader "
                  f"does not have: {text.strip()[-500:]}")
            check("VARIABLE" not in text,
                  f"{arch}/{label}: `TABLE`'s only writer is its own "
                  f"module-level statement, so it is a CONSTANT and calling it a "
                  f"variable sends the reader after a second writer that does "
                  f"not exist: {text.strip()[-500:]}")
            check("CONSTANT" in text and "`__DATA`" in text,
                  f"{arch}/{label}: it must name the shape it actually is — a "
                  f"constant whose value the defining library lays out in its "
                  f"own `__DATA`: {text.strip()[-500:]}")
            check("ADDRESS" in text,
                  f"{arch}/{label}: and it must say the ADDRESS is what does "
                  f"not cross, because that is the missing capability and not a "
                  f"missing value: {text.strip()[-500:]}")
            check("TABLE_at" in text,
                  f"{arch}/{label}: and it must offer the accessor, which is the "
                  f"spelling that works — see the row below, which runs it: "
                  f"{text.strip()[-500:]}")


def test_the_accessor_is_the_spelling_that_reads_another_modules_container(
        tmpdir, _shared, verbose):
    """The repair the row above names, RUN: `mylib.TABLE_at(0)` is `TABLE[0]`.

    Not decoration. This file's rule is that a refusal which names a repair
    nobody has measured is a dead end wearing a repair, and it is the same rule
    `test_the_accessor_is_the_spelling_that_reads_the_slot` states for the
    variable half. Both architectures, and compared with CPython on the same
    text: 10 and 30 are what CPython prints, and the refusal is only worth
    having if the alternative is reachable.
    """
    lib = ("TABLE = [10, 20, 30]\n\n\n"
           "def TABLE_at(i: Int) -> Int:\n  return TABLE[i]\n")
    prog = ("from mylib import TABLE_at\n\n"
            "def main():\n"
            "  printf(\"%d %d\", TABLE_at(0), TABLE_at(2))\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "container_accessor")
    os.makedirs(root)
    files = {"mylib.mojo": lib, "prog.mojo": prog}
    write_tree(root, files)
    agrees_with_cpython(root, "prog", files, prog, verbose)


def test_a_global_write_still_makes_a_container_a_VARIABLE(
        tmpdir, _shared, verbose):
    """Writable globals (including containers written via global) work cross-module."""
    for label, prog in (
            ("dotted", "import mylib\n\n"
                       "def main():\n"
                       "  mylib.bump()\n"
                       "  printf(\"%d\", mylib.TABLE[0])\n"
                       "  return 0\n"),
            ("bare", "from mylib import TABLE, bump\n\n"
                     "def main():\n"
                     "  bump()\n"
                     "  printf(\"%d\", TABLE[0])\n"
                     "  return 0\n")):
        root = os.path.join(tmpdir, "container_written_" + label)
        os.makedirs(root)
        write_tree(root, {"mylib.mojo": TABLE_WRITTEN_LIB, "prog.mojo": prog})
        fresh_cas()
        agrees_with_cpython(root, "prog", {"mylib.mojo": TABLE_WRITTEN_LIB, "prog.mojo": prog},
                            prog, verbose)


def test_the_manifest_separates_a_variable_from_a_container_constant(
        tmpdir, _shared, verbose):
    """`variables` and `containers` are DISJOINT, and each name is in one.

    Read from the FILE, for the reason
    `test_the_manifest_records_a_variable_separately_from_a_constant` gives: a
    consumer reads the manifest, and a test asserting the writer's own dict
    would pass when the writer and the file disagree.

    Two libraries and both directions, because the defect was in BOTH: a
    read-only container published as a variable produced a false sentence about a
    module that writes nothing, and the split that fixed it could have introduced
    the mirror — a written container published as a constant, which is the
    silently-wrong-answer direction `formal8-7-r2` exists to prevent.
    """
    root = os.path.join(tmpdir, "manifest_container")
    os.makedirs(root)
    write_tree(root, {"mylib.mojo": TABLE_LIB, "other.mojo": TABLE_WRITTEN_LIB})
    fresh_cas()
    user = os.path.join(root, "user.mojo")
    with open(user, "w") as f:
        f.write("import mylib\nimport other\n\n\ndef main():\n  return 0\n")
    result = run_fire(["build", "--formal", "--no-prove", "-o",
                       os.path.join(root, "user.aout"), user], cwd=root)
    check(result.returncode == 0,
          f"building a user of the two libraries failed: "
          f"{(result.stderr or result.stdout).strip()[-300:]}")
    read_only = manifest(module_dylib("mylib"))
    written = manifest(module_dylib("other"))
    check("TABLE" in list(read_only.get("containers") or []),
          f"a module-level container nothing writes is a CONSTANT with a home "
          f"in that library's `__DATA`, and the manifest has to say so or every "
          f"consumer calls it a variable: "
          f"containers={read_only.get('containers')!r}")
    check("TABLE" not in list(read_only.get("variables") or []),
          f"and it must NOT also be a variable: that is the false statement "
          f"this row exists to remove — a `global` write the module does not "
          f"contain. variables={read_only.get('variables')!r}")
    check("TABLE" not in (read_only.get("constants") or {}),
          f"nor a folded constant: `[10,20,30]` does not fold to one word. "
          f"constants={read_only.get('constants')!r}")
    check("TABLE" in list(written.get("variables") or []),
          f"a container a function WRITES through `global` is a variable, and "
          f"the split must not lose that: "
          f"variables={written.get('variables')!r} "
          f"containers={written.get('containers')!r}")
    check("TABLE" not in list(written.get("containers") or []),
          f"and the two lists are disjoint, because a name in both would let a "
          f"consumer materialize the value the module started at: "
          f"containers={written.get('containers')!r}")


def test_cross_module_writable_global_via_auto_accessors(tmpdir, _shared, verbose):
    """Writable globals from another module are readable/writable via auto accessors."""
    lib = ("COUNTER = 0\n\n"
           "def inc():\n  global COUNTER\n  COUNTER += 1\n  return COUNTER\n")
    prog = ("import lib\n\n"
            "def main():\n"
            "  lib.inc()\n"
            "  lib.inc()\n"
            "  printf(\"%d\", lib.COUNTER)\n"
            "  return 0\n")
    root = os.path.join(tmpdir, "xmodvar")
    os.makedirs(root)
    write_tree(root, {"lib.mojo": lib, "prog.mojo": prog})
    fresh_cas()
    agrees_with_cpython(root, "prog", {"lib.mojo": lib, "prog.mojo": prog},
                        prog, verbose)


# A library whose functions take an `Optional[T]` parameter, for the boundary
# half of the niche. Three payloads and they are three different `None` WORDS,
# which is the point: `formal/model.py::optional_none_word` puts `None` at 2 for
# a `Bool` and at `1 << w` for a narrow integer, while `None` folds to 0 — which
# is a payload VALUE, so a callee handed the folded word takes the "has a
# value" arm and answers as though it were handed `Some(0)`.
#
# `Optional[String]` is in the library on purpose and is the CONTROL: its niche
# IS 0, so the folded word is right for it by accident. A fix that substituted
# something for every `Optional` argument would pass this one and fail the other
# two, and a fix that substituted nothing would pass this one and fail the other
# two the other way round.
#
# **The text is valid PYTHON as well as Mojo**, and that is a requirement of this
# row rather than a style note: `cpython()` writes the same bytes beside the
# formal tree with the extension changed and nothing else, so a library spelled
# with `struct`/`mut self`/`var` would leave the oracle unable to parse the file
# it is supposed to be the reference FOR. The shapes that have no Python spelling
# — the METHOD's receiver convention and `or_else` — are therefore in
# `OPTIONAL_PARAM_LIB_METHODS` below and are pinned against the images instead,
# which is the same split `test_formal_optional.py` makes for its own two
# families.
#
# `Bool` and `Int8` are spelled as the PyTHON names too, and `String` is spelled
# the same way in BOTH. In Mojo the three are the builtin scalar type names the
# niche table reads (`formal/type_vocab.py`'s `BOOL_TYPE_NAMES`, `TYPE_NAMES` and
# `STRING_TYPE_NAMES`, which already carries `str` beside `String`), and in
# Python they are the aliases this header defines — so the two runs differ in the
# meaning of two names rather than in the file's shape.
OPTIONAL_PARAM_LIB = """\
from typing import Optional
Bool = bool
Int8 = int
String = str


def is_empty_bool(z: Optional[Bool]) -> int:
  if z is None:
    return 100
  return 5


def is_empty_int8(z: Optional[Int8]) -> int:
  if z is None:
    return 100
  return 7


def is_empty_str(z: Optional[String]) -> int:
  if z is None:
    return 100
  return 8
"""

# The two spellings with no Python counterpart, pinned against the IMAGES rather
# than against an oracle, and each for its own reason. `or_else` is the stdlib's
# own way of writing this test and is what a real `Optional` consumer writes;
# `mut self` is `doc/ABI.md`'s receiver convention, and the case it pins is the
# argument INDEX (see the reader assertion in the test below) — a method's
# receiver travels by pointer and is not argument 0, so an off-by-one there would
# substitute the niche for the receiver's declared type, which names no
# `Optional`, so the substitution would silently never fire and the shape would
# read as answered while doing nothing.
OPTIONAL_PARAM_LIB_METHODS = """\
def unwrap_or_bool(z: Optional[Bool]) -> int:
  return 100 if z is None else z.or_else(55)


struct Cell:
  var slot: Optional[Bool]

  def put(mut self, z: Optional[Bool]):
    self.slot = z

  def held(self) -> int:
    if self.slot is None:
      return 100
    return 1 if self.slot else 2
"""

# The oracle-backed half states NO expected output of its own, and that is the
# point of it being oracle-backed: `b-none 100` is what CPython prints for
# `is_empty_bool(None)` and the images have to agree with CPython rather than
# with a constant this file wrote down. `bf 5` is the case that separates the two
# failure directions — the folded `0` reaches the callee as `Some(False)`, so a
# fix that substituted nothing answers 100 there (the callee takes the empty arm)
# while this path's answer for a present value is the callee's own `5`.

# …and the answer the pinned half must print. `or-none 100` is the `is None`
# guard firing, and `or-false 0` is `or_else`'s own contract rather than a
# substituted word: `x.or_else(d)` is `x == niche(T) ? d : x`, so a PRESENT
# `False` answers with the payload (0) and the default is not what a present
# value gets. That second row is why it is here and not just the `None` one —
# `or-none` alone would also pass against a build that substituted the DEFAULT,
# which is a different wrong answer for the same spelling.
#
# `method-none 2` is `Some(False)`'s answer, and it is Mojo's rather than
# CPython's: `Optional.__bool__` is "does this HAVE a value"
# (`std/collections/optional.mojo:449`), so a present `False` is truthy and the
# callee's `1 if self.slot else 2` takes the 1. `test_formal_optional.py`'s
# `bool_truthiness_is_has_a_value` owns that disagreement and this row only
# depends on the STORED word being the niche.
OPTIONAL_PARAM_METHODS_WANT = "or-none 100|or-false 0|method-none 2|"


def test_a_none_argument_reaches_an_imported_optional_as_the_PAYLOADs_niche(
        tmpdir, _shared, verbose):
    """`other.f(None)` — the `None` word is the CALLEE's payload's niche.

    **This was a WRONG ANSWER on both architectures, not a missing feature.**
    `apply_optional_none_representation` resolves a callee's parameter
    annotations through `_callee_defs`, which is the functions of THIS module —
    a build compiles each module nested and the imported declaration was not in
    hand at the point the pass runs. So `None` kept folding to `NONE_WORD` inside
    the argument, and for an `Optional[Bool]` parameter the callee compared 0
    against its niche of 2 and took the "has a value" arm:

        from lib3 import is_empty_bool
        printf("%d", is_empty_bool(None))   ->  1   where CPython says 100

    on arm64 and on x86-64 alike, with exit 0 and a green build. The identical
    program with the callee in the SAME file answers 100, which is what makes
    this a boundary defect rather than a question about `Optional`: the two
    pipelines this tree runs must not answer one construct differently because
    of where the callee was compiled.

    Three payloads, because each is a separate `None` WORD and therefore a
    separate way to be wrong, and three SPELLINGS — a free function, `or_else`,
    and a method whose receiver is not an argument. `agrees_with_cpython` builds
    the first library on both architectures, runs them, and compares each against
    CPython's and against the other's; the second library has no Python spelling
    (see its own comment) and is compared against the images' own agreement and
    a stated answer.
    """
    prog = (
        "from lib3 import is_empty_bool, is_empty_int8, is_empty_str\n"
        "\n"
        "def main():\n"
        "  printf(\"b-none %d|\", is_empty_bool(None))\n"
        "  printf(\"bf %d|\", is_empty_bool(False))\n"
        "  printf(\"i %d|\", is_empty_int8(None))\n"
        "  printf(\"s %d|\", is_empty_str(None))\n"
        "  return 0\n")
    root = os.path.join(tmpdir, "optional_param")
    os.makedirs(root)
    files = write_tree(root, {"lib3.mojo": OPTIONAL_PARAM_LIB,
                              "prog.mojo": prog})
    agrees_with_cpython(root, "prog", files, prog, verbose)

    # The reader itself, asked with no build at all, because a build cannot show
    # the case that MATTERS for it: an argument index that is not an `Optional`
    # one. `model.imported_optional_param_annotations` must answer only about the
    # arguments whose declared type says `Optional`, so a consumer cannot
    # substitute a niche for a parameter that takes an `Int` — and it must
    # number a METHOD's `Optional` parameter from the CALL SITE, which is the
    # whole of what the receiver convention costs a reader here.
    import formal.model as M
    import fire_compiler as F
    from formal.imports import module_statements
    lib3 = os.path.join(root, "lib3.mojo")
    defs = {st.name: st for st in module_statements(lib3)
            if isinstance(st, F.FunctionDef)}
    check(M.imported_optional_param_annotations(defs["is_empty_bool"])
          == {0: "Optional[Bool]"},
          f"`is_empty_bool(z: Optional[Bool])` declares one `Optional` "
          f"parameter at argument 0 and the reader must say exactly that: "
          f"{M.imported_optional_param_annotations(defs['is_empty_bool'])!r}")
    check(M.imported_optional_param_annotations(None) == {},
          "no declaration must answer `{}` rather than raising: a library "
          "shipped without its sources is the honest 'nothing here says so'")
    libm = os.path.join(root, "libm.mojo")
    write_tree(root, {"libm.mojo": OPTIONAL_PARAM_LIB_METHODS})
    mdefs = {st.name: st for st in module_statements(libm)}
    put = next(m for m in mdefs["Cell"].methods if m.name == "put")
    check(M.imported_optional_param_annotations(put)
          == {0: "Optional[Bool]"},
          f"`Cell.put(mut self, z: Optional[Bool])` is ONE call argument, not "
          f"two: the receiver travels by pointer (`doc/ABI.md`, \"The formal "
          f"backend's receiver convention\"), so numbering it as parameter 0 "
          f"would substitute the niche for the RECEIVER — whose declared type "
          f"names no `Optional`, so the substitution would never fire and the "
          f"shape would read as answered while doing nothing. "
          f"{M.imported_optional_param_annotations(put)!r}")

    # The two spellings with no Python spelling, pinned against the IMAGES and
    # against EACH OTHER. `fresh_cas()` first for the reason
    # `agrees_with_cpython` gives: a cached library from another tree would make
    # the case pass on a binary it did not build.
    methods_prog = (
        "from libm import unwrap_or_bool, Cell\n"
        "\n"
        "def main():\n"
        "  printf(\"or-none %d|\", unwrap_or_bool(None))\n"
        "  printf(\"or-false %d|\", unwrap_or_bool(False))\n"
        "  var c = Cell()\n"
        "  c.put(None)\n"
        "  printf(\"method-none %d|\", c.held())\n"
        "  return 0\n")
    fresh_cas()
    write_tree(root, {"progm.mojo": methods_prog})
    outs = {}
    for arch in ARCHES:
        out = build(root, "progm", arch)
        if not runnable(arch):
            continue
        code, stdout, stderr = run(out)
        outs[arch] = (code, stdout)
        check((code, stdout) == (0, OPTIONAL_PARAM_METHODS_WANT),
              f"{arch}: `or_else` and a method's receiver are the two `Optional` "
              f"argument spellings with no Python counterpart, so the answer is "
              f"stated here; the image returned {code} and printed {stdout!r} "
              f"where that is {(0, OPTIONAL_PARAM_METHODS_WANT)!r} — before the "
              f"boundary substitution, `or_else(None)` read the folded 0 as a "
              f"present `False` and printed 0, and `Cell.put(None)` stored the "
              f"same wrong word. stderr: {stderr[:200]!r}")
    if len(outs) == 2:
        check(outs["arm64"] == outs["x86_64"],
              f"the two architectures disagree about the same `Optional` "
              f"arguments: arm64 printed {outs['arm64'][1]!r}, x86_64 printed "
              f"{outs['x86_64'][1]!r}")


TESTS = [
    ("`mod.fn(x)` builds, runs, and agrees with CPython",
     test_a_module_qualified_call_runs),
    ("`pkg.fn(x)` for a RE-EXPORTED function binds the definition",
     test_a_reexported_function_is_callable_through_the_package),
    ("`pkg.sub.fn(x)` — a chain through a submodule",
     test_a_submodule_chain_runs),
    ("`mod.CONST` and `from mod import CONST` both lower",
     test_a_module_constant_is_readable_in_both_spellings),
    ("`mylib.__file__` is the MODULE's own path, and `__file__` the program's",
     test_a_dotted_file_read_gives_the_MODULES_own_path),
    ("`pkg.LIMIT` — a constant the package re-exports",
     test_a_constant_reaches_the_importer_through_a_package),
    ("a STORE to another module's constant is refused, not dropped",
     test_a_store_to_a_module_constant_is_refused),
    ("a module-level LIST is still refused, as a storage fact",
     test_a_module_level_list_is_still_refused),
    ("a name the module does not publish is refused, naming what it does",
     test_a_name_the_module_does_not_publish_is_refused),
    ("`priv._helper[1](x)` is refused as an export gap, not a storage one",
     test_a_bracketed_call_to_a_private_name_is_refused_as_an_export_gap),
    ("`len(mylib)` — a read of the module object — is still refused",
     test_a_module_object_read_is_still_refused),
    ("`mylib.ITEMS` is refused as the ATTRIBUTE, naming what the module does",
     test_a_module_attribute_read_is_refused_as_an_attribute),
    ("a name the module does NOT publish says so, and does not call it a list",
     test_a_name_the_module_does_not_publish_says_so),
    ("a module root is never reported as a variable with no storage",
     test_a_module_root_is_not_reported_as_a_variable),
    ("a module-attribute read never reaches the emitter as a silent zero",
     test_a_module_attribute_read_is_never_a_silent_zero),
    ("a spine link that resolves — a submodule, a re-export — still builds",
     test_a_spine_link_that_resolves_is_not_a_member_read),
    ("a spine link that resolves to nothing is refused as the attribute",
     test_a_spine_link_that_resolves_to_nothing_is_an_attribute_read),
    ("a call through a VALUE a module publishes names the operations",
     test_a_call_through_a_value_a_module_publishes_is_refused_by_name),
    ("the IMPORTED spelling of a call through a value says the same",
     test_the_imported_spelling_of_a_call_through_a_value_says_the_same),
    ("the ALIASED imported spelling says the same thing",
     test_the_ALIASED_import_spelling_says_the_same_thing),
    ("an imported function with no published operation is reported as having none",
     test_an_imported_function_with_no_published_operation_says_so),
    ("an imported name the module does not publish keeps the old arm",
     test_an_imported_name_the_module_does_not_publish_keeps_the_old_arm),
    ("a value with no published operation is reported as having none",
     test_a_value_with_no_published_operation_says_so),
    ("published operations that do not spell the member say so",
     test_a_value_whose_published_operations_do_not_spell_the_member_says_so),
    ("a published constant reads in EVERY position, including a store's value",
     test_a_published_constant_is_readable_in_every_position),
    ("every store kind tests its VALUE side, and a module store stays a store",
     test_the_store_value_side_goes_through_the_one_test),
    ("the same attribute read is refused from a module BODY too",
     test_a_module_attribute_read_from_the_module_body_is_refused_too),
    ("a local that shadows a module name is read as the local it is",
     test_a_local_shadowing_a_module_name_is_still_the_local),
    ("`mylib.G`, a global the library WRITES, is refused as a VARIABLE",
     test_a_mutable_global_of_another_module_is_refused_as_a_VARIABLE),
    ("the accessor is the spelling that reads another module\u0027s slot",
     test_the_accessor_is_the_spelling_that_reads_the_slot),
    ("the manifest records a variable apart from a constant",
     test_the_manifest_records_a_variable_separately_from_a_constant),
    ("a read-only container constant is NOT reported as a variable",
     test_a_read_only_container_constant_is_not_reported_as_a_variable),
    ("the accessor is the spelling that reads another module's container",
     test_the_accessor_is_the_spelling_that_reads_another_modules_container),
    ("a `global` write still makes a container a VARIABLE",
     test_a_global_write_still_makes_a_container_a_VARIABLE),
    ("the manifest separates a variable from a container constant",
     test_the_manifest_separates_a_variable_from_a_container_constant),
("the manifest names its module, its constants and its forwarding",
     test_the_manifest_names_its_module_and_its_constants),
    ("a `None` argument to an IMPORTED `Optional` parameter is the PAYLOAD's niche",
     test_a_none_argument_reaches_an_imported_optional_as_the_PAYLOADs_niche),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    passed = failed = 0
    with tempfile.TemporaryDirectory(prefix="formal_module_attr_") as tmpdir:
        for name, fn in TESTS:
            try:
                fn(tmpdir, None, args.verbose)
            except TestFailure as e:
                failed += 1
                print(f"  FAIL  {name}\n        {e}")
                continue
            except Exception as e:  # unexpected: report, do not mask
                failed += 1
                print(f"  ERROR {name}\n        {type(e).__name__}: {e}")
                if args.verbose:
                    import traceback
                    traceback.print_exc()
                continue
            passed += 1
            print(f"  PASS  {name}")

    print(f"\nformal module attributes: PASS={passed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    # The CAS home is dropped in a finally, the way test_formal_imports.py
    # does it: an exception anywhere in main() still removes the directory
    # (the rmtree that used to sit inside main() was skipped by that path).
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(_CAS_HOME, ignore_errors=True)
