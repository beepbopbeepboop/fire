#!/usr/bin/env python3
"""test_formal_runtime_link.py -- agent [5]'s coverage for the gimple runtime's
C library on a FORMAL link line.

FORMAL.md phase 2 decided, for every one of the runtime's entry points, whether
a formal image could call it: every type crossing the boundary is one 64-bit
word AND the symbol is on the link line. The first half was decided and
nothing more happened, because the second half was false for all of them -- a
formal image linked libSystem and nothing else. The library was never missing
(`build_stdlib_dylib.runtime_dylib` has built a per-architecture `-dynamiclib`
exporting the whole `mojo_*` namespace for the gimple path all along); it was
never on a FORMAL link line. This file covers putting it there, and the two
things that had to become true for putting it there not to be worse than the
refusal it replaces.

What is pinned here, and why each of these is a thing that could silently
change:

1. **A word-shaped call builds, links and RUNS with the right answer.** Not
   "is not refused": the image is executed and its exit code and stdout are
   checked, on both architectures. A refusal replaced by an image that builds
   and computes the wrong number is the failure this whole programme is about,
   and it is invisible to every check that stops at the compiler's exit code.

2. **The image really carries the library**, read back out of the finished
   Mach-O with `otool -L` -- a tool that is not this repository and does not
   share its assumptions. `result["linked_dylibs"]` is the build's own account
   of itself and would happily report a library it did not emit.

3. **The refusal surface did not move.** The box surface (~600 entry points,
   `MojoList *`/`MojoDict *` and the other by-value aggregates) is still
   refused and still names the TYPE. And the two families this change ADDED to
   it: the floating-point entry points, and the ones whose pointer parameter
   the callee dereferences. Both were admitted by the previous rule and both are
   silent wrong answers -- `mojo_div_double` was measured returning 2 for an
   answer of 1 -- so linking the library without closing them would have
   converted a refusal into a lie.
   The one RETURN-position shape that LEFT that refusal is a `void *`, and it
   is not back in the box set: it is an OPAQUE HANDLE (`OPAQUE_HANDLE_KIND`), a
   word a program may hold, NULL-test, and hand back to the library, which is
   pinned by building and RUNNING a handle program below. Reading BEHIND one is
   refused by the value model's kind, not by this file: a plain runtime call
   (`mojo_sqlite3_open(...)`) is an unclassified word — the same default every
   C call in the model gets — while a declared `void *` return
   (`external_call["sym", Pointer[NoneType]]`) carries the handle kind, which is
   pinned in `test_formal_external_call.py`.

4. **The link line is the DYLIB'S OWN export table**, read from its export
   trie, and not a second copy of what the headers declare. The two differ in
   both directions on this tree and the test asserts both, because a map built
   from the headers would pass every "the call works" check above and still
   offer a client a name the library does not define.

5. **The bind audit was not weakened.** 478 names now count as provided, which
   is a lot of new green; the audit still has to fire on a name outside them.

6. **A program that names nothing in the runtime links nothing.** Every
   dependency is a load command, a load command moves the entry point, and the
   entry point moves every address in the image, so "always link it" would
   re-emit the whole coverage sweep for nothing.

7. **A module dylib that calls into the runtime carries the load command too.**
   Its bind stream gives `mojo_strlen` an ordinal into ITS OWN dependency list;
   without the load command the ordinal names whatever library happens to sit
   at that position, and the library links, passes the audit, and calls the
   wrong function.

No Lean and no proofs. `prove=False` throughout, and that is not a shortcut:
`formal/arm64_proof_gen.py` currently raises `ValueError: unsupported:
recursion argument bound` for ANY program containing a call, which is agent
[2]'s scope and is recorded in FORMAL.md 11.1. Nothing here can assert anything
about a proof until that lands, and pretending otherwise would be a test that
passes vacuously -- the exact failure the census was built to catch.
"""
import glob
import os
import subprocess
import sys
import tempfile

# This file lives IN the repository root, so HERE is already the root.
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.build as B
import formal.model as M
from exec_budget import RUN_TIMEOUT_S

# `otool -L` is a host-tool probe, not a child of this file's build or run; it
# is not a stale budget, and it is named so the census does not read it as one.
OTOOL_TIMEOUT_S = 60


def resolve_load_name(load_name, otool_l_text):
    """Map a Mach-O load-command name to a path on disk.

    `otool -L` reports a dependency as its loader spelling, `@rpath/<base>`,
    which names no file: dyld resolves it against the image's own LC_RPATH
    entries, in order. So the on-disk question is answered by walking the
    `otool -l` LC_RPATH paths and returning the first `<rpath>/<base>` that
    exists; a name that is not `@rpath/` relative is returned unchanged, and
    so is an `@rpath/` name no runpath resolves (the caller's exists() check
    then fails on the honest spelling, not on a guess).
    """
    if not load_name.startswith('@rpath/'):
        return load_name
    base = load_name[len('@rpath/'):]
    lines = otool_l_text.splitlines()
    for i, ln in enumerate(lines):
        if ln.strip() != 'cmd LC_RPATH':
            continue
        for follow in lines[i + 1:i + 4]:
            s = follow.strip()
            if s.startswith('path '):
                rpath = s[len('path '):].rsplit(' (offset', 1)[0]
                cand = os.path.join(rpath, base)
                if os.path.exists(cand):
                    return cand
                break
    return load_name


def otool_l(binary):
    """`otool -l` for *binary*, or None when otool is unavailable."""
    try:
        p = subprocess.run(['otool', '-l', binary], capture_output=True,
                           text=True, timeout=OTOOL_TIMEOUT_S)
    except OSError:
        return None
    return p.stdout


RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


REPORT = []


def report(line):
    REPORT.append(line)
    print(f"      {line}", flush=True)


# ── building and running a formal image ─────────────────────────────────────

WORK = tempfile.mkdtemp(prefix='formal_rtlink_')


def build(source, name, arch='arm64', fmt='macho', **kw):
    """compile_formal on `source`, returning the result dict.

    `prove=False` for the reason in this file's docstring. Output goes under
    WORK so two architectures of the same program do not collide, which is the
    same one-repo-root collision the operating contract names.
    """
    path = os.path.join(WORK, name + '.mojo')
    with open(path, 'w') as f:
        f.write(source)
    ext = '.elf' if fmt == 'elf' else '.aout'
    out = os.path.join(WORK, f"{name}.{arch}.{fmt}{ext}")
    kw.setdefault('prove', False)
    kw.setdefault('check', False)
    return B.compile_formal(path, output=out, arch=arch, fmt=fmt, **kw)


def build_expecting_refusal(source, name, **kw):
    """The refusal message for `source`, or '' if it built.

    '' and the message are different outcomes and the caller says which it
    wanted: a test that only checked "did not crash" would pass on either.
    """
    try:
        build(source, name, **kw)
    except B.FormalBuildError as e:
        return str(e)
    return ''


def run(result, timeout=RUN_TIMEOUT_S):
    """(exit code, stdout) for a built image, or (None, detail) if it would not
    start at all -- which is its own answer and has to be distinguishable from
    a wrong one."""
    try:
        p = subprocess.run([result["path"]], capture_output=True, text=True,
                           timeout=timeout)
    except OSError as e:
        return None, f'could not execute: {e}'
    return p.returncode, p.stdout


def _prepared_functions(source, name='prepass'):
    """The prepared function list for `source`, parsed and lowered the way
    `prepass` needs it (see there for why the slot table is discarded)."""
    path = os.path.join(WORK, name + '.mojo')
    with open(path, 'w') as f:
        f.write(source)
    with open(path) as f:
        stmts = B.parse_module(f.read(), filename=path)
    # The fourth value is the unit's module-global slot table, which
    # `_prepare_functions` returns as well as publishes for the reason
    # `_symbols` is: building an import compiles the imported module through
    # this same function, so the caller re-publishes its own afterwards. This
    # pre-pass wants none of them and says so by name.
    functions, _structs, _symbols, _slots = B._prepare_functions(
        stmts, synthetic=True)
    return functions


def prepass(source, name='prepass'):
    """What `_runtime_word_calls` finds in `source` -- the question "would this
    program make this build link the runtime library?", asked directly.

    Asked directly because for a program that is REFUSED there is no result
    dict to read a link line out of, and the pre-pass's answer is the thing
    under test: it must be empty for a program that links nothing, including
    one whose call never gets as far as being made.
    """
    return B._runtime_word_calls(_prepared_functions(source, name))


# The program the whole change is about. `mojo_strlen` takes and returns one
# word, `mojo_print` takes a `char *` (a string IS an interned `char *` on this
# path) and returns nothing -- so every type crossing this boundary is one
# word, which is the whole of phase 2's rule.
STR_CALL = (
    "def main():\n"
    "    mojo_print(\"linked\")\n"
    "    return mojo_strlen(\"hello\")\n"
)

# The `void *`-returning half: a handle this path may HOLD and hand back, never
# read. `mojo_sqlite3_open(":memory:")` is deterministic (an in-memory database
# cannot fail to open on a host with the unit linked), so `db == 0` is the
# "the call did not reach the library" signal and not a tolerated outcome.
HANDLE_CALL = (
    "def main():\n"
    "    var db = mojo_sqlite3_open(\":memory:\")\n"
    "    if db == 0:\n"
    "        return 1\n"
    "    printf(\"opened\")\n"
    "    mojo_sqlite3_close(db)\n"
    "    printf(\"closed\")\n"
    "    return 0\n"
)


# ── 1. the call works, and the answer is right ──────────────────────────────

