#!/usr/bin/env python3
"""dangling_doc_refs.py -- every `bugs/<name>.md` this tree cites that is not
in `bugs/`.

CLAUDE.md deletes a bug doc when the bug is fixed, rather than leaving it
behind with a Status history: a fixed bug still listed is indistinguishable
from an open one to whoever reads the queue next. That is the right rule and
it has a cost this tool exists to measure — every citation of a deleted doc
becomes a reference to nothing, in a file that exists to be believed. The
first instance found (commit c1494d989)
was a test file's module docstring, which is documentation a reader trusts
sending them to a file that is not there.

The walk is over `.md`, `.py`, `.mojo` and `.lean`, and it reuses
`checked_run.is_derived_dir`
rather than keeping a second list of "not part of the repo", for the reason
that function's docstring gives: two lists are two answers to "what is a file
in this repo", and they eventually disagree.

    python3 tools/dangling_doc_refs.py            # the census, by doc name
    python3 tools/dangling_doc_refs.py --by-file  # by citing file
    python3 tools/dangling_doc_refs.py --json     # machine-readable
    python3 tools/dangling_doc_refs.py --ratchet  # only REGRESSIONS vs the baseline
    python3 tools/dangling_doc_refs.py --write-baseline   # regenerate it
    python3 tools/dangling_doc_refs.py --stale      # only the disagreeing verdicts

THE OTHER HALF, which this tool now also answers: a citation that RESOLVES and is
still FALSE about the tree. `stale_verdicts` below reports a `bugs/` document
whose verdict TABLE disagrees with the committed ledger of those verdicts
(`tools/formal_proof_census_baseline.json`). Reported, never failed on, for
`BARE_REF`'s reason: a verdict table is prose-adjacent, and a branch that fixes
one must be able to move it without a ledger.

Exit code is 1 when anything dangles, 0 when nothing does, so this can become
a hook without being edited first. It is NOT wired into any bucket, and the
reason is the measurement rather than taste: on 2026-10-01 it found 335
citations across 126 deleted names, and two thirds of them are inside
`fire_compiler.py`, `gimple_codegen.py`, `formal/` and `mojo/` — files that
belong to whichever worker owns that area, not to whoever fixes the prose. A
`check()` over the whole corpus would go red on every one of those branches for
something it did not do, and a red check is indistinguishable from a real
regression. The census is a CAMPAIGN, so it is reported as one.

THE RATCHET is what that reasoning left missing, and it is the one shape that
works over a corpus nobody can clear in one commit: `--ratchet` compares each
file against a per-file ceiling in `tools/dangling_refs_baseline.py` and fails
only when a file GAINS citations. That is green on arrival (every entry is the
observed count), so it is a check a developer runs and a gate can hold; it goes
red when someone deletes a bug doc whose name thirty files still cite, or adds
a citation of one, and the fix is the one-line prose rewrite; and it can never
go red for a branch that only fixed citations, because a file that lost them is
below its ceiling. `--write-baseline` regenerates the ceilings after a sweep
and prints what moved, so the ledger is regenerated rather than hand-edited.

**THE RATCHET NOW COVERS THE BARE CLASS TOO**, in its own second table, and that
is the one decision here that was left open on purpose. `BARE_REF`'s comment
used to say a bare citation is reported and "deliberately NOT in the ratchet",
and gave the reason: the ledger "would have to bless every existing sentence".
The reason has since stopped holding, and what replaced it is in this file:
`bare_find` skips any line carrying the `deleted_convention` words, so a
sentence ABOUT a deleted doc is not counted as one that needs it. That is the
convention the objection asked for, and it has been in the finder all along —
the objection was made when the finder had no convention, so the two were never
in the same state.

What it cost to leave the class out is now on the record four times over
(`the surviving-citation bug`): a bug doc was deleted with
its fix, and three documents kept citing it by bare stem — a census row, a
per-stem table row and a prose pointer — while `--ratchet` was GREEN, because a
citation spelled without `bugs/` was invisible to it. A check that cannot see the
commonest spelling of the thing it checks is not a check of that thing, and
`BARE_BASELINE` is the second table that makes it one. The two tables are
separate because the two classes are: `doc/ELABORATION.md` is a real document
cited bare by four files and must never be a ceiling, while the same spelling
of a document that is nowhere in the tree must be.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import checked_run  # noqa: E402  — after the sys.path line that finds it

# A `bugs/` path, with the optional subdirectory the tree uses (`hard/`, and
# one `consolidated/`), and the `:` of a FANOUT ITEM doc — the spelling the
# gate ledger auto-files for a fanout's items and `tools/suite.py`'s `_split`
# keys on. Without the `:` in the class those citations were extracted by
# nothing: a per-item doc could be cited with no census row, no ceiling and no
# `--ratchet` failure (measured 2026-12-12; the finding doc that reported it
# is deleted with this fix). The character class is deliberately narrow — no
# spaces, no shell metacharacters — because a wider one starts matching prose
# that merely mentions the directory.
REF = re.compile(r'bugs/((?:hard/|consolidated/)?[A-Za-z0-9_][A-Za-z0-9_./+:-]*'
                 r'\.md)')
# `.mojo` joined `.md`/`.py` on 2026-12-15: a formal example's comment prose
# cites a bug doc as readily as a Python comment does, and the walk's
# "dangling citations can only shrink" claim was false for a file class it
# never read. The parked-path guard already scanned `.mojo` through
# `candidates(suffixes=...)`; the default suffix set is now the same answer.
# `.lean` joined on 2026-12-15 for the same reason: `lib/*.lean` comment
# prose cites bug docs the same way, and 23 prefixed plus one bare
# citations of deleted docs across six `lib/` files were invisible to the
# census and the ratchet until this widening retargeted them to prose
# naming each bug. The parked-path guard already scanned `.lean` through
# `candidates(suffixes=...)`; the default suffix set is now the same
# answer.
SUFFIXES = ('.md', '.py', '.mojo', '.lean')

# A `bugs/` path wrapped across physical lines: the first line ends inside
# the path and the basename tail sits on the next line, behind whatever
# comment leader (`#`, `//`, `--`, `*`, `>`) that line carries. Read one
# physical line at a time -- as every walk here used to -- such a citation
# is invisible in both classes: no complete path on the first line for
# `REF`, and only the tail on the second, which the BARE walk can then
# mistake for a standalone citation when the tail starts with enough
# uppercase characters to match `BARE_REF`. `_logical_groups` below is the
# one join every walk reads through (`find`, `bare_find`'s wrapped-tail
# skip, `stale_parked_citations`, `sanitize_text`), so the census, the
# ratchet and the sanitizer cannot drift into different answers about
# whether a wrapped citation exists.
_PARTIAL_REF_TAIL = re.compile(
    r'(?<![\w./-])bugs/[A-Za-z0-9_./+:-]*$')
_CONT_PREFIX = re.compile(r'^[ \t]*(?:(?:#|//|--|\*|>)[ \t]*)?[`\'"]?')
# The first character of a continuation line that can be the next fragment
# of the path -- the same charset `REF` admits inside the path, `.`
# included for a wrap that lands right before the `.md`.
_PATH_HEAD = re.compile(r'[A-Za-z0-9_./+:-]')

# A BARE citation: a bug-doc stem with no `bugs/` in front of it. This is the
# second spelling of the same reference and the ratchet above could not see it,
# which is why a whole class of dangling citations survived: the tool's `REF`
# requires the `bugs/` prefix, so a comment that wrote
# `FORMAL_dataclass_partial_construction` with no directory — which is how all
# eleven sites in `formal/` and its tests were written, and how the survey at
# the arm64 instruction-coverage survey still cites its deleted bit-test
# doc — was invisible to a census whose entire job is to find those.
#
# It is a SEPARATE class rather than a second regex over one list, because the
# two cannot be told apart by the reader: a bare stem is only a citation if no
# file of that name exists ANYWHERE in the tree, and `doc/ELABORATION.md` and
# `doc/MODULE_CACHE_DESIGN.md` are cited bare by four files each and are real.
# So the resolution is by EXISTENCE, not by spelling: the name counts as a
# citation when `bugs/<stem>.md` is absent AND no `.md` of that basename exists
# anywhere in the repository.
#
# **It is IN THE RATCHET, in `BARE_BASELINE`, and that is the fix rather than a
# second census.** It used to be reported and excluded, on the reasoning that a
# ledger "would have to bless every existing sentence" — which was true when it
# was written and stopped being true when the `deleted_convention` skip above
# landed: a line that says the doc was deleted is not counted, so there IS a
# convention separating the historical "was X, deleted" sentences from a new
# citation, and the ledger is seeded from the census by `--write-baseline` like
# the prefixed one. What the exclusion bought was four stranded citations of a
# deleted document with `--ratchet` green throughout
# (`the surviving-citation bug`), which is the failure
# mode this file exists to end.
#
# The number it printed was an OVER-COUNT until 2026-10-05 — 272 where the truth
# was 208 — because the existence test was inverted for bug docs themselves; see
# `bare_find`'s docstring. Read the census as 208 across 120 names on this tree,
# and treat any larger figure quoted in a `bugs/` document as pre-fix.
BARE_REF = re.compile(r'(?<![/\w.-])([A-Z][A-Za-z0-9_]{4,})\.md\b')

# The ratchet's ledger. A `.py` and not a JSON so that the two entries which
# need a WHY — the deliberate self-referential fixtures in `test_suite.py` —
# can carry it next to the number.
BASELINE_PATH = os.path.join(HERE, 'dangling_refs_baseline.py')


def existing_docs(root=None):
    """Every `bugs/**.md` path under `root` (default: this tree), relative to it."""
    root = ROOT if root is None else root
    out = set()
    for dirpath, dirnames, filenames in os.walk(os.path.join(root, 'bugs')):
        dirnames[:] = sorted(d for d in dirnames
                             if not checked_run.is_derived_dir(d))
        for name in sorted(filenames):
            if name.endswith('.md'):
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                out.add(rel.replace(os.sep, '/'))
    return out


def candidates(suffixes=SUFFIXES):
    """Every citation-bearing tracked file (`.md`, `.py`, `.mojo`, `.lean`)
    in the repo, as root-relative paths, with the derived directories
    dropped.

    `suffixes` lets a caller ask a narrower question than the dangling
    walk's corpus (the parked-path guard passes its own set,
    `stale_parked_citations`); the default is the walk's corpus.

    TRACKED files, which is `git ls-files` rather than a directory walk, and the
    reason is portability of the ratchet below. This tree is worked in from
    several dozen git worktrees at once and each carries scaffolding of its own
    — this worktree alone has an untracked `TASK.md` that names two bug docs and
    a `work.log`. A ledger generated from a filesystem walk would carry those
    numbers, the same branch checked out in a worktree without them would go
    red, and a check that answers differently for two checkouts of one commit
    is not a check. `checked_run.is_derived_dir` still drops `build/` and the
    dot-directories, because `git ls-files` lists a tracked file under
    `__pycache__/` like any other and those are not inputs either.

    Falls back to the directory walk, with a warning, if git cannot answer —
    the census is still true, it just cannot distinguish this worktree's
    scaffolding from the repository's files.

    BOTH paths drop `SELF_PATH`. The fallback used to drop only the derived
    directories, so an export of a commit with no `.git` (which takes the
    fallback) scanned the LEDGER as if it were a citer: the ledger's whole
    content is the names of deleted docs other files still cite, so it looks
    like a file that cites every one of them and `--ratchet` reports the
    commit's own ledger as fresh gains. That is two answers for two copies of
    one commit, the failure class this file's module docstring names. The
    exclusion belongs to the question ("which files can CITE a doc"), not to
    the way the file list was produced.

    BOTH paths also drop every path in `FIXTURE_EXEMPTS`: files whose doc
    paths are synthetic DATA for the code under test, not citations, so the
    file cannot cite a doc in the sense this walk asks about. The exemption
    is applied here rather than in each walk so the prefixed, bare and
    stale-verdict walks cannot drift into different answers about which
    files are citers — one implementation, as with `SELF_PATH` above.

    BOTH paths also drop every path under `PARKED_CITER_PREFIX`
    (`bugs/xhard/`): parked cold-resume records are frozen snapshots, not
    live citers — see the constant's comment for the measurement and for
    why the exclusion cannot hide a live gain.
    """
    import subprocess
    try:
        ls = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT,
                            capture_output=True, text=True, timeout=60,
                            errors='replace')
        if ls.returncode == 0 and ls.stdout:
            # `set`: an UNMERGED path (a conflict resolved but not yet
            # `git add`ed) is listed once per index stage, and a file is one
            # citer however the index describes it — see the regression test
            # `UnmergedPathIsCandidateOnce`.
            names = {n for n in ls.stdout.split('\0') if n.endswith(suffixes)}
            return [n.replace(os.sep, '/') for n in sorted(names)
                    if n.replace(os.sep, '/') != SELF_PATH
                    and n.replace(os.sep, '/') not in FIXTURE_EXEMPTS
                    and not n.replace(os.sep, '/').startswith(
                        PARKED_CITER_PREFIX)
                    and not any(checked_run.is_derived_dir(part)
                                for part in n.replace(os.sep, '/').split('/'))]
        print(f'warning: `git ls-files` exited {ls.returncode}; walking the '
              f'filesystem instead, so this run also sees untracked files',
              file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'warning: `git ls-files` unavailable ({type(e).__name__}: {e}); '
              f'walking the filesystem instead, so this run also sees untracked '
              f'files', file=sys.stderr)
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames
                             if not checked_run.is_derived_dir(d))
        for name in sorted(filenames):
            if name.endswith(suffixes):
                rel = os.path.relpath(os.path.join(dirpath, name), ROOT)
                rel = rel.replace(os.sep, '/')
                if rel != SELF_PATH and rel not in FIXTURE_EXEMPTS \
                        and not rel.startswith(PARKED_CITER_PREFIX):
                    out.append(rel)
    return out


def all_markdown_basenames(root=None):
    """Every `.md` basename anywhere in the repository under `root` (default:
    this tree), for the bare check.

    One walk rather than a per-candidate `os.path.exists`, because a candidate
    that resolves is the common case on a tree with `doc/` full of design notes
    and this is the instrument that has to stay cheap enough to run in the
    census. Derived directories are dropped by the same rule as everything else
    here (`checked_run.is_derived_dir`).
    """
    root = ROOT if root is None else root
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if not checked_run.is_derived_dir(d) and d != '.git')
        for name in filenames:
            if name.endswith('.md'):
                out.add(name)
    return out


def _ends_mid_path(line):
    """True when `line` ends inside a `bugs/` path rather than at its `.md`.

    The fragment is the trailing `bugs/...` run, and a fragment that
    already carries its `.md` is complete however the sentence ends it --
    a `.md` followed by the sentence-closing `.` is complete, and that
    trailing `.` is in the fragment charset, so testing only the last
    four characters called that mid-path and joined the next sentence
    onto it. A path is complete at its `.md` and nothing after the `.md`
    is path, so `.md` anywhere in the fragment is the test; the wraps
    this joins land before the `.md` suffix is reached.
    """
    m = _PARTIAL_REF_TAIL.search(line.rstrip())
    return bool(m) and '.md' not in m.group(0)


def _logical_groups(lines):
    """Groups of physical lines joined where a `bugs/` path wraps.

    Yields `(start, end, joined)` -- the group's 0-based half-open index
    range into `lines` and the lines read as one, with trailing whitespace
    dropped and each continuation line's comment leader (and one optional
    backtick/quote) stripped by `_CONT_PREFIX`, so the fragment on the
    next line lands directly against the fragment this line ends with.
    A group keeps growing while the joined text still ends mid-path --
    paths wrap twice on this tree -- and stops at a blank or otherwise
    non-path continuation, which is what keeps a directory mention at the
    end of a line (`bugs/`, `bugs/hard/`) from swallowing the next line
    when that line opens with a parenthesis instead of path characters.
    A group of one is the line itself, rstripped.
    """
    i = 0
    while i < len(lines):
        start = i
        joined = lines[i].rstrip()
        i += 1
        while _ends_mid_path(joined) and i < len(lines):
            tail = lines[i][_CONT_PREFIX.match(lines[i]).end():]
            if not tail or not _PATH_HEAD.match(tail):
                break
            joined += tail.rstrip()
            i += 1
        yield start, i, joined


def _logical_lines(lines):
    """`(lineno, joined)` per `_logical_groups` group, 1-based at the
    group's first physical line -- where a wrapped citation is reported,
    since that is the line a reader fixing it opens."""
    for start, _end, joined in _logical_groups(lines):
        yield start + 1, joined


def bare_find(skip=()):
    """(by_doc, by_file) for every BARE reference to a doc that is nowhere.

    Skip a candidate when the name is a bug doc that EXISTS, when a `.md` of
    that name exists anywhere in the tree (`doc/`, the repo root, or beside the
    citing file), and when the citing line already says the doc was deleted —
    the three historical conventions `bugs/DOCS_deleted_bug_doc_still_cited_in_
    three_places.md` §2 established, which are what keeps a sentence that is
    *about* a deleted doc from being counted as one that *needs* it.

    **The existence test was INVERTED for bug docs until 2026-10-05**, and it is
    worth writing down because the number it produced was quoted as a census in
    three places. It built one set — every `.md` basename in the tree MINUS the
    bug docs' — and then reported a citation when the name was **not** in it. For
    a name that is nowhere that is right, and for a name that is a live design
    note under `doc/` that is right, but for a name that **is a bug doc** it is
    exactly backwards: `bugs/<stem>.md` exists, the basename was subtracted out
    of `names`, and every bare citation of a LIVE bug doc was reported as
    dangling. Measured on this tree: **64 of the 272 reported citations were
    names that are in `bugs/` right now**, 14 of them
    `FORMAL_known_limits.md` — a document 38 files cite and
    `test_suite.py` deliberately uses as the control for "a cited doc that
    EXISTS is not reported". So the tool reported its own positive control as
    broken, and a census built from it over-counted by 64 for as long as it
    stood.

    Two sets and two tests, because the question has two parts: is this name a
    bug doc, and is it any markdown file at all.
    """
    have = existing_docs()
    bug_names = {n.rsplit('/', 1)[-1] for n in have}
    md_names = all_markdown_basenames()
    deleted_convention = re.compile(
        r'\b(deleted|git rm|now closed|no longer|used to (?:give|cite|carry))',
        re.I)
    by_doc, by_file = {}, {}
    for rel in candidates():
        if rel in skip:
            continue
        try:
            text = open(os.path.join(ROOT, rel), encoding='utf-8',
                        errors='replace').read()
        except OSError:
            continue
        beside = os.path.basename(rel)
        lines = text.splitlines()
        # The wrapped-tail skip, asked of the group join rather than of the
        # previous physical line alone: on a path wrapped twice the tail's
        # previous line is the middle fragment, which carries no `bugs/`
        # for `_ends_mid_path` to see, so a one-line lookback counted the
        # tail as a bare citation of its own. A line that continues a
        # group is a wrapped tail; the `_CONT_PREFIX` test below still
        # requires the match to sit right after the leader, so a genuine
        # second citation later on a continuation line counts as before.
        continuation = set()
        for start, end, _joined in _logical_groups(lines):
            continuation.update(range(start + 2, end + 1))
        for lineno, line in enumerate(lines, 1):
            if deleted_convention.search(line):
                continue
            wrapped = lineno in continuation
            for m in BARE_REF.finditer(line):
                if wrapped and _CONT_PREFIX.fullmatch(line[:m.start()]):
                    continue        # the wrapped tail of a prefixed path
                stem = m.group(1)
                name = stem + '.md'
                if name in bug_names or name in md_names or os.path.exists(
                        os.path.join(ROOT, os.path.dirname(rel), name)):
                    continue
                by_doc.setdefault(name, []).append((rel, lineno))
                by_file.setdefault(rel, []).append((name, lineno))
    return by_doc, by_file


def find(skip=()):
    """(cited, by_doc, by_file) for every reference to a doc that is gone.

    `skip` is a set of repo-relative paths to leave out — used by
    test_suite.py to exclude its own synthetic fixture names, which are
    deliberately non-existent and are what proves the walk works.

    Lines are read through `_logical_lines`, so a `bugs/` path wrapped
    across physical lines is extracted whole and reported at the line it
    starts on; read line by line it was extracted by neither half of the
    walk, and a wrapped citation of a deleted doc could be added with no
    census row and no ratchet failure.
    """
    have = existing_docs()
    by_doc, by_file = {}, {}
    for rel in candidates():
        if rel in skip:
            continue
        try:
            text = open(os.path.join(ROOT, rel), encoding='utf-8',
                        errors='replace').read()
        except OSError:
            continue
        for lineno, line in _logical_lines(text.splitlines()):
            for name in REF.findall(line):
                if f'bugs/{name}' in have:
                    continue
                by_doc.setdefault(name, []).append((rel, lineno))
                by_file.setdefault(rel, []).append((name, lineno))
    return have, by_doc, by_file


def sanitize_text(text, root=None):
    """TEXT with every citation of a doc this tree no longer has rewritten to
    the bare stem plus "(deleted)"; a citation that resolves is left untouched.

    "This tree" is `root`, and the caller must pass the tree the text will be
    COMMITTED to, not the tree it happens to run in. Existence is judged there:
    `integrate.land_doc` commits its doc onto master, and the integrator runs in
    its own worktree, which is reset to master only at its own pace and can still
    hold a doc that master deleted minutes earlier. Judged against that stale
    view, a citation of a deleted doc resolves, is left alone, and lands on
    master as a dangling citation (2026-12-11: `LAND-formal-comprehension-set-litera-3`
    cited the litera-2 doc that its own land commit had deleted on master).

    The caller is a tool that files a NEW doc whose prose quotes a task that
    named a bug doc (`integrate.land_doc`'s `**Original work:**` line, from the
    worker's task summary, which quotes the worker's task file, which says to fix
    `bugs/<doc>.md`). When the branch being filed is the fix, that doc has
    already been deleted, so the citation would be dangling from the doc's first
    commit: a brand-new file has a 0 ceiling in the ratchet, so the doc-refs
    gate is red the moment the doc lands, and every later landing round
    inherits the red (observed 2026-11-17, the land doc for a task whose
    summary named a doc deleted by the round that fixed it).

    The rewrite is to the bare stem, not an annotation, because the two
    classes answer "deleted" differently: `bare_find` skips a line that already
    carries a `deleted_convention` word, but the `bugs/`-prefixed walk in
    `find()` has no such skip, so a prefixed path must come OUT of the text.
    Dropping both the `bugs/` prefix and the `.md` at once serves the two
    classes with one spelling, and the "(deleted)" suffix is the convention
    `bare_find` skips, so a reader (and any later, broader walk) sees the
    reference is historical, not a pointer.

    A citation WRAPPED across two physical lines is read whole here too,
    through the same `_logical_groups` join `find()` uses: the search runs
    over the joined lines, and a group that carries a rewrite is emitted
    as the one joined line (the continuation's comment leader goes with
    the wrap), while a group with nothing to rewrite -- a live citation,
    wrapped or not -- is emitted as its original physical lines,
    byte-identical. Without the join the sanitizer rewrote only the tail
    it could see as a bare stem and left the `bugs/` fragment standing,
    and the joined `find()` then counted what the sanitizer had mangled.

    One honest gap: `bare_find` also lets a citation resolve against a `.md`
    BESIDE the citing file, a question `sanitize_text` cannot ask (it has no
    citing file). A name that resolves only there would be rewritten — which
    can only happen for a file under a derived directory the walk drops, since
    every other in-tree `.md` basename is in `md_names` — so the rewrite is
    conservative, never the other way round.
    """
    root = ROOT if root is None else root
    have = existing_docs(root)
    bug_names = {n.rsplit('/', 1)[-1] for n in have}
    md_names = all_markdown_basenames(root)
    lines = text.splitlines()
    out_lines = []
    for start, end, joined in _logical_groups(lines):
        spans = []
        for m in REF.finditer(joined):
            name = m.group(1)              # the cited path, e.g. `hard/FOO.md`
            if f'bugs/{name}' not in have:
                # the bare stem: no directory, no `.md`, so neither class can match the rewrite
                spans.append((m.start(), m.end(),
                              name[:-3].rsplit('/', 1)[-1]))
        for m in BARE_REF.finditer(joined):
            stem = m.group(1)
            if stem + '.md' not in bug_names and stem + '.md' not in md_names:
                spans.append((m.start(), m.end(), stem))
        if not spans:
            out_lines.extend(lines[start:end])
            continue
        spans.sort()
        chunks, prev = [], 0
        for span_start, span_end, stem in spans:
            if span_start < prev:
                continue      # the two classes never overlap, but the merge is by position
            chunks.append(joined[prev:span_start])
            chunks.append(stem + ' (deleted)')
            prev = span_end
        chunks.append(joined[prev:])
        out_lines.append(''.join(chunks))
    out = '\n'.join(out_lines)
    if text.endswith(('\n', '\r')):
        out += '\n'
    return out


# ── the ratchet ────────────────────────────────────────────────────────────
# Per-file ceilings, so the corpus can only shrink and a NEW citation of a
# deleted doc is a failure rather than a line in a census nobody diffs.
#
# The ledger is a generated file (see `--write-baseline`), because a ceiling
# that is hand-maintained across 165 files is a second copy of the census and
# the two would disagree. Regenerating it after a sweep is one command, and it
# prints the delta so a rewrite cannot quietly raise its own ceiling.

_BASELINE_HEADER = '''"""Per-file ceilings for `tools/dangling_doc_refs.py --ratchet`.

