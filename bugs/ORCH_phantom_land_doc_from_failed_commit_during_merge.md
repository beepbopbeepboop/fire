# ORCH: a LAND doc that failed to commit during a merge is queued as a real bug and spawns workers

**Area:** orchestration (`tools/integrate.py`'s `commit_doc`/`land_doc` and
`tools/swarm.py`'s `feed`), the controller's main checkout — not this tree's
compiler. Found 2026-12-17 by worker `bug-land-fix-rescue-codegen-prelude-sort-2`
(work-11673) on master `fe2c3ea36`.

## What happened

The task told this worker (doc paths below are spelled bare-stem +
"(deleted)" per the dangling-docs convention — both docs named here have
since been deleted from master):

> Fix the bug in `LAND-fix-rescue-codegen-prelude-sort-is-not-resolved (deleted)`
> at its ROOT CAUSE.

That file does not exist in the worker's worktree. `git rev-parse HEAD master`
are both `fe2c3ea36`, `git status --short` is empty, and the only prelude-sort
file in the tree is the existing pin test
`test_regress_land_fix_rescue_codegen_prelude_sort.py`.

It does exist, **staged but uncommitted**, in the controller's main checkout
(`/Users/mrs/net/chatgpt/claude/mojo-reference`):

    $ git -C /Users/mrs/net/chatgpt/claude/mojo-reference --no-optional-locks status --short
    A  LAND-fix-rescue-codegen-prelude-sort-is-not-resolved (deleted)
    A  LAND-fix-rescue-gate-check-silentnoop-lean-timeout-2 (deleted)
    UU mojo/backend_gimple/module_gen.py

and `.git/MERGE_HEAD` is present. The main checkout is mid-merge with one
conflicted file and two LAND docs staged on top of it.

The controller log (`swarm.out`) shows how the doc got there — the integrator
tried to file it from `swarm.py`'s `land`:

    02:18:47 ...
      File ".../tools/swarm.py", line 1411, in land
        I.land_doc(n, tn, why, "Branch: %s\n%s" % (tn["branch"], detail))
      File ".../tools/integrate.py", line 605, in land_doc
        commit_doc(p, "land: %s cannot land (%s); the doc is the work\n\nFiled by the integrator." ...)
      File ".../tools/integrate.py", line 740, in commit_doc
        raise RuntimeError("could not commit %s: %s" % (rel, last[:300]))
    RuntimeError: could not commit LAND-fix-rescue-codegen-prelude-sort-is-not-resolved (deleted): fatal: cannot do a partial commit during a merge.

`land_doc` writes the doc into `C.MAIN` and then calls `commit_doc`, which does
`git add -- <rel>` and then `git commit -q --only -m <msg> -- <rel>`. While
`MERGE_HEAD` exists git refuses the path-limited (`--only`) commit, so
`commit_doc` raises **after** the doc is already staged. Nothing unstages or
removes it.

The next `swarm.py` feed then treats that staged file as an open bug doc,
because `feed()` (line ~347) globs the **working tree** of `C.MAIN`:

    paths = sorted(set(p for g in pool["feed"] for p in glob.glob(os.path.join(C.MAIN, g))))

with `pool["feed"] = ["bugs/*.md", "bugs/mid/*.md", "bugs/hard/*.md"]`. It
queued task `bug-land-fix-rescue-codegen-prelude-sort` at 02:20:23 (exited-err,
no commits), which the controller re-fed at 02:38:46 as
`bug-land-fix-rescue-codegen-prelude-sort-2` (this worker's task, work-11673).
The second staged doc did the same for `bug-land-fix-rescue-gate-check-silentnoop`
(work-11644, abandoned, 0 commits). Every such worker starts from `master`,
which does not have the doc, so there is nothing to fix and nothing it can
`git rm`.

The installed merge also wedged later passes:
`landing waits: could not stash the working tree edits` (02:34:44) and
`reclass waits: the main checkout has staged changes` (02:36:44).

## What was expected

1. A `land_doc`/`commit_doc` that cannot commit must not leave the doc staged
   (or untracked) in `C.MAIN` for the feed to pick up.
2. The feed should queue only docs that exist **on master**
   (`git ls-tree -r --name-only master -- bugs`), not whatever happens to be
   in `C.MAIN`'s working tree/index; an uncommitted or staged file is not a
   doc any worker cut from `master` can see.
3. `commit_doc` should handle `MERGE_HEAD` in `C.MAIN` explicitly: either wait
   (bounded, like its existing lock retry) until the merge/conflict is resolved
   and then commit, or fail without staging and log a clear message that the
   main checkout is mid-merge.

## Exact next step

In `tools/integrate.py` / `tools/swarm.py` (controller checkout; identical text
in the worktree's `tools/`):

1. `integrate.commit_doc`: before `git add`, check for `MERGE_HEAD` in
   `C.MAIN` (or catch `cannot do a partial commit during a merge`). On any
   failure, `git reset -q -- <rel>` and `os.unlink` the doc if it was not
   tracked before the call, so a failed filing leaves `C.MAIN` as it was.
   Alternatively wait for `MERGE_HEAD` to clear inside the existing retry loop.
2. `swarm.feed` / `swarm.feed_view`: intersect the globs with
   `git ls-tree -r --name-only master -- bugs/` (or `git ls-files --with-tree=master`)
   so only docs present on master are considered. Use the same filter in
   `bug_docs()` / `replan` globs if those can see uncommitted files too.
3. A test next to the other orchestrator tests (`tools/test_swarm_rescue.py` or
   `test_suite.py` orchestrator bucket): with a `MERGE_HEAD` in a scratch MAIN,
   `land_doc` must not leave a staged `bugs/LAND-*.md`; and with an untracked
   `bugs/LAND-*.md` in MAIN, `feed()` must not queue it.

For this worker's own claim: the prelude-sort LAND family is already settled on
master — the pin `test_regress_land_fix_rescue_codegen_prelude_sort.py` passes
(3/3), the underlying bug's tests pass (`prelude_sort_scalar_fill_reorders`,
`prelude_sort_scalar_float_reorders`, `prelude_sort_scalar_fill_runs_the_real_sort`,
`prelude_sort_without_import_runs_the_real_sort`), and both LAND docs for that
family are absent from master by the DROP decisions in `90fa3a8a0` / `2e17ceaa3`.
The staged first doc is for branch `work/fix-rescue-codegen-prelude-sort-is-not-resolved`
(= `c1694baaa`, assessed obsolete/DROP in `692ba36a4` and again in `90fa3a8a0`).