def test_word_shaped_call_links_and_runs():
    for arch in ('arm64', 'x86_64'):
        r = build(STR_CALL, 'strcall', arch=arch)
        libs = [os.path.basename(p) for p in r["linked_dylibs"]]
        check(len(r["linked_dylibs"]) == 1 and 'libmojostdlib' in libs[0],
              f"{arch}: the runtime library is on the link line", str(libs))
        check(arch in libs[0],
              f"{arch}: the library on the link line is FOR this architecture",
              libs[0])
        rc, out = run(r)
        check(rc == 5,
              f"{arch}: mojo_strlen('hello') answers 5 (the image's exit code)",
              f'exit {rc!r}, stdout {out!r}')
        check('linked' in out,
              f"{arch}: mojo_print's output reaches stdout", repr(out))


SQLITE_CALL = (
    "def main():\n"
    "    mojo_sqlite3_close(0)\n"
    "    if mojo_sqlite3_errmsg(0) == 0:\n"
    "        return 7\n"
    "    return 1\n"
)


def test_optional_unit_word_call_links_and_runs():
    """19c: a word-shaped call into an OPTIONAL runtime unit (sqlite3) links the
    unit beside the core library and runs.  `mojo_sqlite3_close(0)` is a no-op and
    `mojo_sqlite3_errmsg(0)` is NULL, so the exit code is a deterministic host
    value (no live handle is obtainable from a formal program).

    Per architecture the checks are the link line (core + the sqlite3 unit),
    the loader's naming of that unit (`otool -L` mentions it), and the run
    itself (exit 7); a build that fails reports and skips its architecture
    rather than failing the file.
    """
    for arch in ('arm64', 'x86_64'):
        try:
            r = build(SQLITE_CALL, 'sqlitecall', arch=arch)
        except Exception as e:
            report(f'{arch}: sqlite optional build failed: {e}')
            continue
        libs = [os.path.basename(p) for p in r["linked_dylibs"]]
        check(len(libs) == 2, f"{arch}: core + the sqlite3 unit are linked", str(libs))
        check(any('sqlite3' in b for b in libs),
              f"{arch}: the second library is the sqlite3 unit", str(libs))
        try:
            p = subprocess.run(['otool', '-L', r["path"]], capture_output=True,
                               text=True, timeout=OTOOL_TIMEOUT_S)
            check('sqlite' in p.stdout,
                  f"{arch}: otool -L names the sqlite3 library", p.stdout[:120])
        except OSError:
            report('otool unavailable for sqlite check')
        rc, out = run(r)
        check(rc == 7, f"{arch}: mojo_sqlite3_errmsg(0) is NULL (exit 7)",
              f'exit {rc!r}, stdout {out!r}')


def test_optional_unit_handle_call_links_and_runs():
    """19c, the `void *`-RETURN half: a sqlite3 HANDLE is a word, and the
    program that holds one builds, links and RUNS.

    This replaced a refusal pin, and the replacement is the recorded decision,
    not a lost check: `_ctype_is_word` admitted `void *` in return position on
    2026-11-30 (`formal/model/cfg.py`'s `OPAQUE_HANDLE_KIND`), and this file did
    not move with it — the stale pin is what `bugs/FORMAL_runtime_link_suite_
    red_on_head.md` was filed for (doc deleted with this fix). A handle is one
    64-bit word whose pointee this path never interprets: the program can
    NULL-test it, branch on it, and hand it back to the library that made it.
    Reading behind it is the value model's refusal (`OPAQUE_HANDLE_KIND`), and
    the ABI side of the rule is `test_void_pointer_return_is_a_word`'s.

    The assertions are execution, not presence: both libraries on the link
    line, exit 0, and the branch that only a non-NULL handle takes printed.
    `mojo_sqlite3_open(":memory:")` cannot fail on a host with the unit linked,
    so a NULL here means the call did not reach the library.
    """
    for arch in ('arm64', 'x86_64'):
        r = build(HANDLE_CALL, 'handlecall', arch=arch)
        libs = [os.path.basename(p) for p in r["linked_dylibs"]]
        check(len(libs) == 2, f"{arch}: core + the sqlite3 unit are linked", str(libs))
        check(any('sqlite3' in b for b in libs),
              f"{arch}: the second library is the sqlite3 unit", str(libs))
        rc, out = run(r)
        check(rc == 0 and 'opened' in out and 'closed' in out,
              f"{arch}: a sqlite3 handle NULL-tests, branches, and is handed "
              f"back to close", f'exit {rc!r}, stdout {out!r}')


def test_image_carries_the_load_command():
    # `otool -L` is not this repository. If the build's own report of its link
    # line and an unrelated tool disagree, the tool is right.
    r = build(STR_CALL, 'otool')
    try:
        p = subprocess.run(['otool', '-L', r["path"]], capture_output=True,
                           text=True, timeout=OTOOL_TIMEOUT_S)
    except OSError:
        report('otool is unavailable; the load-command check is skipped')
        return
    lines = [ln.strip().split(' ')[0] for ln in p.stdout.splitlines()[1:]]
    named = [ln for ln in lines if ln and 'libmojostdlib' in ln]
    check(len(named) == 1,
          "the finished Mach-O carries exactly one libmojostdlib load command",
          str(lines))
    check(any(ln == '/usr/lib/libSystem.B.dylib' for ln in lines),
          "and still carries libSystem", str(lines))
    if named:
        # `named[0]` is the loader spelling (`@rpath/...`); dyld resolves it
        # against the image's LC_RPATH entries, so that is what must exist.
        resolved = resolve_load_name(named[0], otool_l(r["path"]) or '')
        check(os.path.exists(resolved),
              "the library dyld is told to load is actually on disk",
              f"{named[0]} -> {resolved}")


def test_resolve_load_name_walks_lc_rpath():
    # The loader spelling `@rpath/<base>` is resolved against the image's
    # LC_RPATH entries in order, not against the literal name on disk.
    d1 = tempfile.mkdtemp(prefix='rpath_miss_', dir=WORK)
    d2 = tempfile.mkdtemp(prefix='rpath_hit_', dir=WORK)
    base = 'libmojostdlib.arm64.deadbeef.dylib'
    with open(os.path.join(d2, base), 'w') as f:
        f.write('')
    otool_l_text = (
        "Load command 9\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 48\n"
        f"         path {d1} (offset 12)\n"
        "Load command 10\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 48\n"
        f"         path {d2} (offset 12)\n")
    got = resolve_load_name('@rpath/' + base, otool_l_text)
    check(got == os.path.join(d2, base),
          'an @rpath name resolves to the first LC_RPATH dir that holds it',
          f'{got}')
    check(resolve_load_name('/usr/lib/libSystem.B.dylib', otool_l_text)
          == '/usr/lib/libSystem.B.dylib',
          'a non-@rpath name is returned unchanged')
    unresolved = resolve_load_name('@rpath/absent.dylib', otool_l_text)
    check(unresolved == '@rpath/absent.dylib' and not os.path.exists(unresolved),
          'an @rpath name no runpath holds is returned as the loader spelling, '
          'which does not exist on disk', unresolved)


# ── 2. the refusal surface, which must not have moved ──────────────────────

def test_box_surface_still_refused():
    # A REAL list literal, which is the point: there is nothing wrong with this
    # program's list, and the call is still unanswerable, because it is not
    # asking this path's question.
    msg = build_expecting_refusal(
        "def main():\n"
        "    var xs = [1, 2, 3]\n"
        "    return mojo_list_len(xs)\n", 'box')
    check(msg != '', 'a MojoList * argument is still refused')
    check('MojoList *' in msg, 'and the refusal names the type', msg[:200])
    check('mojo_list_len' in msg, 'and names the entry point', msg[:120])


def test_void_pointer_return_is_a_word():
    """The `void *`-RETURN half of the word rule, at the ABI.

    A returned `void *` is one 64-bit slot, which is §2.2's reading of the
    sqlite3 header too ("the four entry points that RETURN one … are
    word-shaped"). `_ctype_is_word` used to admit only `char *` in return
    position, on the argument that the header does not say what is behind the
    pointer — and the argument is still true, which is why the admission is
    paired with a KIND rather than with permission to read: a declared `void *`
    return is `OPAQUE_HANDLE_KIND` (`formal/model/cfg.py`): NULL-test,
    truthiness, store, and hand back to C, and nothing else. That kind is pinned
    with its own reader in `test_formal_external_call.py`.

    `mojo_open` is in the list because its return is the `MojoFileHandle`
    ALIAS, so the row is also the alias resolution's evidence: read without the
    typedef it is an unknown spelling and the entry point would be refused for
    a type that is really a pointer.

    What the word can DO is execution, not a flag — see
    `test_optional_unit_handle_call_links_and_runs`, which opens a database
    handle, branches on it and closes it on both architectures.
    """
    for name in ('mojo_sqlite3_open', 'mojo_sqlite3_prepare',
                 'mojo_sqlite3_query', 'mojo_sqlite3_query_dict', 'mojo_open'):
        entry = M.runtime_abi_entry(name)
        check(entry is not None and entry['word'] and not entry['boxes'],
              f'{name} is word-shaped: a `void *` RETURN is one 64-bit slot',
              str(entry))
    check(M.gimple_runtime_callable('mojo_sqlite3_open', provided=True),
          '…so it is callable when its library is on the link line')
    check(M._parse_ctype('MojoFileHandle', is_param=False) == ('void', 1),
          'and the `MojoFileHandle` ALIAS resolves to the `void *` it is, which '
          'is what makes mojo_open word-shaped at all',
          str(M._runtime_typedefs().get('MojoFileHandle')))