GENERATED by `python3 tools/dangling_doc_refs.py --write-baseline`. Do not
hand-edit: a file listed here is one whose citations of DELETED bug docs this
tree still carries, and the number is what it carried when the ledger was last
regenerated. The ratchet fails when a file EXCEEDS its number, so a file that
fixes its citations needs no entry change, and an entry may be removed once the
file has none.

Two entries are deliberate rather than unfixed, and are the reason this ledger
is a `.py` and not a JSON:

`test_suite.py` names documents that do not exist (`NEVER_WRITTEN.md`,
`NO_SUCH_DOC_ANYWHERE.md`, `DELETED_ONCE.md`, `SOME.md`) to PROVE the marker
checks can fail. A walk for missing files is guaranteed to find one there. That
also makes them the one thing in this tree a citation SWEEP must not rewrite:
they are the negative controls, so "this name does not resolve" is the property
under test, and a sweep that turned them into prose would silently delete the
proof while leaving the check green. `tools/suite.py` cites a `.md` path as a
fixture for the same reason.

THE LEDGER ITSELF (`tools/dangling_refs_baseline.py`) is EXCLUDED from the
walk, and it is excluded rather than entered because an entry for it cannot
mean anything. Its whole content is the set of doc names other files still
cite, so its own dangling-citation count is a function of what every OTHER
file has been cleaned up to — it moves when a sweep lands, it moves when the
compiler changes which docs exist, and `--write-baseline` would have to record
its own pre-write number. That is not a ceiling, it is a snapshot of the
ledger in the ledger. `test_suite.py` and `tools/suite.py` stay IN, because
their fixtures are a fixed, small, intentional number that a ceiling can
honestly bound.
"""'''

# The second table's own header, and the reason it is a SEPARATE table is in
# `BARE_REF`'s comment: a bare stem is a citation only when no `.md` of that name
# exists anywhere in the tree, so `doc/ELABORATION.md` — cited bare by four real
# files — resolves and is never a ceiling, while a name that is nowhere IS one.
# One table keyed by the same file path cannot hold both answers, because the
# question "what does this bare name mean" has two outcomes and the ledger would
# have to record which, per name, per file.
_BARE_BASELINE_HEADER = '''# `BARE_BASELINE`: the same per-file ceilings for the BARE class — a citation
# of a `<STEM>.md` with no `bugs/` in front of it, counted only when no `.md` of
# that basename exists anywhere in this repository. Read by
# `tools/dangling_doc_refs.py --ratchet` through `load_baseline(
# "BARE_BASELINE")`, written by the same `--write-baseline`, and separate from
# `BASELINE` for the reason `BARE_REF` gives.
#
# Seeded from the census, so it is green on arrival and can only shrink: a file
# that fixes its bare citations drops below its ceiling and needs no edit here,
# and a file that GAINS one — which is what deleting a bug doc whose name is
# cited without the directory does to every file that named it — is a failure at
# the delete rather than at the next reader's convenience
# (`the surviving-citation bug`).
#
# The exclusions are the walk's, not this table's: `tools/dangling_refs_baseline
# .py` is out of the walk entirely, and `test_suite.py` is in both tables for the
# reason the header above gives for its prefixed entry.'''
SELF_PATH = os.path.relpath(BASELINE_PATH, os.path.dirname(HERE)).replace(
    os.sep, '/')

# Files the walk does not scan because their doc paths are synthetic fixture
# DATA for the code under test, not citations of docs. One named file, with
# the reason here, rather than any of the broader shapes this could take:
#
# - Not a baseline ceiling for the file. A ceiling would lock the fixture
#   paths in as though they were debt this tree carries. There is nothing
#   here to bound: none of the paths is a citation in the first place, so
#   the honest number is not a raised ceiling but exclusion from the walk.
# - Not a pattern over test files. A real citation in any other test file
#   must still count — the first instance this tool was built for was a
#   test file's docstring sending a reader to a deleted doc — and
#   `test_suite.py`'s own negative controls stay IN the walk under their
#   ceilings, because they exist to prove the walk can fail (see the ledger
#   header above).
#
# `tools/test_swarm_rescue.py`: the dead-work survey's test. The survey's
# premise is a worker whose origin doc is NOT on master, so the fixtures
# name hypothetical bug docs by design, and the file already builds those
# paths rather than writing them literally for exactly this walk's sake.
# Counting the fixtures made `--ratchet` red on a tree with no dangling
# citation from that file. The exemption is what lets a future fixture be
# written as the literal it is, without re-litigating the walk each time —
# and the planted-corpus test in `test_dangling_doc_refs.py` pins both
# halves (the exempt file is not counted, an identical line at any other
# path is), so removing an entry here fails there rather than silently.
FIXTURE_EXEMPTS = frozenset({'tools/test_swarm_rescue.py'})

# Parked cold-resume records are not citers. `bugs/xhard/` holds snapshots
# frozen at park time (owner directive 2026-12-13), not live bug docs: the
# swarm feeder enumerates only `bugs/`, `bugs/mid/` and `bugs/hard/`, and
# `tools/control.py`'s `doc_exists_for` prunes this same directory so a
# claim whose only doc is parked does not hold sync/restart back. (The
# rescue survey in `tools/swarm.py` deliberately still counts xhard via
# `bug_docs()` so parked families are never re-rescued — that counting is
# a different question from "which live files cite a deleted doc", and
# this walk is the second question.)
#
# Measured, not assumed: the park commit e403c4f80 turned `--ratchet`
# red by itself — 14 parked files over a 0 baseline (25 prefixed and 2
# bare citations of docs deleted or moved since the snapshots were
# written) — while its parent tree was green at 540 prefixed / 90 bare
# and its own message claims the ratchet passed, which a `git ls-files`
# walk cannot have seen for files not yet added. Retargeting frozen
# snapshots citation by citation is whack-a-mole at every park: the
# records cite the paths as of their branches by construction.
#
# The exclusion is path-based, so it cannot hide a live gain: a parked
# doc resumes by moving back to a class directory (control.py's rule),
# and at that moment it re-enters `candidates()` and its citations count
# again, with a worker on it. Resolution is NOT excluded:
# `existing_docs()` still lists `bugs/xhard/*.md`, so a live citation
# OF a parked doc resolves (the `disabled=` pointers and dozens of live
# files cite them), and `all_markdown_basenames()` still resolves a bare
# citation of one. The planted-corpus test `ParkedXhardIsNotACiter` in
# `test_dangling_doc_refs.py` pins both halves, so removing the prefix
# fails there rather than silently re-reddening the ratchet.
PARKED_CITER_PREFIX = 'bugs/xhard/'

# A citation AT a doc's parked path, and the citers the parked-path guard
# scans. `REF` extracts this spelling as part of the generic `bugs/` class,
# but the question here is a different one (see `stale_parked_citations`), so
# it gets its own regex rather than a substring test over `REF`'s matches.
PARKED_REF = re.compile(r'bugs/xhard/([A-Za-z0-9_][A-Za-z0-9_./+:-]*\.md)')

# The parked guard's citers: every file class that carries docstring/comment
# prose pointers. This was `SUFFIXES` plus `.lean` while the dangling walk
# did not scan `.lean`; since the `.lean` widening at `SUFFIXES` the two
# questions scan the same file classes, so this is the same set under its
# own name (callers pass it explicitly, and the name says which question
# is being asked). Measured 2026-12-14: the one live stale parked-path
# citation in the tracked tree sat in a formal hostmod `.mojo`, which the
# dangling walk did not read at that time.
PARKED_GUARD_SUFFIXES = SUFFIXES


def stale_parked_citations(root=None, citers=None, have=None,
                           suffixes=PARKED_GUARD_SUFFIXES):
    """[(citer, lineno, cited_name, live_path)] — a live file citing a doc at
    its PARKED path when that doc is no longer parked.

    A doc is parked by moving it under `bugs/xhard/` and resumes by moving
    back to a class directory; a hand move rewrites no citer on the way back
    (`tools/swarm.py`'s `apply_moves` rewrites citers for ITS moves but
    excludes parked docs from its candidates). The sanctioned resume is
    `tools/control.py unpark`, which delegates to `tools/swarm.py`'s
    `unpark_doc` (move, live-citer rewrite and hard-index sync in one
    commit, classified by this very function against the simulated
    post-move tree); this guard is what catches a resume that bypassed it,
    so a hand resume leaves every parked-path citation pointing at a file
    that is no longer there until its citers are retargeted here. For
    every citer class `--ratchet` also goes red on that (the citation
    becomes dangling), because `find()` scans the same suffixes this
    guard does; this guard's added value is naming the live path to
    retarget to, which the ratchet does not.

    Three classifications, and only the third is reported:

    - the cited path still exists (the doc is still parked): fine — dozens
      of live files legitimately cite parked docs this way;
    - the name exists NOWHERE under `bugs/`: a deleted-doc citation, which
      is `find()`'s case and the ratchet's ledger, not this guard's — this
      guard answers only "the doc resumed and the citer did not";
    - the name exists under `bugs/` but NOT at the parked path: stale. The
      live path is reported so the fix is a retarget, not a search.

    Parked records themselves are not citers (`PARKED_CITER_PREFIX`, pruned
    in `candidates()` and again here for an explicitly passed `citers`):
    they are frozen snapshots and re-enter the walk only by resuming.

    `root` defaults to this tree and must be the tree `citers` was drawn
    from; with the default `citers`, that is `candidates(suffixes)` against
    the module `ROOT`. The guard's gate half is
    `test_dangling_doc_refs.StaleParkedPathCitations`, which fails on any
    row this returns for the live tree.
    """
    root = ROOT if root is None else root
    have = existing_docs(root) if have is None else have
    if citers is None:
        citers = candidates(suffixes)
    by_name = {}
    for path in have:
        by_name.setdefault(path.rsplit('/', 1)[-1], []).append(path)
    out = []
    for rel in citers:
        if rel.startswith(PARKED_CITER_PREFIX):
            continue                        # a frozen parked record, not a live citer
        try:
            text = open(os.path.join(root, rel), encoding='utf-8',
                        errors='replace').read()
        except OSError:
            continue
        for lineno, line in _logical_lines(text.splitlines()):
            for name in PARKED_REF.findall(line):
                if 'bugs/xhard/' + name in have:
                    continue                # still parked: the citation resolves
                live = by_name.get(name.rsplit('/', 1)[-1])
                if not live:
                    continue                # nowhere: `find()`'s gone-doc case
                out.append((rel, lineno, name, sorted(live)[0]))
    return sorted(out)


def load_baseline(key: str = 'BASELINE'):
    """One of the ledger's per-file ceiling tables, or {} when it is absent.

    `key` is `'BASELINE'` for the `bugs/`-prefixed class and `'BARE_BASELINE'`
    for the bare one — two tables because two classes, not two answers, and
    `write_baseline` writes both so a `--write-baseline` cannot silently drop
    one (which would leave its half of the ratchet vacuously green).

    Read with `ast` and not by importing it. The ledger is generated, so the
    failure this guards is a half-written one (an interrupted `--write-baseline`
    leaves a file with an unterminated docstring), and a census tool that cannot
    print its own census is worse than useless: the walk still runs and the
    ratchet reports what it can.
    """
    if not os.path.exists(BASELINE_PATH):
        return {}
    import ast
    try:
        tree = ast.parse(open(BASELINE_PATH, encoding='utf-8').read())
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                    getattr(t, 'id', None) == key for t in node.targets):
                return dict(ast.literal_eval(node.value))
    except (SyntaxError, ValueError) as e:
        print(f'warning: {os.path.relpath(BASELINE_PATH, ROOT)} is unreadable '
              f'({type(e).__name__}: {e}); every file is allowed its observed '
              f'count, so --ratchet cannot fail and the census below is still '
              f'true. Regenerate it with --write-baseline.',
              file=sys.stderr)
    return {}


def ledger_verdicts(by_file, baseline=None):
    """{rel: (observed, ceiling)} for every file that still cites a deleted doc.

    **THE floor, in one place, because two mechanisms need it and they had two
    answers.** `ratchet_regressions` reads it to decide which files GAINED
    citations; `test_suite.py`'s corpus check reads it to decide which citations
    the ledger has already accounted for. Those are the same question asked twice
    and implemented twice — one as a per-file ceiling and one as "zero, outside
    this file's five deliberate fixtures" — and two floors over one corpus is how
    a sanctioned `--write-baseline` raise came to leave `doc-refs` green and
    `suite-self-test` red about a citation that was not new, was raised on
    purpose, and had a document explaining it. The fix is the join, not deleting
    either check: the strict one is a property of the SWEEP ("nothing outside
    the controls that the ledger does not already account for", proved against a
    guaranteed corpus so it cannot pass vacuously) and the ratchet is a property
    of the WALK ("no ceiling rises without `--write-baseline`").

    A file with no entry is allowed 0, which is the strict default and the one
    that catches a brand-new file citing a deleted doc.
    """
    if baseline is None:
        baseline = load_baseline()
    return {rel: (len(cites), baseline.get(rel, 0))
            for rel, cites in by_file.items()}


def sanctioned(by_file, baseline=None):
    """{rel} for every file whose citations the ledger already accounts for.

    The other half of `ledger_verdicts`, and the reading a strict "the corpus is
    empty outside the controls" check needs: a citation in one of these files is
    inside the ceiling the ledger recorded, so it is a KNOWN leftover rather than
    a regression, and subtracting it is what lets the sweep's property be stated
    without denying a raise `CLAUDE.md` sanctions.
    """
    return {rel for rel, (observed, ceiling)
            in ledger_verdicts(by_file, baseline).items()
            if observed <= ceiling}


def stale_baseline_entries(by_file, baseline=None):
    """{rel: (observed, ceiling)} for ledger entries the corpus has outgrown.

    The ledger is a CEILING, so a file that fixed its citations does not need an
    entry change to stay green — which is what lets a worker fix a file and merge
    without touching it. The cost is that a stale entry is invisible: the number
    is a ceiling, not a measurement, so an entry left behind by a fix is
    indistinguishable from one that is still needed. This is that distinction, and
    a caller that wants the ledger to describe the corpus rather than bound it
    reads it here.

    **A file that has NO citations left is reported too, which is the case this
    function could not see before 2026-10-05 and the gap this function now
    closes.**
    Reading `ledger_verdicts` alone — which is a join over `by_file`, i.e. over
    the files that still HAVE citations — means a file whose citations were all
    fixed is not in the join at any number, so its entry is not merely
    unreported-as-stale, it is invisible to every reader of this module: not the
    ratchet (a ceiling above zero is never a gain), not `sanctioned` (the file is
    not in the join), and not here. A `find()` drops a file with no citations
    (`by_file` only gets a key once something is added to it), so "the worker
    fixed every citation in this file" and "the ledger never mentioned this file"
    were the same observation.

    That is not hypothetical, and the entry it hid is this tree's
    `bugs/mid/CODEGEN_arm64_cmp_flags_and_loop_signedness.md: 1`, raised on purpose
    by `--write-baseline` for a citation that was since rewritten to name the
    symptom instead of the doc. It has been dead weight in the ledger since, and
    it inflated the corpus by one citation for every reader counting the baseline.

    So the join is over the LEDGER, not over the corpus: every entry is looked up
    with an observed count that is 0 when the file cites nothing. That direction
    is the conservative one for the only consumer that acts on this — a stale
    entry is a request to DELETE a line, and a file that genuinely still has
    citations cannot be reported here, because its observed count comes from
    `by_file` and is then above its ceiling or equal to it.
    """
    if baseline is None:
        baseline = load_baseline()
    out = {}
    for rel, ceiling in baseline.items():
        observed = len(by_file.get(rel, ()))
        if observed < ceiling:
            out[rel] = (observed, ceiling)
    return out


def ratchet_regressions(by_file, baseline=None):
    """[(rel, observed, allowed)] for every file that GAINED citations.

    A file whose observed count has fallen below its ceiling is not a regression
    and not reported, which is what lets a worker fix a file and merge without
    touching the ledger at all. The floor itself is `ledger_verdicts`, shared
    with `sanctioned` so the two mechanisms cannot drift into disagreeing about
    what the ledger records.
    """
    return sorted(((rel, observed, ceiling)
                   for rel, (observed, ceiling)
                   in ledger_verdicts(by_file, baseline).items()
                   if observed > ceiling),
                  key=lambda t: (-t[1], t[0]))


def ratchet_verdict(by_file, bare_by_file=None, baseline=None,
                    bare_baseline=None):
    """`(prefixed, bare)` — every file that GAINED a citation, in both classes.

    `--ratchet`'s whole verdict in one function, so the two halves cannot drift
    and a caller can ask the question without `main()` and the filesystem. It is
    a function rather than an inline pair of `ratchet_regressions` calls for the
    reason `test_suite.py` checks it with a planted corpus: the defect this file
    ended was a verdict that consulted ONE of the two walks, and a verdict
    assembled at the call site is a verdict whose second half nothing can reach.

    `bare_by_file` defaults to `{}` — "this caller has no bare corpus" — and that
    is NOT the same answer as `None`, which means "read the ledger yourself".
    Passing `{}` therefore judges the bare class against its real ledger and
    finds nothing, which is the correct answer for a caller that did not walk it.
    """
    bare = (load_baseline('BARE_BASELINE') if bare_baseline is None
            else bare_baseline)
    return (ratchet_regressions(by_file, baseline),
            ratchet_regressions(bare_by_file or {}, bare))


def ratchet_green(regressions, bare_regressions):
    """True only when NEITHER class gained a citation of a deleted doc.

    The ONE green condition `--ratchet` may take. The prefixed and bare halves
    come from one `ratchet_verdict` call, so a caller that tests one of them
    makes the other ledger unenforceable — which is exactly what happened here:
    a bare-only gain printed "no file gained a citation ... all at or below
    their baseline" and exited 0 while the bare corpus was above it. The
    sentence and the exit code have to be the same verdict, so both the
    decision and the tests read it here rather than at the call site.
    """
    return not regressions and not bare_regressions


def write_baseline(by_file, bare_by_file=None, skip=(), baseline=None,
                   bare_baseline=None):
    """Regenerate BOTH ledger tables, and report what moved.

    Both, and not one per invocation, because the two classes are two halves of
    the same verdict and a ledger written for one of them leaves the other's
    ratchet vacuously green — a check that cannot fail is the failure mode this
    file exists to end, and it would be reached by the sanctioned command.
    """
    have = load_baseline() if baseline is None else dict(baseline)
    have_bare = (load_baseline('BARE_BASELINE') if bare_baseline is None
                 else dict(bare_baseline))
    now = {rel: len(cites) for rel, cites in by_file.items() if cites}
    now_bare = {rel: len(cites) for rel, cites in (bare_by_file or {}).items()
                if cites}
    lines = [_BASELINE_HEADER, 'BASELINE = {']
    for rel in sorted(now):
        lines.append(f'    {rel!r}: {now[rel]},')
    lines.append('}')
    lines.append('')
    lines.append(_BARE_BASELINE_HEADER)
    lines.append('BARE_BASELINE = {')
    for rel in sorted(now_bare):
        lines.append(f'    {rel!r}: {now_bare[rel]},')
    lines.append('}\n')
    with open(BASELINE_PATH, 'w') as f:
        f.write('\n'.join(lines))
    fixed = sorted(r for r in have if r not in now)
    raised = sorted(r for r in now if now[r] > have.get(r, 0))
    print(f'{len(now)} files, {sum(now.values())} `bugs/`-prefixed citations of '
          f'deleted docs; ledger written to '
          f'{os.path.relpath(BASELINE_PATH, ROOT)}')
    for rel in fixed:
        print(f'  DROPPED  {rel}: {have[rel]} -> 0 (entry removed)')
    for rel in raised:
        print(f'  RAISED   {rel}: {have.get(rel, 0)} -> {now[rel]}')
    fixed = sorted(r for r in have_bare if r not in now_bare)
    raised = sorted(r for r in now_bare if now_bare[r] > have_bare.get(r, 0))
    print(f'{len(now_bare)} files, {sum(now_bare.values())} BARE citations of '
          f'names that are nowhere in the tree')
    for rel in fixed:
        print(f'  DROPPED  {rel}: {have_bare[rel]} -> 0 (entry removed)')
    for rel in raised:
        print(f'  RAISED   {rel}: {have_bare.get(rel, 0)} -> {now_bare[rel]}')
    return 0


# ── stale claims: a citation that RESOLVES and is still false ───────────────
# Everything above counts a reference to a document that is GONE. It cannot
# count a reference that resolves and is no longer TRUE, and that half is the
# larger one: CLAUDE.md's rule manufactures the first kind every time a fix
# lands, but nothing manufactures the second — a document that says `sgt8` is
# red after `sgt8` started passing is a file a reader trusts and is wrong, and
# the only thing that reported it was a reader who went looking. Three such
# rows sat in this tree simultaneously (measured; see `stale_verdicts`'s
# section in `main`), all three in one verdict table, all three in the same
# direction: a committed ledger row written from a REPLAYED verdict that no
# longer described the tree.
#
# The ledger is `tools/formal_proof_census_baseline.json` because that is the
# one committed, machine-readable record of what a `formal/examples` proof
# actually did — `test_formal.py` prints today's pass/fail against a
# hand-maintained `EXPECTED_FAILURES` dict and throws the rest away, so it is
# not a source of truth for anything, and re-running Lean is not something a
# documentation check can do.
#
# REPORTING and not failing, and the reason is the same one BARE_REF gives: a
# verdict table is prose-adjacent, a branch that fixes one must be able to move
# it without a ledger, and either side of a disagreement can be the stale one
# (the doc can be ahead of a ledger row that has not been re-banked, or the
# ledger can be ahead of a doc nobody updated) — so a verdict is not a decision
# this tool may take on somebody else's file. Making it visible is the part
# that pays.
VERDICT_LEDGER = os.path.join(HERE, 'formal_proof_census_baseline.json')

# A document's spelling of a verdict, mapped onto the ledger's vocabulary, so
# the comparison is against the record and not against whichever word the
# document happened to use. `PASS` is `proved` and nothing else: `test_formal.py`
# prints PASS for a proof that typechecked with no holes and FAIL for every
# other outcome, so PASS names one ledger status and FAIL names three of them —
# which is why there is no FAIL arm, and why guessing one would invent
# disagreements out of the three reds it cannot tell apart.
SAID_TO_STATUS = {
    'pass': 'proved',
    'proved': 'proved',
    'lean-rejected': 'lean-rejected',
    'refused': 'refused',
    'too-large': 'too-large',
    'sorry': 'sorry',
    # The census records a crashed run as its own verdict (`fib`,
    # `for_two_bounds`); it is a status the reader owns, like the others.
    'crash': 'crash',
}


def load_verdict_ledger(path=VERDICT_LEDGER):
    """{stem: (status, timed_on, cached)} from the committed proof census.

    Empty when the ledger is absent, and the reason is printed rather than
    swallowed: a census that silently finds no verdicts to disagree with is a
    census reporting green because it read nothing, which is the one thing this
    whole tool exists not to be able to do.
    """
    if not os.path.exists(path):
        print(f'warning: {os.path.relpath(path, ROOT)} is not here, so the '
              f'stale-verdict section below has nothing to compare against and '
              f'will report nothing', file=sys.stderr)
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            records = json.load(f).get('records') or {}
    except (OSError, ValueError) as e:
        print(f'warning: {os.path.relpath(path, ROOT)} is unreadable '
              f'({type(e).__name__}: {e}); the stale-verdict section below will '
              f'report nothing', file=sys.stderr)
        return {}
    return {stem: (r.get('status'), r.get('timed_on'), bool(r.get('cached')))
            for stem, r in records.items()}


def _cell(cell):
    """A table cell reduced to the token that decides it.

    Strips the markdown a verdict cell is written with — backticks, emphasis,
    and a trailing `(2026-10-05)` date qualifier — because `**PASS (2026-10-05)**`
    and `` `lean-rejected` `` and `` `refused` (generate) `` are three spellings
    of one claim and a comparison that missed any of them would be a check with
    a hole in it rather than a check. The strip is a fixpoint rather than a
    fixed order for a measured reason: emphasis and a qualifier alternate in
    one cell (`**PASS (2026-10-05)**` ends in `**`, so a single pass that looks
    for a trailing parenthesis finds none), and a strip that only runs once
    silently finds no verdict in the ONE spelling that dates its claim.
    """
    cell = cell.strip()
    for _ in range(4):
        before = cell
        cell = cell.strip('`*').strip()
        cell = re.sub(r'\s*\([^)]*\)\s*$', '', cell).strip()
        if cell == before:
            break
    return cell


def verdict_claims(text, ledger):
    """[(lineno, stem, said)] — every verdict a table row states for a stem.

    A row qualifies when one cell IS a stem the ledger knows and ANOTHER cell
    IS a verdict. Both halves are equality rather than containment, and each
    for a measured reason. A substring test would match every prose sentence
    that mentions a stem and mentions the word "PASS" somewhere, which on this
    corpus is most of `bugs/`. And equality on the verdict cell is what reads a
    row written chronologically: `| 4 | `sgt8` | **PASS (2026-10-05)** | was
    `lean-rejected` on … |` states its CURRENT verdict in the short cell and
    its former one inside a sentence, so first-match wins and the sentence is
    never mistaken for the claim.
    """
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        row = line.strip()
        if not (row.startswith('|') and row.endswith('|')):
            continue
        cells = [_cell(c) for c in row.strip('|').split('|')]
        for i, cell in enumerate(cells):
            if cell not in ledger:
                continue
            for other in cells[:i] + cells[i + 1:]:
                said = SAID_TO_STATUS.get(other.lower())
                if said:
                    out.append((lineno, cell, said))
                    break
    return out


def stale_verdicts(ledger=None, docs=None, skip=()):
    """[(rel, lineno, stem, said, recorded, timed_on, cached)] — the rows whose
    verdict disagrees with the committed ledger.

    `docs` is the file list to read and defaults to the tracked corpus, so a
    test can hand this a fixture document instead of the tree — the negative
    control `test_suite.py` asks for, because a checker that cannot fail is not
    a checker.
    """
    if ledger is None:
        ledger = load_verdict_ledger()
    if docs is None:
        docs = candidates()
    out = []
    for rel in docs:
        if rel in skip:
            continue
        try:
            text = open(os.path.join(ROOT, rel), encoding='utf-8',
                        errors='replace').read()
        except OSError:
            continue
        for lineno, stem, said in verdict_claims(text, ledger):
            recorded, timed_on, cached = ledger[stem]
            if said != recorded:
                out.append((rel, lineno, stem, said, recorded, timed_on,
                            cached))
    return sorted(out)


def stale_verdict_rows(doc_paths, measure, ledger=None):
    """(path, lineno, stem, claimed, observed) for every row disagreeing
    with `measure(stem)` -- a callable returning 'pass' or 'fail'.

    The FRESH-RUN twin of `stale_verdicts`: same parser (`verdict_claims`, one
    implementation), but the comparison is against a measurement taken now
    rather than against the committed ledger, which is the right instrument
    when the ledger itself may be the stale side. A claim reads as 'pass' when
    the document says `proved`/PASS and as 'fail' for every red spelling,
    because `measure` -- like `test_formal.py` -- cannot tell the reds apart.
    Reporting only; see `stale_verdicts` for why.
    """
    if ledger is None:
        ledger = load_verdict_ledger()
    cached = {}
    out = []
    for path in doc_paths:
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                text = f.read()
        except OSError:
            continue
        for lineno, stem, said in verdict_claims(text, ledger):
            claimed = 'pass' if said == 'proved' else 'fail'
            if stem not in cached:
                cached[stem] = measure(stem)
            observed = cached[stem]
            if observed is not None and observed != claimed:
                out.append((path, lineno, stem, claimed, observed))
    return out


def measure_stem(stem):
    """The stem's current verdict, from the proof runner itself."""
    import subprocess
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'test_formal.py'), '-j', '1',
         stem],
        cwd=ROOT, capture_output=True, text=True, timeout=600)
    tail = (proc.stdout or '') + (proc.stderr or '')
    return 'pass' if re.search(r'PASS=\s*1\b', tail) and \
        not re.search(r'FAIL=\s*[1-9]', tail) else 'fail'


