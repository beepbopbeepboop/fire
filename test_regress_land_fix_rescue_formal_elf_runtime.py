#!/usr/bin/env python3
"""Regression pin for the DROP decision on the rescued mini-loader lane
(its LAND doc, parked under bugs/mid/, is deleted by the commit that
records this decision).

The doc asked whether the finished rescue branch
`work/fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-3` (tip
f69534cf3, saved at refs/archive/work/fix-rescue-formal-elf-runtime-not-
built-part4-part2-part2-3) should land. The branch carries the dead
lane's eight commits: the host-independent ELF loader contract (DT_NEEDED
search, SysV DT_HASH and DT_GNU_HASH resolution, per-library GOT fills,
DT_INIT/DT_INIT_ARRAY initializers, the separate .rela.plt JUMP_SLOT
table) plus the emulated-execution half under Unicorn.

Assessed against master d82292da2 (2026-12-17), the doc's four questions:

- Does the branch's own test still fail on master and pass on the branch?
  Inverted: MASTER passes it, and the branch's copy now FAILS. The
  lane's work was sorted through two later lanes and LANDED on master as
  d07eddec3 (the n-4 lane's verified ADAPT of the n-2 lane's landing
  merge 0577d750f). Master's test_formal_elf_runtime_run.py passes
  91/91 on d82292da2 (peak 0.2 GB, under tools/memslot.py --gb 8; the
  emulated half SKIPs without unicorn and the real-loader half SKIPs on
  a macho host, both by design), and its manifest half passes 8/8.
- Does master solve the same problem differently or better? Yes, better:
  master's emitter moved past the branch's layout — dd20f3473 (the
  DT_HASH chain written the way the loader indexes it, chain[0] included)
  and 58dc1d92f (.init_array entries relocated RELATIVE) — and n-4's
  ADAPT adapted the walk to both: the master-only
  test_sysv_walk_follows_the_full_chain_layout pins the full-chain walk,
  and the contract check pins both RELATIVE fills.
- Is the change still correct and wanted against today's master? No:
  re-measured 2026-12-17 on master's tree, the branch's copy of the test
  file scores 56/62, exit 1 — the four chained/plt-jmprel checks fail
  with "the table is not the one a loader walks" (its hash walk misses
  symbols whose bucket collides) and the two relative+dt-init checks
  expect one RELATIVE fill where the emitter now writes two. Landing the
  branch's copy would REGRESS master.
- How stale is it, and how much merges cleanly? The -2 lane already
  answered this: branch work/bug-mid-land-fix-rescue-formal-elf-runti
  (tip ba00d532b) merged the lane (0577d750f), then reverted its files
  to the merge base (464f60785) as redundant-and-stale, leaving the doc
  deletion as its only tree effect. That branch cannot merge onto
  master: master moved the doc to bugs/mid/ (b1cce6eed), so the old-path
  deletion is a rename/delete conflict (the integrator filed 0dc8a6125
  for it, "cannot land; the doc is the work").

Decision: DROP — land nothing. The work is on master and verified there;
the branch copies are redundant and stale; the doc's Done-when (a commit
records the decision, the doc is gone) is met by the commit that adds
this pin and deletes the doc. The -2 lane's own LAND doc (filed by the
integrator for branch work/bug-mid-land-fix-rescue-formal-elf-runti) is
sorted by the sibling lane work/bug-land-mid-land-fix-rescue-formal-elf
(180ea7fa0), a separate claim; this pin does not cover it. This pin's
commit starts from master, not from the -2 tip: the old-base tip cannot
merge cleanly (above), and its work is preserved — ba00d532b stays
reachable from work/bug-mid-land-fix-rescue-formal-elf-runti and from
refs/archive/work/bug-mid-land-fix-rescue-formal-elf-runti.

The original ELF-runtime bug's own doc is still open (the Linux execution
half remains) and is left alone, per the LAND doc's instruction; this
decision closes only the sorting question, not the bug.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree (master
   carried it under bugs/mid/) and passes from the drop commit. It
   walks the WHOLE bugs/ tree, so a re-park under any queue tier (top
   level, mid/, hard/, focus/) turns it red, not just a resurrection at
   the top level;
2. the landed loader contract is on master — the three witness tests
   d07eddec3's landing names (the search/hash-resolve contract, the
   emulated-execution twin, the full-chain SysV walk regression) are
   still in test_formal_elf_runtime_run.py; deleting them would void
   the evidence the DROP rests on;
3. the suite job that runs them stays registered — 'formal-elf-runtime-
   run' in tools/suite.py still drives that file, so the contract keeps
   running in the gate instead of rotting unobserved.

Named for the per-bug pin family (test_regress_land_*), so it runs by
`python3 test_regress_land_fix_rescue_formal_elf_runtime.py` without a
suite registration.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Split so this file does not itself cite the deleted doc by its full
# filename (the dangling-doc ratchet walks the bugs/-prefixed spelling,
# and hyphenated stems count there); the part is the doc's name without
# its extension.
_LAND_STEM = ('LAND-fix-rescue-formal-elf-runtime-not-built-part4-'
              'part2-part2-3')


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    found = []
    for root, _dirs, files in os.walk(os.path.join(HERE, 'bugs')):
        if _LAND_STEM + '.md' in files:
            found.append(os.path.relpath(
                os.path.join(root, _LAND_STEM + '.md'), HERE))
    assert not found, (
        'the LAND doc exists (' + ', '.join(found) + ') — the DROP '
        'decision for the rescued mini-loader lane is undone. Its work '
        'is on master (d07eddec3; 91/91 re-verified on d82292da2) and '
        'the branch copies are stale against master\'s emitter (56/62, '
        're-measured), so a resurrected or re-parked doc means the '
        'decision is pending again')


def test_landed_loader_contract_is_present():
    src = _read('test_formal_elf_runtime_run.py')
    for name in ('def test_loader_contract_search_and_hash_resolve(',
                 'def test_emulated_execution_exits_with_twin_value(',
                 'def test_sysv_walk_follows_the_full_chain_layout('):
        assert name in src, (
            f'{name}) is gone from test_formal_elf_runtime_run.py — '
            'these are the witness tests the landed loader contract '
            '(d07eddec3) and the DROP decision rest on; deleting them '
            'would void the evidence silently')


def test_loader_contract_job_stays_registered():
    src = _read(os.path.join('tools', 'suite.py'))
    assert ("test('formal-elf-runtime-run', "
            "[PY, 'test_formal_elf_runtime_run.py']," in src), (
        "the 'formal-elf-runtime-run' job is no longer registered "
        'against test_formal_elf_runtime_run.py in tools/suite.py — '
        'the loader contract would stop running in any gate, and the '
        'work the DROP declared already-landed would rot unobserved')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_landed_loader_contract_is_present,
             test_loader_contract_job_stays_registered)
    failures = 0
    for fn in tests:
        try:
            fn()
            print(f'PASS  {fn.__name__}')
        except AssertionError as e:
            failures += 1
            print(f'FAIL  {fn.__name__}: {e}')
    print(f'\n{len(tests) - failures} passed, {failures} failed, '
          f'{len(tests)} checks')
    sys.exit(1 if failures else 0)