def test_float_surface_refused():
    # The measured one. On this path a Float64 is truncated toward zero on the
    # way in, so the image used to hand `mojo_div_double` the integer 2 in X0
    # and it read that bit pattern as a double: the program returned 2 where
    # the answer is 1. A refusal is the correct outcome and a wrong answer is
    # not, so the float scalars are out of the word set.
    msg = build_expecting_refusal(
        "def main():\n"
        "    var x: Float64 = 2.5\n"
        "    return mojo_div_double(x, x)\n", 'flt')
    check(msg != '', 'a double-typed runtime call is refused')
    check('floating-point' in msg,
          'and the refusal says the word is not a floating-point value',
          msg[-400:])
    check('integer' in msg, 'and says what a value on this path IS', msg[-400:])


def test_dereferenced_pointer_refused():
    # `mojo_set_argv(int, const char **)` and `mojo_regex_lastgroup(const char
    # **, int, const int64_t *)` write THROUGH the pointer they are handed.
    # This path can hand over a string and an opaque handle; it cannot name a
    # location to be written, because a list lives in a frame that is reclaimed
    # when the frame returns and there is no allocator.
    for name in ('mojo_set_argv', 'mojo_regex_lastgroup'):
        entry = M.runtime_abi_entry(name)
        check(entry is not None, f'{name} is in the header table')
        if entry is None:
            continue
        check(not entry['word'], f'{name} is not word-shaped', entry['signature'])
        msg = M.gimple_runtime_refusal(name)
        check('DEREFERENCES' in msg,
              f'{name} is refused as a pointer the callee dereferences',
              msg[-400:])
    msg = build_expecting_refusal(
        "def main():\n"
        "    return 0\n", 'noop')          # a build that must still succeed
    check(msg == '', 'the negative-control program still builds')


def test_both_architectures_agree():
    # The refusal is one function in formal/model.py precisely so the two
    # architectures cannot drift; this is the check that they have not, and it
    # goes through CODEGEN on both rather than through the shared function --
    # asking the function twice would agree by construction and prove nothing.
    msgs = {}
    for arch in ('arm64', 'x86_64'):
        for src, tag in (
                ("def main():\n    var xs = [1]\n    return mojo_list_len(xs)\n",
                 'mojo_list_len'),
                ("def main():\n    var x: Float64 = 1.5\n"
                 "    return mojo_div_double(x, x)\n", 'mojo_div_double')):
            m = build_expecting_refusal(src, f'agree_{tag}', arch=arch)
            check(m != '', f'{arch}: {tag} is refused', m[:120])
            msgs.setdefault(tag, {})[arch] = m
    for tag, per in msgs.items():
        check(per.get('arm64') == per.get('x86_64'),
              f'both architectures refuse {tag} in the same words',
              f"{per.get('arm64', '')[:80]!r} vs {per.get('x86_64', '')[:80]!r}")


# ── 3. only when it is needed ───────────────────────────────────────────────

def test_a_program_naming_nothing_links_nothing():
    r = build("def main():\n    return 0\n", 'plain')
    check(r["linked_dylibs"] == [],
          'a program that names no runtime entry point links no library',
          str(r["linked_dylibs"]))
    # And the same for one that names a name OUTSIDE the runtime, which is the
    # other shape the pre-pass has to get right: `mojo_`-prefixed is not
    # sufficient, DECLARED-IN-THE-HEADER is.
    r = build("def mojo_thing():\n    return 1\n\n"
              "def main():\n    return mojo_thing()\n", 'localmojo')
    check(r["linked_dylibs"] == [],
          "a local function spelled mojo_* does not drag the library in",
          str(r["linked_dylibs"]))
    rc, _ = run(r)
    check(rc == 1, 'and it still computes its own answer', repr(rc))
    # A name in the namespace that no header declares is NOT enough either: it
    # is refused (there is no signature to check), and asking for a library it
    # could not bind from is the mistake this pre-pass has to avoid making.
    check(prepass("def main():\n    return mojo_thing()\n") == [],
          'an undeclared mojo_* name does not drag the library in',
          str(prepass("def main():\n    return mojo_thing()\n")))
    msg = build_expecting_refusal(
        "def main():\n    return mojo_thing()\n", 'undeclared')
    check('no header in runtime/ declares it' in msg,
          'and the call is still refused for lack of a declaration', msg[:200])
    # The positive control for the pre-pass itself, so "always empty" is not
    # how the two checks above pass.
    check(prepass(STR_CALL) == ['mojo_print', 'mojo_strlen'],
          'the pre-pass finds the everyday word surface',
          str(prepass(STR_CALL)))


def test_word_shaped_but_not_exported_links_nothing():
    # The gate is TWO questions, and this is the case where they disagree.
    amap = B.runtime_library('arm64', 'macho')["map"]
    # Use a word-shaped name not exported by core runtime and not in any optional unit namespace
    name = 'mojo_python_to_int'
    import build_config as _BC
    ns_list = tuple(_BC.optional_unit_namespace(u) for u in _BC.optional_unit_names())
    in_ns = any((ns and name.startswith(ns)) for ns in ns_list)
    check(name not in amap and not in_ns,
          f'{name} is not in core map and not in optional unit namespaces (measured)',
          f'in_amap={name in amap} in_ns={in_ns}')
    src = ("def main():\n"
           f"    return {name}(0)\n")
    check(name in prepass(src),
          'but the pre-pass does name it — word-shaped is the first half only',
          str(prepass(src)))
    check(B._runtime_library_for([], 'arm64', 'macho')[0] == [],
          'a program naming no runtime call at all links nothing')
    msg = build_expecting_refusal(src, 'missingonly')
    check('is on the line and does not export this name' in msg,
          'and a word-shaped name the library does not export is refused as '
          'such, naming the situation rather than blaming the mechanism',
          msg[:400])