def stale_verdict_heading():
    """The section title, shared by `main` and `--stale` so the two spellings
    cannot drift into two different descriptions of one check."""
    return ('VERDICTS THAT DISAGREE with the committed ledger '
            '(tools/formal_proof_census_baseline.json)')


def print_stale(row):
    """One disagreeing row, with WHICH side is replayed — the field that says
    which of the two records was never measured."""
    rel, lineno, stem, said, recorded, timed_on, cached = row
    when = f'measured {timed_on}' if timed_on else 'never measured'
    if cached:
        when += ', REPLAYED from a verdict cache'
    print(f'  {rel}:{lineno}  {stem}: the doc says {said}, the ledger says '
          f'{recorded} ({when})')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--by-file', action='store_true',
                    help='group the census by citing file instead of by '
                         'deleted doc name (this is the landing order: it is '
                         'sorted by count)')
    ap.add_argument('--json', action='store_true', help='machine-readable')
    ap.add_argument('--ratchet', action='store_true',
                    help='fail only when a file GAINS citations of a deleted '
                         'doc, against tools/dangling_refs_baseline.py')
    ap.add_argument('--write-baseline', action='store_true',
                    help='regenerate that ledger from the census and report '
                         'what moved')
    ap.add_argument('--skip', action='append', default=(),
                    help='a repo-relative path to leave out of the walk '
                         '(repeatable)')
    ap.add_argument('--stale', action='store_true',
                    help='report only the verdict rows that disagree with '
                         'tools/formal_proof_census_baseline.json')
    ap.add_argument('--stale-verdicts', action='store_true',
                    help='report bugs/ docs whose per-stem verdict-table rows '
                         'disagree with a fresh `test_formal.py` run of the '
                         'stem (reporting only, never a non-zero exit)')
    ap.add_argument('--doc', action='append', default=None,
                    help='restrict --stale-verdicts to this bugs/ doc '
                         '(repeatable; default: all of bugs/)')
    args = ap.parse_args()

    if args.stale_verdicts:
        docs = args.doc if args.doc else sorted(
            os.path.join(ROOT, rel) for rel in existing_docs())
        rows = stale_verdict_rows(docs, measure_stem)
        if not rows:
            print('stale verdicts: every live verdict-table row in bugs/ '
                  'agrees with a fresh run')
            return 0
        print(f'stale verdicts: {len(rows)} row(s) claim a verdict a fresh '
              f'run does not produce:')
        for path, lineno, stem, claimed, observed in rows:
            print(f'  {os.path.relpath(path, ROOT)}:{lineno}: `{stem}` '
                  f'claims {claimed}, observed {observed} — re-measure and '
                  f'replace the row with the fact (see `stale_verdict_rows` '
                  f'above for the mechanism)')
        return 0

    _have, by_doc, by_file = find(skip=set(args.skip))
    n_cites = sum(len(v) for v in by_doc.values())

    if args.write_baseline:
        _bare_by_doc, bare_by_file = bare_find(skip=set(args.skip))
        return write_baseline(by_file, bare_by_file, skip=set(args.skip))

    if args.stale:
        for row in stale_verdicts(skip=set(args.skip)):
            print_stale(row)
        return 0

    if args.ratchet:
        stale = stale_baseline_entries(by_file)
        total = sum(len(v) for v in by_file.values())
        # The BARE class, in its own ledger and with its own walk, judged by the
        # one `ratchet_verdict` call so the prefixed and bare halves cannot
        # disagree about what a gain is — `bugs/FORMAL_a_surviving_citation_is_
        # not_checked.md` is the defect that a one-walk verdict left open.
        _bare_by_doc, bare_by_file = bare_find(skip=set(args.skip))
        regressions, bare_regressions = ratchet_verdict(by_file, bare_by_file)
        bare_total = sum(len(v) for v in bare_by_file.values())
        # A stale entry is REPORTED and never FAILS. The two are different
        # directions: a gain is a citation somebody added and the fix is a prose
        # rewrite, while a stale entry is a citation somebody already fixed and
        # the fix is deleting a line from the ledger — so failing on it would
        # make `--ratchet` red for work that is already done, and a check that
        # punishes a fix is a check that gets disabled. It is printed on the
        # GREEN path too, which is where it belongs: the corpus is shrinking and
        # this is the number of lines the ledger may now drop.
        if stale:
            print(f'ledger: {len(stale)} entry(ies) the corpus has outgrown — '
                  f'the citation(s) were fixed, so the ceiling may be dropped:')
            for rel, (observed, allowed) in sorted(stale.items()):
                print(f'  {rel}: {observed} (baseline {allowed}) — entry is '
                      f'stale; delete it, or re-run --write-baseline')
        if ratchet_green(regressions, bare_regressions):
            print(f'ratchet: no file gained a citation of a deleted doc '
                  f'({total} `bugs/`-prefixed across {len(by_file)} files, '
                  f'{bare_total} bare across {len(bare_by_file)} files, '
                  f'all at or below their baseline)')
            return 0
        print(f'ratchet: {len(regressions) + len(bare_regressions)} file(s) '
              f'cite MORE deleted docs than '
              f'tools/dangling_refs_baseline.py allows:')
        for rel, observed, allowed in regressions:
            print(f'  {rel}: {observed} (baseline {allowed}) — '
                  + ', '.join(sorted({d for d, _n in by_file[rel]}))[:200])
        for rel, observed, allowed in bare_regressions:
            print(f'  {rel}: {observed} (BARE baseline {allowed}) — '
                  + ', '.join(sorted({d for d, _n in bare_by_file[rel]}))[:200])
        print('\nThe fix for one of these is to name the BUG rather than the '
              'doc — the\nsymptom, or the commit that fixed it — which is what '
              'test_arm64_encoders.py says\nat its shift sweep. A line that '
              'says the doc was DELETED is not a citation\n(`bare_find` skips '
              'those words), which is how a sentence about a deleted\n'
              'document stays out of this. If the citation is deliberate, say '
              'so in a\ncomment on the same line, or raise the ceiling on '
              'purpose with\n`--write-baseline` after reading the diff.')
        return 1

    if args.json:
        bare_by_doc, bare_by_file = bare_find(skip=set(args.skip))
        print(json.dumps({
            'deleted_names': len(by_doc),
            'citations': n_cites,
            'bare_deleted_names': len(bare_by_doc),
            'bare_citations': sum(len(v) for v in bare_by_doc.values()),
            'bare_by_doc': {k: [f'{f}:{n}' for f, n in v]
                            for k, v in sorted(bare_by_doc.items())},
            'by_doc': {k: [f'{f}:{n}' for f, n in v]
                       for k, v in sorted(by_doc.items())},
            'by_file': {k: [f'{d}@{n}' for d, n in v]
                        for k, v in sorted(by_file.items())},
            'stale_verdicts': [
                {'doc': r, 'line': n, 'stem': s, 'doc_says': said,
                 'ledger_says': rec, 'measured_on': on, 'replayed': cached}
                for r, n, s, said, rec, on, cached
                in stale_verdicts(skip=set(args.skip))],
        }, indent=2, sort_keys=True))
        return 1 if by_doc else 0

    bare_by_doc, bare_by_file = bare_find(skip=set(args.skip))
    n_bare = sum(len(v) for v in bare_by_doc.values())
    print(f'{n_cites} citations of {len(by_doc)} bugs/ docs that are not there, '
          f'across {len(by_file)} files')
    print(f'{n_bare} BARE citations (no `bugs/` prefix) of {len(bare_by_doc)} '
          f'doc names that are nowhere in the tree, across '
          f'{len(bare_by_file)} files — the spelling the count above cannot '
          f'see, and the reason a whole class of them survived it. Held to a '
          f'second ledger (`BARE_BASELINE`) by `--ratchet` for the same reason '
          f'the first exists; see `BARE_REF`\'s comment.')
    if args.by_file:
        for rel, cites in sorted(by_file.items(), key=lambda kv: -len(kv[1])):
            names = sorted({d for d, _n in cites})
            shown = ', '.join(names[:3]) + (' …' if len(names) > 3 else '')
            print(f'  {len(cites):4}  {rel}\n         {shown}')
    else:
        for name, cites in sorted(by_doc.items(), key=lambda kv: -len(kv[1])):
            print(f'  {len(cites):4}  bugs/{name}')
            for rel, lineno in cites[:3]:
                print(f'         {rel}:{lineno}')
            if len(cites) > 3:
                print(f'         … and {len(cites) - 3} more')
    print('\nThe fix for one of these is to name the BUG rather than the doc — '
          'the\nsymptom, or the commit that fixed it — which is what '
          'test_arm64_encoders.py\nsays at its shift sweep. See '
          'commit c1494d989.')
    stale = stale_verdicts(skip=set(args.skip))
    if stale:
        print(f'\n{stale_verdict_heading()} — {len(stale)} row(s), in '
              f'{len({r for r, *_ in stale})} document(s). REPORTED, and the '
              f'exit code above is not\nwhat they decide: either side can be '
              f'the stale one, and this tool does not get\nto decide which. '
              f'Re-measure, then move whichever record is behind.')
        for row in stale:
            print_stale(row)
    return 1 if by_doc else 0


if __name__ == '__main__':
    sys.exit(main())