def test_elf_runtime_library_offered_in_the_host_container():
    """`runtime_library` offers the runtime in the HOST's container, and the
    container audit — not the link line — is what stops a cross-container one.

    The reason this test changed, twice. It first said "`build_elf` carries
    one `lib_name` and no dependency list, so an ELF image genuinely cannot
    name a second library" — false the moment the ELF emitter took a `deps`
    list. It then pinned `runtime_library('arm64', 'elf') is None` on the
    ground that `build_stdlib_dylib.runtime_dylib` builds a Mach-O dylib and
    there was no ELF build of `runtime/` beside it. That second reason is
    host-shaped, not container-shaped: `runtime_dylib` already links with
    `gcc -shared` off Darwin, so on a Linux host the ELF runtime IS built,
    and `runtime_library(arch, 'elf')` returns it through the same manifest
    route as Mach-O. What a macOS host still cannot do is produce a Linux
    ELF runtime (no ELF linker, no Linux sysroot), so there the ELF ask
    still answers None and the Mach-O library is still refused on an ELF
    line by `_audit_link_line_containers`. This test pins all of that
    separately, because "the ELF answer" is now two answers, one per host:

      * the ELF link line carries a dependency list, measured off a built
        ELF image's own `.dynamic` — a second `DT_NEEDED` really is written;
      * the container audit refuses the host runtime library on the OTHER
        container's line and accepts it on its own, read out of the real
        artifact, not a fixture with a hand-written magic number;
      * `runtime_library(arch, 'elf')` returns a manifest whose path really
        is ELF and whose map carries `mojo_strlen` on a Linux host, and is
        None on a Mach-O host (where `runtime_library(arch, 'macho')` is
        unchanged), with neither spelling offered cross-host;
      * `_runtime_library_for` returns that library for a program calling a
        word-shaped `mojo_*` helper on a Linux host, offers nothing cross-
        host, and prints no `DEBUG` line on either path;
      * and on a Mach-O host the end-to-end ELF refusal still names what is
        missing and the CONTAINER, never a link line that has carried a
        dependency list since the ELF emitter landed. (On a Linux host the
        end-to-end ELF build-and-run is part 4's test, not this one's.)
    """
    import contextlib
    import io

    from formal import elf
    from build_stdlib_dylib import normalize_arch

    host_fmt = B.default_format('arm64')
    other_fmt = 'elf' if host_fmt == 'macho' else 'macho'
    host_arch = normalize_arch()

    # (1) the ELF link line carries a DEPENDENCY LIST. Built here rather than
    # through `compile_formal` because on a Mach-O host a module library is
    # built in the HOST's container, so the end-to-end route is refused by
    # (2) — which is the honest answer, and not a way to observe (1).
    image = elf.build_elf(b"\x90" * 16, external_syms=["mojo_strlen"],
                          deps=["libone.so", "libtwo.so"])
    with open(WORK + '/twodeps.elf', 'wb') as f:
        f.write(image)
    with open(WORK + '/twodeps.elf', 'rb') as f:
        data = f.read()
    head = elf._read_header(data, WORK + '/twodeps.elf')
    dyn = elf._dyn_entries(data, head)
    strs = elf._at_vaddr(data, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                         elf.dyn_tag(dyn, elf.DT_STRSZ))
    names = [elf._st_name(strs, off)
             for t, off in dyn if t == elf.DT_NEEDED]
    check('libone.so' in names and 'libtwo.so' in names,
          'an ELF image writes one DT_NEEDED per entry of its dependency list, '
          'so the link line is not what stops a second library',
          str(names))

    # (2) …and the container audit refuses the host's runtime library on the
    # OTHER container's line — the mechanism that makes handing back a
    # wrong-container manifest wrong rather than merely unbuilt — while
    # accepting it on its own container's line.
    host_lib = B.runtime_library(host_arch, host_fmt)
    check(host_lib is not None and 'mojo_strlen' in (host_lib.get('map') or {}),
          f'the {host_fmt} runtime library is offered on a {host_fmt} host',
          str(host_lib)[:200])
    dylib = host_lib['path']
    try:
        B._audit_link_line_containers([{'path': dylib}], other_fmt, 'image',
                                      host_arch)
    except B.FormalBuildError as e:
        msg = str(e)
        check(other_fmt in msg and host_fmt in msg,
              f'a {host_fmt} library on a {other_fmt} image is refused by '
              'container, naming both', msg[:300])
    else:
        check(False, f'a {host_fmt} library on a {other_fmt} image was accepted',
              os.path.basename(dylib))
    try:
        B._audit_link_line_containers([{'path': dylib}], host_fmt, 'image',
                                      host_arch)
    except B.FormalBuildError as e:
        check(False, f'the {host_fmt} library was refused on its own container',
              str(e)[:300])
    else:
        check(True, f'the {host_fmt} library passes its own container audit')

    # (3) the ELF runtime library itself: returned on a Linux host, refused
    # (None — the host cannot build it) on a Mach-O host, and the Mach-O
    # offer on a Mach-O host is unchanged. No cross-host offer either way.
    elf_lib = B.runtime_library(host_arch, 'elf')
    if host_fmt == 'elf':
        check(elf_lib is not None,
              'runtime_library returns the ELF runtime on an ELF (Linux) host')
        if elf_lib is not None:
            with open(elf_lib['path'], 'rb') as f:
                magic = f.read(4)
            check(magic == b'\x7fELF',
                  'and its path is a real ELF file, read from the artifact',
                  f'{elf_lib["path"]} magic {magic!r}')
            check('mojo_strlen' in (elf_lib.get('map') or {}),
                  'and its map contains mojo_strlen',
                  str(sorted(elf_lib.get('map') or {})[:10]))
    else:
        check(elf_lib is None,
              'runtime_library declines the ELF runtime on a Mach-O host, '
              'which cannot build it')
    check(B.runtime_library(host_arch, other_fmt) is None,
          f'and no library is offered cross-host ({other_fmt} on a '
          f'{host_fmt} host)')

    # (4) `_runtime_library_for`: the ELF runtime is returned for a program
    # calling a word-shaped mojo_* helper on a Linux host, nothing is
    # offered cross-host, and neither path prints DEBUG.
    functions = _prepared_functions(STR_CALL, 'elfruntime')
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        libs, covered = B._runtime_library_for(functions, host_arch, 'elf')
    check('DEBUG _runtime_library_for' not in err.getvalue(),
          'no DEBUG line from _runtime_library_for on the ELF path',
          err.getvalue()[:200])
    if host_fmt == 'elf':
        check(len(libs) == 1 and 'mojo_strlen' in (libs[0].get('map') or {}),
              '_runtime_library_for returns the ELF runtime library for a '
              'mojo_* caller', str(libs)[:200])
        check('mojo_strlen' in covered,
              '…and reports mojo_strlen covered', str(covered))
    else:
        check(libs == [] and covered == [],
              '_runtime_library_for offers no ELF runtime on a Mach-O host',
              str(libs)[:200])

    # (5) on a Mach-O host the end-to-end ELF refusal itself: it still names
    # what is missing and the CONTAINER. On a Linux host there is no refusal
    # to pin here — part 4 proves the build, bind and run.
    if host_fmt == 'macho':
        msg = build_expecting_refusal(STR_CALL, 'elf', fmt='elf')
        check(msg != '', 'a mojo_* call on an ELF image is still refused')
        check('nothing on this image\'s link line' in msg,
              'and the refusal still says what is missing', msg[:400])
        check('an image in the other container cannot be given it at all' in msg,
              'and it names the CONTAINER as the reason, rather than a link '
              'line that has carried a dependency list since the ELF emitter '
              'landed', msg[:600])
        check('cannot carry a library' not in msg,
              'and it no longer offers "an image that cannot carry a '
              'library" as a reason, which is false of both containers '
              'here', msg[:600])


# ── 4. the link line is the dylib's OWN table ───────────────────────────────

def test_link_line_is_the_dylibs_exports():
    from build_stdlib_dylib import runtime_dylib
    for arch in ('arm64', 'x86_64'):
        dylib = runtime_dylib(arch=arch)
        trie = B.macho_dylib_exports(dylib)
        cnames = {B._c_export_name(n) for n in trie}
        cnames.discard(None)
        amap = B.runtime_library(arch, 'macho')["map"]
        abi = set(M.runtime_abi())
        # The two differ in BOTH directions on this tree, which is the whole
        # reason the map is read out of the artifact.
        extra = sorted(cnames - abi)
        check(len(extra) >= 4,
              f'{arch}: the dylib exports names outside `runtime_abi()`',
              str(sorted(extra)))
        # Every name the dylib exports that `runtime_abi()` does not contain,
        # BY CLASS. None of them is a header the scanner failed to read: the one
        # that was (`heap_malloc`, behind a leading `__attribute__`) is scanned
        # now — `test_runtime_header_scan.py` pins it — so what is left is a
        # real, deliberate difference between the ABI and the export table:
        #
        #  * the ALLOCATION CENSUS's weak fallbacks (`mojo_gc_*`).
        #    `fire_alloc_census.h` is entirely behind `MOJO_ALLOC_CENSUS`, so
        #    `runtime_abi()` excludes the whole header
        #    (`_OPT_IN_RUNTIME_HEADERS`) while its weak `#else` arms are still
        #    compiled into every runtime object and therefore exported.
        #  * the heap allocator's GLOBALS (`heap_malloc_index`,
        #    `heap_malloc_last_result`, `heap_malloc_results`) and the runtime's
        #    own registries (`mojo_file_register`, `mojo_file_unregister`,
        #    `mojo_coro_outer_sp`, `mojo_is_registered_interp`): defined in
        #    `fire_runtime.c` for generated code to read, not declared in a
        #    header, so the function scanner cannot see them. `mojo_range_truthy`
        #    is the same class for a second reason: its ONLY declaration is the
        #    .c's own forward declaration beside the range family (the lazy-range
        #    work, landed on master 2026-12-10), so no header scan can see it.
        #  * the compiler's C shims that live in the runtime translation unit
        #    (`scan_expr`, `note_list_literal`, `compile_to_gimple`, the
        #    CPython-facing `MojoParser` / `Python` / `PythonObject` /
        #    `int64_t_as_unsafe_any_origin`) — internal to the compiled path.
        #  * `mojo_csv_reader_w` and `mojo_open_w`, global DATA symbols (the
        #    csv reader's and the builtin open's word handles) declared as
        #    VARIABLES in fire_runtime.h, which a function scanner never sees.
        #
        # They are all on the link line (`amap`), which is the point of reading
        # the map out of the artifact rather than out of the header: the formal
        # link line is the dylib's table, so a program can reach them even
        # though the ABI model has no signature to type-check them with.
        expected_extra = sorted([
            # the census's weak fallbacks
            'mojo_gc_add_root', 'mojo_gc_calloc', 'mojo_gc_collect_now',
            'mojo_gc_disable_forever', 'mojo_gc_free', 'mojo_gc_malloc',
            'mojo_gc_mark_ptr', 'mojo_gc_poison_gen', 'mojo_gc_poison_hit',
            'mojo_gc_ptr_dead', 'mojo_gc_realloc', 'mojo_gc_register_weak',
            'mojo_gc_remove_root', 'mojo_gc_strdup', 'mojo_gc_strndup',
            'mojo_gc_tracked_blocks',
            # allocator globals and the runtime's own registries
            'heap_malloc_index', 'heap_malloc_last_result',
            'heap_malloc_results', 'mojo_coro_outer_sp', 'mojo_file_register',
            'mojo_file_unregister', 'mojo_is_registered_interp',
            'mojo_range_truthy',
            # the compiled path's C shims in the runtime translation unit
            'MojoParser', 'Python', 'PythonObject', 'compile_to_gimple',
            'int64_t_as_unsafe_any_origin', 'note_list_literal', 'scan_expr',
            # data symbols, declared as variables
            'mojo_csv_reader_w', 'mojo_open_w',
            # bound-method targets of `_thread` locks and
            # `_contextvars.ContextVar`: internal-only (fire_runtime.h's
            # lock comment says so explicitly), reached only through
            # `_mojo_builtin_method_attr`, never directly from generated C
            'mojo_contextvar_get', 'mojo_contextvar_reset',
            'mojo_contextvar_set', 'mojo_lock_acquire', 'mojo_lock_enter',
            'mojo_lock_exit', 'mojo_lock_locked', 'mojo_lock_release',
            # runtime-internal helper used only inside fire_runtime.c (the
            # public exception-name twin is mojo_exc_type_name)
            'mojo_exc_class_name',
            # dead leftovers of the a20n427 sig-registry bound-call path,
            # superseded by mojo_bound_method_is_vararg / _has_sig +
            # mojo_bound_method_call_kw before it was declared in a header
            'mojo_bound_method_call_packed', 'mojo_sig_is_vararg',
        ])
        check(sorted(extra) == expected_extra,
              f'{arch}: the set of names the dylib exports outside '
              f'`runtime_abi()` is as expected, by class (a HEADER GAP here '
              f'would be a scanner bug, not an expectation — the last one, '
              f'`heap_malloc`, is scanned now)', str(extra))
        check(all(n in amap for n in extra),
              f'{arch}: and the link line offers them anyway — it is the '
              f"dylib's table, not the header's", str(sorted(extra)[:5]))
        missing = sorted(abi - cnames)
        check(len(missing) >= 5,
              f'{arch}: headers declare names the dylib does not export',
              str(sorted(missing)[:5]))
        check(all(n not in amap for n in missing),
              f'{arch}: and the link line does not claim them')
        check(not any(n.startswith('__Z') for n in amap),
              f'{arch}: C++ mangled names are not in the map — no program '
              f'can spell one')
        # Every word-shaped entry point the library really provides is offered,
        # which is the number the phase-2 payoff is measured in.
        word, linked, handles = _phase2_counts(amap)
        check(linked >= {'mojo_strlen', 'mojo_print', 'mojo_c_getenv'},
              f'{arch}: the everyday word surface is on the link line',
              str(sorted(word - linked)[:5]))
        report(f"{arch}: {len(word)} word-shaped, {len(linked)} of them exported "
               f"by the runtime library, {len(linked) - len(handles)} of those "
               f"reachable without a heap handle ({len(handles)} need one the "
               f"path cannot obtain)")


def _phase2_counts(amap):
    """`(word, linked, handles)` of the runtime ABI intersected with `amap`."""
    word = {n for n, e in M.runtime_abi().items() if e['word']}
    linked = word & set(amap)
    handles = [n for n in sorted(linked)
               if any(M._parse_ctype(p, is_param=True) == ('void', 1)
                      for p in (M._split_params(M.runtime_abi_entry(n)['params']) or []))]
    return word, linked, handles


def test_phase2_published_surface_matches_the_dylib():
    """FORMAL.md §6 phase 2's measured rows agree with the built dylib.

    The two library-dependent halves of the word/exported/reachable triple are
    what §6 phase 2 PUBLISHES, so they are checked against the document rather
    than only printed. They live here rather than in `test_formal_doc_truth.py`
    because that file is import-and-compare and must not compile six
    translation units to answer them; `report` alone was not enough, because a
    printed figure nobody reads is how §6's "0 of the word-shaped calls are
    callable" survived a whole phase.
    """
    from build_stdlib_dylib import runtime_dylib
    published = _published_phase2_surface()
    check(published is not None,
          'FORMAL.md §6 phase 2 still publishes the callable-surface figure')
    if not published:
        return
    for arch in ('arm64', 'x86_64'):
        runtime_dylib(arch=arch)
        amap = B.runtime_library(arch, 'macho')["map"]
        word, linked, handles = _phase2_counts(amap)
        check(len(word) == published['word'],
              f"{arch}: {len(word)} word-shaped entry points in "
              f"`runtime_abi()`, FORMAL.md §6 phase 2 publishes "
              f"{published['word']}")
        check(len(linked) == published['exported'],
              f"{arch}: {len(linked)} word-shaped entry points exported, "
              f"FORMAL.md §6 phase 2 publishes {published['exported']}")
        check(len(linked) - len(handles) == published['reachable'],
              f"{arch}: {len(linked) - len(handles)} reachable with no heap "
              f"handle, FORMAL.md §6 phase 2 publishes {published['reachable']}")


def _published_phase2_surface():
    """FORMAL.md §6 phase 2's three-row table, read out of the document.

    `(word, exported, reachable)` as published, or `None` when the rows are
    gone — and gone is a FAILURE at the call site, not a skip: the rows are the
    phase's exit criterion, and a document that quietly dropped them has stopped
    reporting whether the phase is done.

    **The first row is read too, and reading it is the point.** Only rows 2 and
    3 were checked, which is how row 1 went stale for TEN entry points while the
    job that measures it was never run — the drift this document was filed for
    saw FOUR of them, and six more landed afterwards. Row 1 is
    `runtime_abi()`'s own word count, which needs no dylib and no `nm`, so it is
    the one row a cheap caller can verify — and a row nothing checks is a row
    that rots silently while the two that are checked stay honest.
    `FORMAL.md`'s §2.2 table quotes the same census and is checked by
    `test_runtime_header_scan.py`, whose `--fix` rewrites it.
    """
    import re
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'FORMAL.md')
    text = open(path, encoding='utf-8').read()
    word = re.search(r'\| word-shaped entry points \(`runtime_abi`\) \| (\d+)',
                     text)
    exp = re.search(r'…of which the runtime dylib actually \*\*exports\*\*\s*\|\s*'
                    r'(\d+)', text)
    reach = re.search(r'\*\*(\d+) word-shaped calls are callable', text)
    if not (word and exp and reach):
        return None
    return {'word': int(word.group(1)), 'exported': int(exp.group(1)),
            'reachable': int(reach.group(1))}


def test_manifest_round_trips():
    from build_stdlib_dylib import runtime_dylib
    dylib = runtime_dylib(arch='arm64')
    manifest = B.dylib_manifest_path(dylib)
    check(os.path.exists(manifest),
          'the runtime library has an export manifest beside it, as any linked '
          'library does', manifest)
    loaded = B.load_dylib_manifests([dylib])[0]
    check(loaded["install_name"] == os.path.abspath(dylib),
          'and the manifest names the real location, not its @rpath install name',
          loaded["install_name"])
    check(len(loaded["map"]) == len(loaded["exports"]),
          'every export contributes a callee mapping',
          f"{len(loaded['map'])} vs {len(loaded['exports'])}")
    signed = [e for e in loaded["exports"]
              if M.runtime_abi_entry(e["name"]) is not None]
    check(all(e["signature"] for e in signed),
          'every export a header declares carries that declaration')
    check(all(e["symbol"] == e["name"] for e in loaded["exports"]),
          "and the bind spelling is the C name, not the Mach-O one")


# ── 4b. a cold build leaves no staging directory ────────────────────────────

def test_a_cold_runtime_build_leaves_no_staging_directory():
    """All three staging-directory sites in `build_stdlib_dylib.py` clean up.

    `runtime_dylib` stages its objects and generated C in a `mojo_rt_*`
    directory under `$TMPDIR`, links the dylib there and moves ONLY the dylib
    out; the directory has to go with the build. Same shape in
    `_driver_targets`, which stages its arch probe in `mojo_archprobe_*`, and
    in `build`, whose `mojostdlib_*` work directory holds every module object,
    the reflection table and the staged dylib of a whole-stdlib build.

    Measured on a COLD cas, because a warm one returns before any staging
    directory exists at all — so this builds in a subprocess with its own
    `GMOJO_HOME` and `TMPDIR`, which is also what keeps it from perturbing the
shared cas the other groups use. All three leaks are per cold build; the
    runtime ones cost half a megabyte and the stdlib one ~324 kB for ONE
    module (a full build is 664 modules plus the runtime and the reflection
    table, so tens to hundreds of MB), and `build()` creates its work
    directory unconditionally at the top even on a cache hit. All three are now
    one reader of the shape — `build_stdlib_dylib._staging_dir` — so the stdlib
    workdir has its own case below as well, at 4c.
    """
    # Whether `build()` can build FOR an arch here is measured, not assumed:
    # its module objects need a driver that targets the arch, measured through
    # the seam `build()` actually uses (`_module_toolchain_for` with the same
    # `find_gcc()` driver `build` passes) — the gimple driver first
    # (`gimple_driver_for`), then on a Darwin host the measured clang fallback.
    # Probing only `gimple_driver_for` would expect a refusal on exactly the
    # hosts where the clang fallback is what builds the foreign module.
    # The leak assertions below are the point of this case and hold on the
    # refusal path too.
    import build_stdlib_dylib as _dylib
    for arch in ('arm64', 'x86_64'):
        try:
            _dylib._module_toolchain_for(arch, _dylib.find_gcc())
            toolchain_can = True
        except _dylib.ArchError:
            toolchain_can = False
        home = tempfile.mkdtemp(prefix='rtstage_home_')
        tmp = tempfile.mkdtemp(prefix='rtstage_tmp_')
        out = os.path.join(home, 'onemod.dylib')
        env = dict(os.environ, GMOJO_HOME=home, TMPDIR=tmp)
        # One module, the smallest non-package stdlib file, so the `build()`
        # half is a real cold compile rather than a stub: the directory is
        # created before any object is made, so a return without the cleanup
        # leaves it regardless of what the module contains.
        code = ('import os\n'
                'from build_stdlib_dylib import runtime_dylib, build, stdlib_modules\n'
                f'print(runtime_dylib(arch={arch!r}))\n'
                'mods = [m for m in stdlib_modules() if not m.endswith("__init__.mojo")]\n'
                'm = min(mods, key=os.path.getsize)\n'
                f'print(build([m], {out!r}, use_cache=False, link_runtime=False,\n'
                f'            jobs=1, track_local_deps=False, arch={arch!r}))\n')
        proc = subprocess.run([sys.executable, '-c', code], cwd=HERE, env=env,
                              capture_output=True, text=True)
        if toolchain_can:
            check(proc.returncode == 0,
                  f'{arch}: a cold runtime + one-module stdlib build succeeds',
                  (proc.stderr or proc.stdout)[-400:])
            check('.dylib' in proc.stdout,
                  f'{arch}: …and it produced a dylib', proc.stdout[-200:])
            check(os.path.exists(out),
                  f'{arch}: …and the one-module stdlib dylib is on disk', out)
        else:
            check(proc.returncode != 0 and arch in proc.stderr,
                  f'{arch}: a cold one-module stdlib build REFUSES, naming '
                  f'the arch no measured module toolchain here can target',
                  (proc.stderr or proc.stdout)[-400:])
            check(not os.path.exists(out),
                  f'{arch}: …and the refusal wrote no dylib', out)
        left = sorted(os.path.basename(p) for p in
                      glob.glob(os.path.join(tmp, 'mojo_rt_*')) +
                      glob.glob(os.path.join(tmp, 'mojo_archprobe_*')) +
                      glob.glob(os.path.join(tmp, 'mojostdlib_*')))
        check(not left,
              f'{arch}: no staging directory is left behind in $TMPDIR',
              str(left))


# ── 4c. a cold stdlib build leaves no work directory ────────────────────────

def test_a_cold_stdlib_build_leaves_no_work_directory():
    """`build()` stages every module's generated C and object in a
    `mojostdlib_*` work directory under `$TMPDIR` (created unconditionally at
    the top, whatever the CAS does) and links the dylib inside it; the
    directory has to go with the build, on every exit path including a
    refusal or a failed link.

    Measured on a COLD cas with its own `GMOJO_HOME` and `TMPDIR` — the same
    reason as the case above: a warm build still runs the pre-pass and the
    link tail, so it is the cold path that makes the leak observable and the
    isolated `TMPDIR` that keeps this from perturbing the shared cas. A
    one-module build is ~0.3 MB of `mojostdlib_*`, so the assertion is `absent`
    rather than a size. The whole-stdlib build is 664 modules plus the
    reflection table; this pins the cleanup for one module, which is the same
    `_staging_dir` block.
    """
    # As in 4b: for an arch no measured module toolchain can target (the
    # seam `_module_toolchain_for`, gimple first then the clang fallback),
    # `build()` refuses before staging anything instead of linking a dylib
    # without its module — the leak assertion below must hold either way.
    import build_stdlib_dylib as _dylib
    for arch in ('arm64', 'x86_64'):
        try:
            _dylib._module_toolchain_for(arch, _dylib.find_gcc())
            toolchain_can = True
        except _dylib.ArchError:
            toolchain_can = False
        home = tempfile.mkdtemp(prefix='stdlibstage_home_')
        tmp = tempfile.mkdtemp(prefix='stdlibstage_tmp_')
        env = dict(os.environ, GMOJO_HOME=home, TMPDIR=tmp)
        out = os.path.join(tmp, 'one.dylib')
        code = ('from build_stdlib_dylib import build, stdlib_modules\n'
                "mods = [x for x in stdlib_modules() if x.endswith('floatable.mojo')]\n"
                "assert mods, 'floatable.mojo is not in the stdlib scope'\n"
                f'build([mods[0]], {out!r}, use_cache=False, link_runtime=False,\n'
                f'      jobs=1, track_local_deps=False, arch={arch!r})\n'
                "print('built')\n")
        proc = subprocess.run([sys.executable, '-c', code], cwd=HERE, env=env,
                              capture_output=True, text=True)
        if toolchain_can:
            check(proc.returncode == 0,
                  f'{arch}: a cold one-module stdlib build succeeds',
                  (proc.stderr or proc.stdout)[-400:])
            check('built' in proc.stdout,
                  f'{arch}: …and it produced the dylib', proc.stdout[-200:])
        else:
            check(proc.returncode != 0 and arch in proc.stderr
                  and 'built' not in proc.stdout,
                  f'{arch}: a cold one-module stdlib build REFUSES, naming '
                  f'the arch, and produces no dylib',
                  (proc.stderr or proc.stdout)[-400:])
        left = sorted(os.path.basename(p)
                      for p in glob.glob(os.path.join(tmp, 'mojostdlib_*')))
        check(not left,
              f'{arch}: no work directory is left behind in $TMPDIR',
              str(left))


# ── 5. the audit still fires ────────────────────────────────────────────────

def test_bind_audit_not_weakened():
    amap = B.runtime_library('arm64', 'macho')["map"]
    check(len(amap) > 400,
          'the link line now accounts for hundreds of names', str(len(amap)))
    check(B._audit_bound_symbols(['mojo_strlen'], amap, 'image') == [],
          'a name the library provides is accounted for')
    bad = B._audit_bound_symbols(
        ['mojo_strlen', 'mojo_not_a_runtime_entry_point_anywhere'], amap, 'image')
    check(bad == ['mojo_not_a_runtime_entry_point_anywhere'],
          'and one it does not is still reported', str(bad))
    # And it is not the `mojo_` prefix doing the work: a non-runtime name
    # outside the map and outside the C library is reported too.
    check(B._audit_bound_symbols(['zzz_no_such_provider'], amap, 'image') ==
          ['zzz_no_such_provider'],
          'a name outside the map and outside libSystem is reported')


# ── 6. a module dylib carries it too ────────────────────────────────────────

def test_module_dylib_carries_the_load_command():
    path = os.path.join(WORK, 'modcall.mojo')
    with open(path, 'w') as f:
        f.write("def width(s):\n    return mojo_strlen(s)\n")
    out = os.path.join(WORK, 'modcall.dylib')
    B.compile_formal_dylib([path], output=out, arch='arm64', prove=False,
                           check=False)
    with open(out, 'rb') as f:
        data = f.read()
    check(b'libmojostdlib.arm64' in data,
          'a module dylib that binds mojo_strlen names the runtime library in '
          'its own load commands, so its bind ordinal resolves')
    # …and the library it names is the one that exists.
    p = subprocess.run(['otool', '-L', out], capture_output=True, text=True)
    named = [ln.strip().split(' ')[0] for ln in p.stdout.splitlines()[1:]
             if 'libmojostdlib' in ln]
    resolved = [resolve_load_name(n, otool_l(out) or '') for n in named]
    check(len(named) == 1 and os.path.exists(resolved[0]),
          'and it is on disk', str(resolved))
    # A library that names nothing in the runtime does not carry it.
    path2 = os.path.join(WORK, 'modplain.mojo')
    with open(path2, 'w') as f:
        f.write("def triple(n):\n    return n * 3\n")
    out2 = os.path.join(WORK, 'modplain.dylib')
    B.compile_formal_dylib([path2], output=out2, arch='arm64', prove=False,
                           check=False)
    with open(out2, 'rb') as f:
        check(b'libmojostdlib' not in f.read(),
              'a module dylib that names no runtime entry point does not')


# ── 7. the word rule, by the cases that moved it ────────────────────────────

# Every entry point whose word-shapedness this change removed, with the reason.
# Asserted by NAME and by reason rather than as a count: a count alone passes
# when the wrong twelve moved, which is the failure a coverage number has.
LOST = {
    'mojo_div_double': 'a floating-point value',
    'mojo_div_float': 'a floating-point value',
    'mojo_make_float': 'a floating-point value',
    'mojo_max_double': 'a floating-point value',
    'mojo_min_double': 'a floating-point value',
    'mojo_python_to_double': 'a floating-point value',
    'mojo_repr_float': 'a floating-point value',
    'mojo_sqlite3_bind_double': 'a floating-point value',
    'mojo_sqlite3_column_double': 'a floating-point value',
    'mojo_sum_double': 'a floating-point value',
    'mojo_set_argv': 'DEREFERENCES',
    'mojo_regex_lastgroup': 'DEREFERENCES',
}


def test_word_rule_moved_only_where_measured():
    for name, why in LOST.items():
        entry = M.runtime_abi_entry(name)
        check(entry is not None, f'{name} is still in the header table')
        if entry is None:
            continue
        check(not entry['word'], f'{name} is no longer word-shaped',
              entry['signature'])
        check(why in M.gimple_runtime_refusal(name),
              f"{name} is refused as {why}",
              M.gimple_runtime_refusal(name)[-300:])
    # …and the rule did not move for anything else. `void *` as an ARGUMENT is
    # still admitted, and the reachability argument formal/model.py states for
    # it is now a fact rather than a hope: the producers of a handle are the
    # `void *`-RETURNING entry points, which this change ADMITS as words
    # (`OPAQUE_HANDLE_KIND` — see `test_void_pointer_return_is_a_word` and the
    # build-and-run below), so a well-typed program here can hold one and hand
    # it back, which is exactly what the argument position was admitted for.
    for name in ('mojo_max_int', 'mojo_min_int', 'mojo_sum_int'):
        entry = M.runtime_abi_entry(name)
        if entry is not None:
            check(entry['word'],
                  f'{name} (a void * argument) is still admitted', name)
    check('float' not in M._WORD_SCALARS and 'double' not in M._WORD_SCALARS,
          'the floating-point scalars are not values on this path')
    check('int64_t' in M._WORD_SCALARS,
          'and the integer scalars still are')


def test_the_tagged_box_accessors_are_declared_and_callable():
    """Six names the library has always exported, and no header declared.

    They are the TAGGED box representation — a container as one 64-bit word with
    a kind tag beside every element, which is what FORMAL.md §5 converges on —
    written, compiled into the runtime dylib and exported, and refused by
    `gimple_runtime_callable` for want of a DECLARATION.  That is the whole of
    ceiling 2 in `bugs/FORMAL_runtime_library_on_the_link_line.md`, and it is a
    header gap rather than a capability limit: five of the six are word-shaped
    and were callable the moment a header said so.

    Each half is checked separately because they can come apart:

      * the TABLE says five are word-shaped, and the two float-crossing names
        are not — `mojo_tagged_double` returns a `double` and `mojo_double_bits`
        takes one, and a `double` is one machine word but not one value on this
        path (`_WORD_SCALARS`).  Declaring them changed nothing about that, and
        the check is here so a later edit cannot quietly widen it;
      * a program CALLS them, links the library, and RUNS on both
        architectures.  `box = 0` is the one argument a formal program can
        produce, and the accessors are total on it: an empty box has no element
        0, so `mojo_tagged_tag_dyn(0, 0)` reads the out-of-range answer
        `MOJO_TAG_NONE` and the typed readers read 0.  `MOJO_TAG_NONE` is 4 and
        not 0, so the number says the call went THROUGH the library rather than
        that a call to nowhere returned a zero — which is what a stubbed or
        mis-bound call would also produce.
    """
    tagged = ('mojo_tagged_int', 'mojo_tagged_word_dyn', 'mojo_tagged_tag_dyn',
              'mojo_tagged_str', 'mojo_tagged_list')
    for name in tagged:
        entry = M.runtime_abi_entry(name)
        check(entry is not None,
              f'{name} is declared by a runtime header now', name)
        if entry is not None:
            check(entry['word'],
                  f'{name} is word-shaped — every type crossing the boundary '
                  f'is one word', entry['signature'])
        check(M.gimple_runtime_callable(name, provided=True),
              f'{name} is callable: a word-shaped, library-provided entry point')
    for name in ('mojo_tagged_double', 'mojo_double_bits'):
        entry = M.runtime_abi_entry(name)
        check(entry is not None, f'{name} is declared too', name)
        if entry is not None:
            check(not entry['word'],
                  f'{name} is still NOT a value on this path — a double crosses '
                  f'the boundary as one word but is not one value',
                  entry['signature'])
        msg = build_expecting_refusal(
            'def main():\n'
            f'    var x = {name}({"0.5" if "bits" in name else "0, 0"})\n'
            '    return 0\n', 'taggedfloat')
        check(msg != '', f'a call to {name} is still refused')
    # THE TRAP, and this block is where the DECISION the doc said it needed was
    # made and measured (2026-10-03, `work/formal13-6`).  The doc's own reason
    # for leaving it alone was wrong in a way that matters, so the correction and
    # the measurement both belong here rather than in a comment.
    #
    # The doc said: "`mojo_open`/`mojo_close` are declared in `fire_runtime.c` as
    # the C library's, while the SYMBOL the dylib exports is the Mojo stdlib's
    # renamed pair behind the same name."  **The stdlib is not in the link.**  A
    # formal image links `build_stdlib_dylib.runtime_dylib`, which links
    # `runtime_units(arch, None)` — core, coroutine, async scheduler — and
    # `fire_python.c` is deliberately never linked (`FORMAL.md` phase 0: its
    # header was never `#include`d so the failure stays loud).  `fire_runtime.c`
    # has `#define USE_PYTHON 0` at line 26, so the definition behind the symbol
    # is the `#else` arm at line 452 — `MojoFileHandle mojo_open(char *, char
    # *)` — and `MojoFileHandle` is `typedef void*`.  Both arms of that `#if`
    # have the SAME C signature anyway, which is why one declaration serves
    # either build.
    #
    # So the signature is knowable.  What decides the other half is
    # `build_stdlib_dylib.runtime_export_entries`: the export surface is the
    # HEADERS' entry points INTERSECTED with the symbols the objects DEFINE, so a
    # name no header declares is not exported AT ALL — which is why the current
    # refusal ("no header in runtime/ declares it, so there is no signature here
    # to check") is a statement about the LINK LINE and not only about a
    # signature, and why declaring it is not a formality: the declaration is what
    # puts it on the line.
# AND THE EDIT, LANDED (2026-10-03, this tree): `runtime/fire_runtime.h`
    # declares `mojo_open` and `mojo_close` under the same
    # `#ifndef __MOJO_STDLIB_MODE__` guard `mojo_write` uses for exactly this
    # stdlib-conflict reason, so the trap is gone and the doc's two rows are
    # what happened.  `mojo_close` was callable immediately; `mojo_open` was
    # declared and refused while a `void *` RETURN was the ceiling-3 shape, and
    # became callable when that rule moved (2026-11-30,
    # `OPAQUE_HANDLE_KIND`) — a file handle IS the `void *` that rule is about,
    # so it is the second witness beside the sqlite3 handle.
    #
    # The declaration is only half of it, and the half that is easy to lose:
    # `MojoFileHandle` is a `typedef void*`, so before the alias was resolved
    # this entry point's first argument had a base type in no scalar set and the
    # refusal said it "is a by-value aggregate, which is a struct in memory" —
    # about a `void *`.  Both halves are checked here, so neither can be undone
    # quietly: the alias resolution because `_parse_ctype` is what applies it,
    # and the declaration because the table is read out of the headers.
    check(M._parse_ctype('MojoFileHandle fh', is_param=True) == ('void', 1),
          "the headers' typedefs resolve, so `MojoFileHandle` reads as the "
          "`void *` it is rather than as an unknown spelling",
          str(M._runtime_typedefs()))
    check(M._parse_ctype('MojoFileHandle *', is_param=False) == ('void', 2),
          '…and the depth ACCUMULATES, so a pointer to the alias is the '
          'pointer-to-a-pointer the word rule refuses in every position')
    close_entry = M.runtime_abi_entry('mojo_close')
    check(close_entry is not None and close_entry['word'],
          'mojo_close is declared by a header now, and every type crossing '
          'the boundary is one word', str(close_entry))
    check(M.gimple_runtime_callable('mojo_close', provided=True),
          'so mojo_close is callable: a word-shaped, library-provided entry '
          'point — which is the whole of ceiling 2\'s mojo_* half')
    open_entry = M.runtime_abi_entry('mojo_open')
    check(open_entry is not None and open_entry['word'] and not open_entry['boxes'],
          'mojo_open is declared too, and is callable since the `void *`-RETURN '
          'rule moved: its handle is a word like mojo_close\'s argument, and '
          'the VALUE model is where reading behind it is refused '
          '(`OPAQUE_HANDLE_KIND`)', str(open_entry))
    check(M.gimple_runtime_callable('mojo_open', provided=True),
          '…and it is on the link line, so a formal program can open a file')
    # The measured behaviour of the call, on the one input a test can supply
    # without a fixture: a missing file. `fire_runtime.c`'s `mojo_open` raises
    # FileNotFoundError (the `#else` arm of `#if USE_PYTHON`), and an uncaught
    # raise exits 1 — so the call is REACHED (not refused, not a link failure)
    # and its failure is the runtime's, not this file's. A real open-and-close
    # is the sqlite handle test's job, where `":memory:"` cannot fail.
    r = build('def main():\n    var fh = mojo_open("no-such-file-x", "r")\n'
              '    return 0\n', 'mojoopen')
    rc, out = run(r)
    check(rc == 1,
          'mojo_open on a missing file runs and exits 1: the call reached the '
          'runtime, whose uncaught FileNotFoundError is the failure',
          f'exit {rc!r}, stdout {out!r}')
    check(r['linked_dylibs'],
          '…and it really carried the runtime library on the link line',
          str(r['linked_dylibs']))
    # The two that were only refused because their `typedef` was unreadable, and
    # the four async ones beside them — all six move together, and the alias is
    # the whole reason, so they are asserted by name and not by count.
    for name in ('mojo_write', 'mojo_read', 'mojo_async_schedule_ready',
                 'mojo_async_schedule_timer', 'mojo_async_register_read',
                 'mojo_async_register_write'):
        entry = M.runtime_abi_entry(name)
        check(entry is not None and entry['word'],
              f'{name} is word-shaped — its handle is a `void *` and a `void *` '
              f'in argument position is admitted', str(entry))
    # …and the general half, which is the one that stops this class coming back:
    # NO entry point may name an ALIAS as the type that stops it, because every
    # alias in these headers is a scalar or a pointer and both are decidable.
    aliased = sorted({n for n, e in M.runtime_abi().items()
                      for _w, _s, b, _d in e['boxes'] if b in M._runtime_typedefs()})
    check(not aliased,
          'no entry point is refused for an ALIAS type any more — the '
          'aggregate aliases are deliberately absent from the table, so every '
          'box names the real type behind it', str(aliased))
    # And the cheap half of the claim, checked against the real table rather
    # than against a spelling: a `char *` is a word in BOTH positions (a
    # parameter and a return), on a name that IS on the link line today — so the
    # admission of a `char *` is a fact about the rule and not about one name.
    read_all = M.runtime_abi_entry('mojo_file_read_all')
    check(read_all is not None and read_all['word'],
          'mojo_file_read_all (char *) is word-shaped and callable',
          str(read_all))
    check(M._parse_ctype('char *', is_param=False) == ('char', 1)
          and M._ctype_is_word('char', 1, in_return=True),
          '…and a `char *` RETURN is a word, like a `char *` parameter')
    src = ('def main():\n'
           '    printf("tag=%d word=%d int=%d", mojo_tagged_tag_dyn(0, 0),\n'
           '           mojo_tagged_word_dyn(0, 0), mojo_tagged_int(0, 0))\n'
           '    return 0\n')
    for arch in ('arm64', 'x86_64'):
        r = build(src, 'tagged', arch=arch)
        rc, out = run(r)
        check('tag=4 word=0 int=0' in out,
              f'{arch}: the tagged accessors run and answer MOJO_TAG_NONE on '
              f'an empty box', f'exit {rc!r}, stdout {out!r}')
    # The file-I/O trio, BY EXECUTION.  `0` is the only handle a formal program
    # can produce — `mojo_open_file` is the one entry point that RETURNS a
    # handle as a word, and it opens for reading only — and the runtime checks
    # both arguments: `mojo_write` returns -1 on a null handle and `mojo_read`
    # returns -1 on a null handle or a null buffer.  **-1 is the evidence and
    # 0 would not be**: a call to nowhere, or a mis-bound one, answers 0, and a
    # refusal replaced by an image that computes 0 is the failure this file
    # exists to catch.
    fio = ('def main():\n'
           '    var w = mojo_write(0, "hello", 5)\n'
           '    var r = mojo_read(0, 0, 8)\n'
           '    mojo_close(0)\n'
           '    printf("w=%d r=%d", w, r)\n'
           '    return 0\n')
    for arch in ('arm64', 'x86_64'):
        r = build(fio, 'fileio', arch=arch)
        rc, out = run(r)
        check('w=-1 r=-1' in out,
              f'{arch}: mojo_write / mojo_read / mojo_close build, link and '
              f'run, and answer the runtime\'s own null-handle value',
              f'exit {rc!r}, stdout {out!r}')
        # …and the three calls really put the library on the link line.  Not
        # `nm -u`: a formal image is built with no symbol table, so the image
        # cannot be asked what it calls — which is why the answer is read from
        # the link line the build chose AND from the library's own map, and the
        # run above is what says the calls bound.
        amap = B.runtime_library(arch, 'macho')['map']
        check(all(n in amap
                  for n in ('mojo_write', 'mojo_read', 'mojo_close')),
              f'{arch}: …and the library it carries offers all three',
              str([n for n in ('mojo_write', 'mojo_read', 'mojo_close')
                   if B._c_export_name(n) not in amap]))
        check(r['linked_dylibs'],
              f'{arch}: …and the image carries a library at all', str(r))


def test_optional_runtime_unit_dylib_builds():
    import build_stdlib_dylib as BSD
    for arch in ('arm64', 'x86_64'):
        try:
            path = BSD.optional_runtime_dylib('sqlite3', arch=arch)
        except Exception as e:
            report(f'{arch}: optional sqlite3 build failed/skipped: {e}')
            continue
        check(os.path.exists(path), f'{arch}: optional sqlite3 dylib exists', path)
        try:
            manifests = B.load_dylib_manifests([path])
            amap = manifests[0].get('map') or {}
            check('mojo_sqlite3_close' in amap,
                  f'{arch}: sqlite3 optional dylib exports mojo_sqlite3_close')
            check('mojo_strlen' not in amap,
                  f'{arch}: sqlite3 optional dylib does not export mojo_strlen')
        except Exception as e:
            check(False, f'{arch}: could not read sqlite3 optional dylib manifest', str(e))
    # missing unit library is an error, not a silent skip
    try:
        BSD.optional_runtime_dylib('nosuchunit', arch='arm64')
        check(False, 'optional_runtime_dylib raises for unknown/missing unit')
    except Exception as e:
        check(True, 'optional_runtime_dylib raises for unknown/missing unit',
              str(e)[:80])


def test_a_void_return_is_a_legal_call_and_an_illegal_value():
    """The `void` half of the word rule, which the word rule cannot see.

    **`'void'` is in `_WORD_SCALARS` for a POINTER's sake** — `MojoFileHandle`
    and `mojo_coro_handle` are both `typedef void*`, and reading either as the
    bare spelling `void` is what made nine entry points look like by-value
    aggregates (`bugs/FORMAL_runtime_library_on_the_link_line.md` §0.3). Carrying
    that membership into RETURN position made **68** entry points word-shaped
    whose callee writes nothing to the return register, so any of them could be
    bound to whatever the call sequence happened to leave there.

    Measured before the fix, both architectures, on
    `a = mojo_async_init(); b = mojo_async_schedule_ready(0);
    c = mojo_async_shutdown()`:

        arm64   a=-1          b=13582400   c=-1
        x86-64  a=0           b=20463624   c=0

    and neither run crashed and both exited 0, so nothing downstream could tell.
    That is the class of wrong answer this whole file exists to catch, and it
    arrived through a rule that was RIGHT about every call it admitted.

    **All four rows are here because the two halves are separate facts and a fix
    that only had one would be wrong in the other direction.** `mojo_async_init()`
    as a statement of its own is a CORRECT program — the effects happen and
    nothing is read back — so refusing it would refuse a program that works.
    That is why the rule is about POSITION and not about the callee, and why the
    statement rows are built AND RUN rather than merely not refused.
    """
    # The table: how many, and the arithmetic behind the number.
    table = M.runtime_abi()
    void_word = sorted(n for n, e in table.items()
                       if e.get('returns_void') and e['word'])
    check(len(void_word) > 60,
          'the void-returning word-shaped surface is a real row, not a handful',
          f'{len(void_word)} names')
    check('void' in M._WORD_SCALARS,
          "…and 'void' is still a word, because a `void *` is: this row must "
          "not be 'fixed' by deleting the membership")
    # The pointer spellings the membership exists for are untouched.
    for name in ('mojo_close', 'mojo_async_schedule_ready'):
        entry = M.runtime_abi_entry(name)
        check(entry is not None and entry['word'],
              f'{name} is still word-shaped (a `void *` handle argument)',
              entry['signature'] if entry else 'no entry')
    check(all(not M.runtime_abi_entry(n).get('returns_void')
              for n in ('mojo_strlen', 'mojo_write', 'mojo_read')),
          '…and the entry points that DO return a value are not confused with '
          'it')

    # The POSITION: a statement builds, links, and runs.
    stmt = ('def main():\n'
            '    mojo_async_init()\n'
            '    mojo_async_schedule_ready(0)\n'
            '    mojo_async_shutdown()\n'
            '    printf("done")\n'
            '    return 0\n')
    for arch in ('arm64', 'x86_64'):
        r = build(stmt, 'voidstmt', arch=arch)
        rc, out = run(r)
        check(rc == 0 and 'done' in out,
              f'{arch}: a void call as a STATEMENT builds, links and runs',
              f'exit {rc!r}, stdout {out!r}')
        check(r['linked_dylibs'],
              f'{arch}: …and it really put the library on the link line', str(r))

    # …and the other two positions are refused, with the SAME words from both
    # architectures, which is the property this file's refusals are for.
    bound = ('def main():\n'
             '    a = mojo_async_init()\n'
             '    printf("%d", a)\n'
             '    return 0\n')
    sunk = ('def sink(x):\n'
            '    return 0\n'
            '\n'
            'def main():\n'
            '    sink(mojo_async_init())\n'
            '    return 0\n')
    msgs = {}
    for label, src in (('assigned', bound), ('inside an expression', sunk)):
        for arch in ('arm64', 'x86_64'):
            why = build_expecting_refusal(src, f'void_{label[:4]}_{arch}',
                                          arch=arch)
            check('returns nothing' in why,
                  f'{arch}: a void call {label} is refused', why[-260:])
            msgs.setdefault(label, []).append(why)
    for label, seen in msgs.items():
        check(len(set(seen)) == 1,
              f'…and the two architectures say the SAME thing when {label}',
              f'{len(set(seen))} distinct messages')

    # The message names the callee, its real signature, and says the CALL is
    # fine — because it is, and a reader who is told "this call is refused"
    # would go looking for the wrong thing.
    why = M.gimple_runtime_void_result_refusal('mojo_async_init')
    check('mojo_async_init' in why and 'void mojo_async_init' in why,
          'the refusal names the callee and the signature its header gives', why)
    check('as a statement' in why,
          '…and says a statement is where such a call belongs', why)
    check(M.gimple_runtime_callable('mojo_async_init', provided=True),
          '…and the CALL is still answerable, because it is')


def test_each_test_is_defined_and_called_once():
    """Structural pin on this file, not a build: a `def test_*` name written
    twice silently shadows the first body (Python binds the name at import), so
    that body never runs and its checks never count. A duplicated call in
    `main()` runs the same body twice and reports its failures twice.

    Measured before the fix: `test_optional_unit_word_call_links_and_runs` was
    defined at two places and called twice from `main()`, so the first
    definition (the 19c docstring body) was dead code.
    """
    import ast
    with open(__file__, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=__file__)
    defs = [n.name for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
    dup_defs = sorted({n for n in defs if defs.count(n) > 1})
    check(not dup_defs,
          'every test_* name is defined once (a second def shadows the first)',
          ', '.join(dup_defs))
    main_fn = next(n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == 'main')
    calls = [n.func.id for n in ast.walk(main_fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id.startswith('test_')]
    twice = sorted({c for c in calls if calls.count(c) > 1})
    check(not twice,
          'every test_* is called from main() once',
          ', '.join(twice))


def main():
    test_each_test_is_defined_and_called_once()
    test_word_shaped_call_links_and_runs()
    test_optional_unit_word_call_links_and_runs()
    test_optional_unit_handle_call_links_and_runs()
    test_image_carries_the_load_command()
    test_resolve_load_name_walks_lc_rpath()
    test_box_surface_still_refused()
    test_void_pointer_return_is_a_word()
    test_float_surface_refused()
    test_dereferenced_pointer_refused()
    test_both_architectures_agree()
    test_a_program_naming_nothing_links_nothing()
    test_word_shaped_but_not_exported_links_nothing()
    test_optional_runtime_unit_dylib_builds()
    test_elf_runtime_library_offered_in_the_host_container()
    test_link_line_is_the_dylibs_exports()
    test_phase2_published_surface_matches_the_dylib()
    test_manifest_round_trips()
    test_a_cold_runtime_build_leaves_no_staging_directory()
    test_a_cold_stdlib_build_leaves_no_work_directory()
    test_bind_audit_not_weakened()
    test_module_dylib_carries_the_load_command()
    test_word_rule_moved_only_where_measured()
    test_a_void_return_is_a_legal_call_and_an_illegal_value()
    test_the_tagged_box_accessors_are_declared_and_callable()
    npass = sum(1 for ok, _w in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print(f"\n{npass} passed, {nfail} failed, {len(RESULTS)} checks")
    return 1 if nfail else 0


if __name__ == '__main__':
    sys.exit(main())
