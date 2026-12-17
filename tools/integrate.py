#!/usr/bin/env python3
"""The integrator: merge every finished worker branch, gate ONCE, then land on master.

    integrate.py [--dry-run] [--only NAME ...]

One round:
  1. Candidates = tasks whose worker has exited, with commits ahead of master and
     a clean worktree (a dirty tree is reported and skipped: unfinished work).
  2. ../work-integ is reset to master and each candidate is merged in (--no-ff).
     A candidate that conflicts is aborted, marked `conflict`, and left for the
     controller to hand back to a worker; the rest carry on.
  3. The landing gate runs in ../work-integ over everything merged, ONE time:
     the cheap jobs in tools/gates.json `landing` (stdlib-syntax, gimple-lint),
     minus any OFF. Its output goes to ../work-integ/gate.log; the judgement
     line the gate cannot fail on (stdlib-syntax `FAILED:` line) is copied to
     gate-judgement.txt for a human/controller to compare. The full `make gate`
     is never run by the integrator (verify_landed.py runs it after landing).
  4. Green: master is fast-forwarded to integ, merged tasks are marked
     `integrated`. Red: master is untouched, merged tasks are marked
     `integration-failed` (their branches remain, so the next round re-tries
     them once the cause is fixed), the failing jobs are printed and get a
     `bugs/gate-<job>.md` doc, and gates.json is NOT edited to make the round
     pass. Nothing lands unverified: if every landing job is OFF there is
     nothing to check, and the round is refused. A red landing gate is a stop,
     not an ungate.
"""
import argparse, atexit, fcntl, json, os, re, shutil, signal, subprocess, sys, tempfile, time
from contextlib import contextmanager
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import control as C
import stash_ff as SF

INTEG = os.path.join(C.PARENT, "work-integ")


def take_integrator_lock(probe):
    """The landing round's exclusion: one landing at a time, because a landing moves master and shares ../work-integ.
    A probe takes NO lock: it gates in its own detached tree (see main) and changes no state, so probes run side by
    side (doc/ORCHESTRATION_REDESIGN.md, Phase 2). Returns the open lock file, or None for a probe."""
    if probe:
        return None
    lock = open(os.path.join(C.ctl_dir(), "integrator.lock"), "a+")   # "a+": a losing attempt must not truncate the record
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("another integrator is already running (lock %s/integrator.lock): there is only ever one" % C.ctl_dir())
    return lock


@contextmanager
def master_lock(wait_s=None):
    """Only one process moves master at a time: an exclusive flock around the fast-forward (landings, and the ledger
    commit of verify_landed.py). wait_s None blocks: a holder is bounded (it does one merge), and a landing that loses
    the race must wait, not be dropped. wait_s N polls for N seconds, then raises TimeoutError, before the body runs."""
    f = open(os.path.join(C.ctl_dir(), "master.lock"), "a+")
    try:
        if wait_s is None:
            fcntl.flock(f, fcntl.LOCK_EX)
        else:
            end = time.time() + wait_s
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() > end:
                        raise TimeoutError("master.lock busy for %ds" % wait_s)
                    time.sleep(2)
        yield
    finally:
        f.close()


def regenerate_generated(tree):
    """Generated files are a pure function of their sources, so the round regenerates them in its own tree before it
    gates. A branch that changed runtime/*.h but not the table generated from it (mojo/middle/rt_sigs.py) used to fail
    the freshness gate for whoever was merged with it, and the bisect blamed the wrong branch. The regeneration is
    committed to the round's branch only when it changed something, so it lands with the merge it belongs to."""
    r = subprocess.run(["python3", "tools/gen_rt_sigs.py"], cwd=tree, capture_output=True, text=True)
    if r.returncode:
        print("regenerate rt_sigs: generator failed (exit %d): %s" % (r.returncode, (r.stdout + r.stderr)[-300:]))
        return
    # porcelain, not `git diff --quiet`: diff ignores an untracked file, which would leave a new table uncommitted
    if subprocess.run(["git", "status", "--porcelain", "--", "mojo/middle/rt_sigs.py"], cwd=tree,
                      capture_output=True, text=True).stdout.strip():
        subprocess.run(["git", "add", "mojo/middle/rt_sigs.py"], cwd=tree, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h"],
                       cwd=tree, check=True)
        print("regenerated mojo/middle/rt_sigs.py for this round (committed)")


def remove_probe_tree(path):
    """Remove a probe's detached worktree when the probe ends, by any exit path (registered with atexit)."""
    subprocess.run(["git", "worktree", "remove", "--force", path], cwd=C.MAIN, capture_output=True)
    shutil.rmtree(path, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=C.MAIN, capture_output=True)

# The round in progress. Set once, by main(), after the lock is won. `deadline` is an epoch time (None: no bound),
# `lock` the open integrator.lock (its contents are the holder record, see holder()), `merged` the tasks this round
# holds (marked integration-failed if the deadline ends it), `probe` true for a probe, which changes no registry state.
ROUND = {"id": None, "started": None, "deadline": None, "lock": None, "merged": [], "probe": False}


def holder(step):
    """Rewrite integrator.lock with this round's holder record: {pid, round, started, deadline, step, tree, merged}.
    `control.py status` reads it, so a stuck round is visible as the round, its step and its deadline, not a 0-byte
    file. Written only while the flock is held (main() takes it first), so the record is always the current holder's."""
    f = ROUND["lock"]
    if f is None:
        return
    rec = {"pid": os.getpid(), "round": ROUND["id"], "started": ROUND["started"], "deadline": ROUND["deadline"],
           "step": step, "tree": INTEG, "merged": ROUND["merged"]}
    f.seek(0); f.truncate(); f.write(json.dumps(rec) + "\n"); f.flush()


def remaining():
    """Seconds left in the round, or None when the round has no deadline."""
    if ROUND["deadline"] is None:
        return None
    return max(0.0, ROUND["deadline"] - time.time())


def round_deadline_hit(cmd, step):
    """The round ran past its deadline while running `cmd`: its process group has been stopped (see run()). The round
    ends here: a landing that was not made is not made, so the merged tasks are marked integration-failed (their
    branches remain, and the next round re-tries them). A probe reports and changes no state."""
    print("ROUND DEADLINE: %s ran past the round's deadline during %s; the round is over, master untouched"
          % (" ".join(cmd[:4]), step))
    if ROUND["merged"] and not ROUND["probe"]:
        with C.registry() as reg:
            for n in ROUND["merged"]: reg[n]["state"] = "integration-failed"
        print("tasks marked integration-failed: %s" % ROUND["merged"])
    holder("deadline")
    sys.exit(1)


def stop_group(proc):
    """SIGTERM the child's process group (the child was started in its own session, so the group is its own and its
    descendants). Plain SIGTERM only, and the group is ours alone: no name match, nothing outside this child's tree.
    Waits for it to exit; a group that will not exit is reported, not force-killed."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        print("WARNING: process group %d did not exit 60 s after SIGTERM; leaving it, see `ps`" % proc.pid)


def run(cmd, cwd, log=None, step="run"):
    """Run `cmd` in `cwd`, output to `log` if given. Bounded by the round's deadline: on overrun the child's process
    group is stopped and the round ends (round_deadline_hit). With no deadline (a bare call) it simply waits."""
    out = open(log, "w") if log else None
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT if out else None,
                                start_new_session=True)
        try:
            return proc.wait(timeout=remaining())
        except subprocess.TimeoutExpired:
            stop_group(proc)
            round_deadline_hit(cmd, step)
    finally:
        if out:
            out.close()


# The jobs that catch nearly every bad branch in minutes: the self-host build (the compiler compiling
# itself), the bootstrap's first steps, and the fast compiled-path tests. A branch that is red here never
# reaches the ~20-40 minute full gate.
QUICK = ["mojoc", "selfhost", "bootstrap-stage1-transitive", "bootstrap-stage2-cc", "gimple", "runner"]


# Files the controller itself maintains on master (tools, docs). If master moved ONLY in these since
# `integ` was cut, a merge commit is safe and the gate's verdict still stands; anything else moving means
# master changed under the round and the round must be redone, not merged.
CONTROLLER_FILES = ("tools/control.py", "tools/control_prompt.md", "tools/gatewatch.py", "tools/integrate.py",
                    "tools/autointegrate.py", "CONTROL.html", "doc/POLICY_memory_over_4gb.md")


# TEST INFRASTRUCTURE: code that only decides how, whether and with how much memory the project is TESTED. A
# change here cannot alter what the compiler produces, and the suite's own tests (test_suite.py,
# test_memslot.py, the changed test files) are the right check for it; gating it on the project gate costs
# hours and proves nothing more (owner's policy, 2026-09-30: turning a test off, changing 64 to 8, are
# inherently safe). A branch whose EVERY changed file is listed here lands through the fast lane.
INFRA_FILES = ("tools/suite.py", "tools/memslot.py", "tools/memcap.py", "tools/procrun.py", "tools/ab_run_one.py",
               "tools/gatewatch.py", "tools/control.py", "tools/control_prompt.md", "tools/integrate.py",
               "tools/autointegrate.py", "CLAUDE.md", "CONTROL.html", "checked_run.py")
INFRA_PREFIXES = ("bugs/", "doc/")


def is_infra_file(f):
    return (f in INFRA_FILES or f.startswith(INFRA_PREFIXES)
            or (f.startswith("test_") and f.endswith(".py") and "/" not in f))


def infra_only(branch):
    """True if every file `branch` changes relative to master is test infrastructure or docs."""
    r = subprocess.run(["git", "diff", "--name-only", "master..." + branch], cwd=C.MAIN, capture_output=True, text=True)
    files = r.stdout.split()
    return r.returncode == 0 and bool(files) and all(is_infra_file(f) for f in files)


def failed_job_names(log):
    """Job names from the FAILED section of a suite/gate log (real failures only, not EXPECTED/RESOURCE)."""
    try:
        txt = open(log, errors="replace").read()
    except OSError:
        return []
    m = re.search(r"^FAILED:\n", txt, re.M)
    if not m:
        return []
    names = []
    # The section is its INDENTED lines: it ends at the first line that starts in column 0 (the `time: wall ...`
    # summary, `suite: ...`, another heading). A lookahead on capitalised headings let `time: wall 0:36 | ... (0
    # replayed ...)` through, and `time` was filed as a failing job (the red-gate crash, fixed in 4340a0f17).
    for line in txt[m.end():].splitlines():
        if line.strip() and not line[0].isspace():
            break
        t = line.strip().split()
        if t and re.fullmatch(r"[\w.:-]+", t[0]) and "(" in line:
            names.append(t[0].split(":")[0])
    return sorted(set(names))


# ---- the ONE reader of the suite's own per-job verdicts -----------------------------------------------------------
#
# A run's exit code cannot answer "did this job pass at this commit":
#   * `python3 tools/suite.py bootstrap-stage2-dumps` exits 0 when the fanout SKIPs behind a disabled producer
#     (`1 skipped, 2 disabled`), so `rc == 0` scored a job that never ran as "on the right track" (swarm.probe and
#     autointegrate.probe);
#   * a fanout ITEM (`bootstrap-stage2-dumps:class_jit.mojo`) is not selectable, so `suite.py <item>` exits 1 at EVERY
#     commit, which collapsed a bisect's `first_bad` to the first commit after `last_good` for all fifty items;
#   * a RESOURCE-cap killed a job before it finished, so it says nothing about the output (CLAUDE.md).
# The runner DOES record the verdict it produced: one `[ i/n] <tag> <job>` line per job, plus the PER-TEST row that
# aggregates a registration's jobs with the worst item (`suite.py::report`). build/suite.log is the evidence.
#
# Two shapes because the runner reports two units: the per-JOB line is keyed by the item for a fanout, and the
# PER-TEST row is keyed by the registration (`ok <parent> 45 job(s)`, the worst item's status). A registration has to
# be answered by its own row: one `ok` item must not make a fanout whose other items SKIPped look green.
PASS_TAG = "ok"                                        # suite.py `_TAG[PASS]`: the spelling of a pass, not "PASS"
RED_TAGS = frozenset(("FAIL", "TIMEOUT", "ERROR"))     # verdicts on the job's OUTPUT
SUITE_TAGS = frozenset((PASS_TAG, "skip", "DISABLED", "RESOURCE", "EXPECTED")) | RED_TAGS

_VERDICT_LINE = re.compile(r"^\[\s*\d+/\d+\]\s+(\S+)\s+(\S+)", re.M)      # [ 76/101] ok  job  ...
_PER_TEST_ROW = re.compile(r"^  (\S+)\s+(\S+)\s+\d+ job\(s\)$", re.M)     #  ok  parent  45 job(s)


def suite_verdicts(log, since=None):
    """{job key: verdict tag} from ONE suite log's own verdict lines — the evidence a run produced about each job.

    SINCE (a time.time() epoch) refuses a log older than the run being judged. build/suite.log is created when the
    runner starts and rewritten by every run, but a run that died before the runner started (a merge that conflicted,
    a probe whose selection the runner rejected) leaves the PREVIOUS run's log in place: without the check, that stale
    log would answer for a run that never produced a verdict."""
    try:
        if since is not None and os.path.getmtime(log) < since:
            return {}
        txt = open(log, errors="replace").read()
    except OSError:
        return {}
    v = {key: tag for tag, key in _VERDICT_LINE.findall(txt) if tag in SUITE_TAGS}
    v.update({key: tag for tag, key in _PER_TEST_ROW.findall(txt) if tag in SUITE_TAGS})
    return v


def tag_verdict(tag):
    """'green' / 'red' / 'no-evidence' for one verdict tag. SKIP, DISABLED, RESOURCE and EXPECTED are no evidence
    about the code at that commit: the job produced no verdict on its output (a `disabled=`/`expect=` marker is a
    statement about every commit, and a skipped job did not run at all)."""
    if tag == PASS_TAG:
        return "green"
    return "red" if tag in RED_TAGS else "no-evidence"


def job_verdict(log, job, since=None):
    """'green', 'red' or 'no-evidence' for JOB in ONE suite log: the run's own verdict line, never its exit code.
    A job with no line (a name the runner refused, a selection that never reached the runner) has no evidence."""
    return tag_verdict(suite_verdicts(log, since).get(job))


def test_failures(tree):
    """The set of 'FAIL  <check>' names test_suite.py reports in `tree` (its own registry-of-checks)."""
    r = subprocess.run(["python3", "test_suite.py"], cwd=tree, capture_output=True, text=True)
    return set(re.findall(r"^FAIL\s+(.+?)(?::|$)", r.stdout, re.M)), r


def land_on_master(regate=None, tries=3):
    """Move master (checked out in C.MAIN, where people edit) to `integ`. The merge goes through stash_ff, so an
    uncommitted edit to a file the landing also changes no longer stops it: the edits are carried across, and only a
    real textual conflict with them makes the landing wait (the merge is undone, the edits are exactly as they were).

    Master moves while a round gates (other lanes land here too, and a round takes minutes), so "master moved" is the
    normal case on a busy machine, not an error. Redoing the whole round never converges there: it was the reason a
    24-branch backlog could not land (2026-11-12). Instead the round absorbs it:
      - master moved in no file, or only controller files: merge the gated tree over it, as before;
      - master moved in real files: merge master INTO the round, re-run the landing gate (REGATE, the same cheap gate)
        on that result so what lands is exactly what was gated, and retry; a textual conflict or a red re-gate stops
        the landing with master untouched."""
    for attempt in range(tries):
        st, detail = SF.merge(C.MAIN, "--ff-only", "integ")
        if st == "ok":
            return
        if st == "blocked":
            sys.exit("landing waits: %s" % detail)
        base = C.git("merge-base", "master", "integ", cwd=C.MAIN)
        moved = C.git("diff", "--name-only", base, "master", cwd=C.MAIN).splitlines()
        if all(f in CONTROLLER_FILES for f in moved):
            st, detail = SF.merge(C.MAIN, "--no-edit", "-m", "integrate: merge gated tree over controller-tool commits", "integ")
            if st == "ok":
                return
            sys.exit("landing waits: %s" % detail)
        r = subprocess.run(["git", "merge", "--no-edit", "master"], cwd=INTEG, capture_output=True, text=True)
        if r.returncode:
            subprocess.run(["git", "merge", "--abort"], cwd=INTEG)
            sys.exit("master moved under the round (%s) and conflicts with it: redo the round" % ", ".join(moved[:5]))
        print("master moved (%s): merged it into the round%s; retrying the landing"
              % (", ".join(moved[:5]), " and re-gating" if regate else ""))
        if regate and regate() != 0:
            sys.exit("RED after master moved (%s): master untouched; redo the round" % ", ".join(moved[:5]))
    sys.exit("master kept moving under the round (%d tries): redo the round" % tries)


def mark_landed(merged):
    """Mark the merged tasks integrated, but only once every one of their commits is on master: the state means landed."""
    with C.registry() as reg:
        for n in merged:
            left = C.ahead(reg[n])
            if left:
                sys.exit("refusing to mark %s integrated: %d commit(s) of %s are not on master" % (n, left, reg[n]["branch"]))
            reg[n]["state"] = "integrated"
    for n in merged:                         # landing is not finished until the tree and branch are gone too
        C.retire_landed(n)


def has_notestcase(branch):
    """Whether some commit master lacks carries a line `NOTESTCASE: <reason>`: a reviewer's recorded decision that this
    deletion is justified without a test (the doc is obsolete or a duplicate, the fix already landed under a named
    commit, or an existing test the reviewer ran covers it). The reason is required: an empty marker is no decision."""
    log = C.git("log", "master.." + branch, "--format=%B", check=False)
    return bool(re.search(r"^NOTESTCASE:[ \t]*\S", log, re.M))


PROOF_DEPTH = 2          # a reviewer that finishes with neither a test, a NOTESTCASE nor a restored doc is reviewed once more


def enqueue_proof_review(name, t, deleted):
    """A finished branch that deletes a bug doc but changes no test is handed to a REVIEWER, not to a person. The
    deletion is a claim, not proof (2026-11-11: a one-commit branch deleted an open doc with no test and landed). The
    reviewer, a worker starting on the branch, decides one of three things and records it in a commit:
      TEST        the fix is real but unproven: it writes the regression test;
      NOTESTCASE  the deletion is justified without one: it commits a `NOTESTCASE: <reason and evidence>` line;
      (restore)   neither can be shown: it puts the doc back, so the bug is open again.
    The branch lands once it has a changed test file, a NOTESTCASE line from a `fix-proof-*` task, or no deletion."""
    import argparse as _ap
    if C.fixer_depth(name, t, "proof_depth") >= PROOF_DEPTH:
        _cap_merge_fix(name, "proof review depth cap: %s finished %d reviews with neither a test, a NOTESTCASE nor a "
                             "restored doc; it is abandoned" % (name, PROOF_DEPTH), kind="proof review depth")
        return
    task = ("Branch %s (a finished worker branch; original task: %s) deletes the bug doc(s) %s but changes no test file. "
            "A deletion is a claim, not proof. You are the REVIEWER: you start on that branch. Read the doc(s) as they are "
            "on master (`git show master:PATH`), the branch's diff (`git diff master...HEAD`) and its commit messages, then "
            "decide EXACTLY ONE of the outcomes below. Both TEST and NOTESTCASE are legitimate and both land the branch: "
            "landing without a test is fine when there is a real reason, and a test is better when you can write one that "
            "means something. Prefer TEST when it is feasible; choose NOTESTCASE when a test would add nothing, and say why.\n"
            "1. TEST. The fix is real but unproven. Write a focused regression test at the repo root (`test_<area>_<what>.py`, "
            "narrow and fast, run under `python3 tools/memslot.py --gb 8 --label t --`) that exercises what the doc's "
            "Acceptance / Done-when / Test section asks for. A test that cannot fail proves nothing: say in the commit message "
            "which assertion would fail without the branch's change. Commit it.\n"
            "2. NOTESTCASE. The deletion is justified without a new test (a valid outcome, not a shortcut): the doc is obsolete, a duplicate, an index or "
            "planning doc, already fixed on master by a commit you can name, or its fix is covered by an EXISTING test you "
            "ran and name. Make a new commit whose message contains a line `NOTESTCASE: <the concrete reason and the "
            "evidence: the commit hash, or the test file you ran and its result>`. If you cannot name the evidence you may "
            "not choose this.\n"
            "3. If neither can be shown, the bug is not proven fixed: restore the doc(s) (`git show master:PATH > PATH`, "
            "then commit) and say why.\n"
            "Do not change the fix itself unless review shows it is wrong. You are a light worker: no gate, no self-host "
            "build, never git stash. Finish with the REPORT block, naming which of TEST / NOTESTCASE / restored you chose, "
            "and a CONTROL-STATUS line."
            % (t["branch"], t["summary"][:150], ", ".join(deleted)))
    if name.startswith("fix-proof-"):
        # A repeat review. The first reviewer finished and was NOT accepted, and without being told so this one repeats it
        # (2026-11-23: three reviewers in a row committed `NOTESTASE:`, each amending the last one's typo, until the depth
        # cap fired; the landing check wants exactly `NOTESTCASE:` at the start of a line). Say what was seen and why it failed.
        seen = C.git("log", "master.." + t["branch"], "--format=--- %h%n%B", check=False)[:3000]
        task += ("\n\nTHIS IS A REPEAT REVIEW. A previous reviewer already finished on this branch and its result was NOT "
                 "accepted: the commits below carry no changed test file, no line that begins exactly `NOTESTCASE:` "
                 "(spelled N-O-T-E-S-T-C-A-S-E, a colon, then a non-empty reason, at the START of a line), and the doc(s) are "
                 "not restored. Check the spelling of any marker below first. Do not amend: add a NEW commit, then confirm "
                 "with `git log master..HEAD --format=%%B | grep -n '^NOTESTCASE:'`. If you cannot honestly name evidence "
                 "that the bug is fixed, restore the doc instead; a doc that records an unresolved residual must be restored."
                 "\nCommits on the branch that master lacks:\n" + seen)
    pname = C.free_task_name("fix-proof-" + name)
    C.cmd_enqueue(_ap.Namespace(name=pname, claim=t["claims"] or ["task:" + pname], task=task, task_file=None,
                                file=[], base=t["branch"], needs=[], model=None, cls=t.get("cls"),
                                meta=C.depth_meta(t, "proof_depth", name)))
    with C.registry() as reg:
        reg[name]["state"] = "superseded"
        reg[name]["fixer"] = pname          # the reviewer owns this branch: never hand the same one out twice
    C.retire_task(name)                     # its tree goes; the branch is the reviewer's base


def deletes_doc_without_test(deleted, changed):
    """A branch that deletes an open bug doc is only landed by the integrator when it also changes a test file: the
    doc's named test is then part of the same change. Without one, a deleted doc is a claim, not a proof (2026-11-11:
    a one-commit branch deleted an open doc with no test and was a normal landing candidate)."""
    return bool(deleted) and not any(os.path.basename(p).startswith("test_") and p.endswith(".py") for p in changed)


def failing_files(suite_log):
    """The failing stdlib files a suite.log names under `UNEXPECTED failed files:` (empty when it has no such
    section, or the log is unreadable). The sweep prints one `  <file>` line per failure, each followed by a deeper-
    indented error line."""
    files, inside = [], False
    try:
        lines = open(suite_log, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return files
    for line in lines:
        if line.startswith("UNEXPECTED failed files:"):
            inside = True
        elif inside and line.startswith("  ") and not line.startswith("    "):
            files.append(line.strip())
        elif inside and line.startswith("    "):
            continue                                 # the error line under a file
        elif inside and line.strip():
            break                                    # the next section starts
    return files


def is_preexisting(job, branch_files, master_files):
    """Whether JOB's failure is master's, not the branch's. A job that is red on master is forgiven only when every
    file it fails on the branch it also fails on master: a job-level comparison let a batch that broke 208 more stdlib
    files land because `stdlib-syntax` was already red for 7 others (2026-11-15, ae41bf838). `master_files` is None
    when master passes the job; a job that reports no files (nothing to compare) keeps the job-level rule."""
    if master_files is None:
        return False
    if not branch_files:
        return True
    return set(branch_files) <= set(master_files)


def red_on_master(job):
    """The files JOB fails on master itself, as a list (empty when the job reports no files), or None when master
    passes it. Run on a snapshot of master, so the shared tree is not touched."""
    d = tempfile.mkdtemp(prefix="masterred_")
    try:
        subprocess.run("git archive master | tar -x -C %s" % d, shell=True, cwd=C.MAIN, check=True)
        if run(["python3", "tools/suite.py", job], d, os.path.join(d, "job.log")) == 0:
            return None
        return failing_files(os.path.join(d, "build", "suite.log"))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def pick_candidates(only=None, allow_dirty=(), quiet=False, ignore_verdict=(), proof_out=None, stuck_out=None):
    """Tasks whose worker has exited with commits, a clean tree and a DONE verdict: only a finished bug is integrated."""
    cands = []
    say = (lambda *_: None) if quiet else print
    dropped = C.dropped_branches() if stuck_out is not None else {}   # only the LAND-doc filing consults it
    for name, t in sorted(C.load().items(), key=lambda kv: kv[1]["slot"]):
        if only and name not in only:
            continue
        if t.get("hold") and not (only and name in only):
            continue                                         # held (control.py hold): built in advance, released later
        st = C.state_of(t)
        if st == "running":
            continue                                         # a DONE-but-alive worker is finishing cleanup
        # A DONE task that a later restart superseded is still FINISHED work: superseding it does not
        # unsolve the bug. Excluding it stranded 1030 fixed branches — the doc stayed on master and the
        # feed's DONE ratchet then skipped it forever, a dead end with no path forward.
        if st not in ("exited-ok", "exited-err", "integration-failed", "superseded", "abandoned"):
            continue
        if t.get("merge_capped"):
            continue                        # the merge-fix chain was stopped (depth cap, or no doc for a fixer to serve)
        if t.get("fixer"):
            continue                        # a merge/red fixer owns this branch; re-probing it would queue a second one
        if (stuck_out is not None and st in ("exited-ok", "exited-err") and C.verdict(t) != "DONE" and C.ahead(t)
                and not C.doc_exists_for(t.get("claims") or [])):
            # not DONE, so nothing lands it, and its doc is gone, so continue_partial has no doc to continue it on:
            # without a LAND doc these commits would sit for ever. Unless the land worker already DROPped this tip:
            # that LAND doc was deleted on purpose, and filing it again would re-ask a decided question.
            tip = C.git("rev-parse", "--verify", "-q", t["branch"], cwd=C.MAIN, check=False)
            if dropped.get(t["branch"]) == tip:
                say("skip %s: its LAND doc was DROPped at this tip" % name)
            else:
                stuck_out.append((name, "worker says %s, not DONE, and no bug doc is left to continue it on"
                                  % (C.verdict(t) or "nothing"), ""))
            continue
        if C.verdict(t) != "DONE" and name not in ignore_verdict:
            say("skip %s: worker says %s, not DONE (the swarm continues it)" % (name, C.verdict(t) or "nothing")); continue
        if not C.ahead(t):
            say("skip %s: no commits" % name); continue
        if C.tree_extras(t["worktree"]) and name not in allow_dirty:
            say("skip %s: dirty worktree (unfinished)" % name)
            if stuck_out is not None and st in ("exited-ok", "exited-err"):
                extras = C.tree_extras(t["worktree"])
                stuck_out.append((name, "DONE, but its worktree %s has uncommitted work" % t["worktree"],
                                  "Uncommitted entries: %s%s. Commit what belongs to the change, discard the rest."
                                  % (", ".join(extras[:12]), " ..." if len(extras) > 12 else "")))
            continue
        deleted = [p for p in C.git("diff", "--name-only", "--diff-filter=D", "master...%s" % t["branch"],
                                    check=False).split() if p.startswith("bugs/") and p.endswith(".md")
                   and not os.path.basename(p).startswith("LAND-")]   # a LAND doc's DROP is a decision, not a claimed fix
        changed = C.git("diff", "--name-only", "master...%s" % t["branch"], check=False).split()
        if deletes_doc_without_test(deleted, changed) and not (name.startswith("fix-proof-") and has_notestcase(t["branch"])):
            say("skip %s: deletes %s with no test file changed; a reviewer decides TEST or NOTESTCASE (fix-proof-*)"
                % (name, " ".join(deleted)))
            if proof_out is not None:
                proof_out.append((name, deleted))
            continue
        cands.append(name)
    return cands




def branch_age(t):
    """One line on how old a branch's unlanded work is: first and last commit date, commits ahead of and behind master,
    and the task's start. Never raises: a gone branch reports what is still known."""
    out = []
    br = t.get("branch", "")
    try:
        ahead = C.git("rev-list", "--count", "master..%s" % br, cwd=C.MAIN, check=False)
        behind = C.git("rev-list", "--count", "%s..master" % br, cwd=C.MAIN, check=False)
        last = C.git("log", "-1", "--format=%cs", br, cwd=C.MAIN, check=False)
        first = C.git("log", "--reverse", "--format=%cs", "master..%s" % br, cwd=C.MAIN, check=False).splitlines()
        if last:
            out.append("last commit %s%s; %s commit(s) ahead of master, %s behind it" % (
                last, (", first unlanded commit %s" % first[0]) if first else "", ahead or "?", behind or "?"))
    except Exception:
        pass
    if t.get("started"):
        out.append("task started %s" % t["started"])
    return "; ".join(out) or "unknown (branch not readable)"


def land_doc(name, t, reason, detail=""):
    """A finished branch that cannot land and that no fixer chain will carry is not left to loop: it gets an
    ASSESSMENT doc (land, adapt or drop: the worker decides, with the branch's age in front of it), bugs/LAND-<root>.md, which the feeder routes like any bug (a worker picks it up on any free slot, drain
    mode starts it first, several workers can hunt several of these at once) while the integrator lands everything else
    unbothered. The doc names the branch and what stopped it, and its Status section accumulates one dated entry per
    attempt, so the work survives across workers and days. An existing doc gets a new Status entry instead of a second
    doc. Returns the doc path."""
    root = re.sub(r"^(fix-(merge|proof|red|orch|gate|landed)-)+", "", name)
    root = re.sub(r"^(bug-)?(land-)?", "", root)
    root = re.sub(r"[^\w.-]+", "-", root)[:60].strip("-")
    p = os.path.join(C.MAIN, "bugs", "LAND-%s.md" % root)
    # The tip is saved at once, so a DROP (or a later cleanup of the branch) never loses the work: the doc can always
    # name `refs/archive/<branch>`. Re-filing moves the ref to the newest tip.
    sha = C.git("rev-parse", "--verify", "-q", t["branch"], cwd=C.MAIN, check=False)
    if sha:
        C.git("update-ref", C.ARCHIVE_REF + t["branch"], sha, cwd=C.MAIN, check=False)
    stamp = time.strftime("%F %T")
    # The Status entry's detail gets the same sanitize as the summary below, on BOTH paths (a new
    # doc and an append to an existing one): `hand_to_land_doc` puts the merge's conflicting-file
    # paths in it, and a modify/delete conflict names a doc master has already deleted -- written
    # verbatim, that path is a dangling citation from the entry's first commit, and a brand-new
    # LAND doc's 0 ratchet ceiling makes doc-refs red on arrival. A citation that resolves is
    # left alone, so a conflicting file that still exists keeps its path.
    import dangling_doc_refs as DDR  # lazy: see the summary sanitize below
    entry = "- %s: %s (%s)%s\n" % (stamp, reason, branch_age(t), ("\n  " + DDR.sanitize_text(detail.strip(), root=C.MAIN).replace("\n", "\n  ")) if detail.strip() else "")
    if os.path.exists(p):
        with open(p) as f:
            body = f.read()
        if "## Status" not in body:
            body += "\n## Status\n"
        with open(p, "w") as f:
            f.write(body.rstrip("\n") + "\n" + entry)
    else:
        # The task summary quotes the worker's task file, which names the bug doc as `bugs/<doc>.md`; when the
        # branch being filed is the fix, that doc has already been deleted, and the citation would be dangling
        # from the doc's first commit (a brand-new file has a 0 ceiling in the doc-refs ratchet). Sanitize it:
        # a citation of a doc this tree no longer has becomes the bare stem plus "(deleted)", in both ratchet
        # classes, and a citation that resolves is left alone.
        summary = DDR.sanitize_text((t.get("summary") or "")[:300], root=C.MAIN)
        claims = ", ".join(t.get("claims") or []) or "(none)"
        with open(p, "w") as f:
            f.write(
                "# Land: should finished branch %s land?\n\n"
                "**Branch:** `%s` (task `%s`; its tip is also saved as `refs/archive/%s`, so dropping it loses nothing).\n"
                "**Age:** %s\n"
                "**Original work:** %s\n**Original claims:** %s\n\n"
                "This branch holds finished work that is not on master, and nothing is landing or continuing it. Sort it out:\n"
                "decide what it is worth now, then act on the decision. Use your judgment; landing is one outcome of three.\n\n"
                "Assess first (record the findings in Status):\n"
                "- Does the branch's own test still fail on master and pass on the branch? If master already passes it, the bug\n"
                "  may be fixed another way.\n"
                "- Does master now solve the same problem differently or better (same files rewritten, the doc's subject gone,\n"
                "  the function replaced)? Then the branch is obsolete.\n"
                "- Is the change still correct and wanted against today's master, or was it written for a design that moved on?\n"
                "- How stale is it, and how much of it merges cleanly?\n\n"
                "Then do ONE of:\n"
                "- **LAND**: start from master, bring in the NEWEST branch named in Status (`git merge <it>`, or cherry-pick), resolve\n"
                "  conflicts keeping both sides' intent, make the result coherent, run the narrow tests that cover the files\n"
                "  involved plus the branch's own tests, and commit.\n"
                "- **ADAPT**: land only the part that is still right, rewritten against master, and say what you left out and why.\n"
                "- **DROP**: land nothing. The reason goes in the commit message that deletes this doc.\n"
                "In every case, `git rm` this doc in your commit (then `python3 tools/dangling_doc_refs.py --ratchet`). If the\n"
                "original bug is still open, leave its own doc alone.\n\n"
                "## Done when\n\nA commit exists that records the decision: the change (LAND/ADAPT) or the reason it was dropped\n"
                "(DROP), and this doc is gone.\n\n"
                "## Status\n%s"
                % (name, t["branch"], name, t["branch"], branch_age(t), summary, claims, entry))
    commit_doc(p, "land: %s cannot land (%s); the doc is the work\n\nFiled by the integrator." % (name, reason.split(":")[0][:60]))
    print("land doc %s: %s" % (os.path.relpath(p, C.MAIN), reason), flush=True)
    return p


def _cap_merge_fix(name, why, kind=None):
    """Stop handing NAME to merge fixers. `merge_capped` is what pick_candidates reads: the state alone is not enough,
    because abandoned/superseded branches are still landing candidates (their work is finished), so without the flag
    a capped branch conflicted and was "capped" again on every pass, forever."""
    with C.registry() as reg:
        if name not in reg:               # retired since the batch was built: nothing to cap, and no KeyError to end the pass
            print("cap: %s is no longer registered; nothing to cap (%s)" % (name, why), flush=True)
            return
        reg[name]["state"] = "abandoned"
        reg[name]["merge_capped"] = why
    print(why, flush=True)
    if kind:
        # A depth cap is a symptom: either the chain is converging and the cap is too tight, or the orchestration is
        # looping on a defect. A Sonnet reviewer decides which (FORWARD / FIXED / STOP); until it answers the branch
        # stays capped. Caps that are not about depth (no doc for a fixer to serve) get no reviewer: nothing to reset.
        C.enqueue_orch_review(name, kind, why)


# Files where two branches each ADD a block at the same place (every codegen fix appends its test and its
# `_run_isolated(...)` line at the end of run_tests). git calls that a conflict; keeping both blocks is the answer.
UNION_OK = ("test_gimple.py", "test_gimple_runner.py")


def conflict_lines(merge_stdout):
    """The `CONFLICT ...` lines of one `git merge`, complete (a tail of the output loses files)."""
    return "\n".join(l for l in merge_stdout.splitlines() if l.startswith("CONFLICT")) or merge_stdout[-600:]


def conflict_section(out, name):
    """The part of a probe's output that belongs to branch NAME: from its `CONFLICT name:` line to the next
    branch's line. A probe prints every branch one after another, so the whole output names every branch's files."""
    keep, on = [], False
    for l in out.splitlines():
        if l.startswith("CONFLICT %s:" % name):
            on = True
            continue
        if on and (re.match(r"CONFLICT \S+:$", l) or l.startswith(("merged ", "MERGED:", "(probe)", "(dry-run)"))):
            break
        if on:
            keep.append(l)
    return "\n".join(keep)


def union_resolve(tree):
    """A merge in TREE has stopped on conflicts. If every conflicted file is in UNION_OK, and in each of them one
    side of every conflict added lines where the other added different lines (the common ancestor has NOTHING
    there), keep both sides, check each file still parses, stage them and return True. Otherwise change nothing
    and return False. A conflict where both sides EDITED the same existing lines is never resolved here."""
    un = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"], cwd=tree, capture_output=True, text=True).stdout.split()
    if not un or any(f not in UNION_OK for f in un):
        return False
    done = {}
    for f in un:
        r = subprocess.run(["git", "checkout", "--conflict=diff3", "--", f], cwd=tree, capture_output=True, text=True)
        if r.returncode:
            return False
        out, state, base_lines = [], 0, 0
        with open(os.path.join(tree, f)) as fh:
            for l in fh.read().split("\n"):
                if l.startswith("<<<<<<< "):
                    state, base_lines = 1, 0
                elif state == 1 and l.startswith("||||||| "):
                    state = 2
                elif state == 2 and l == "=======":
                    if base_lines:
                        return False               # both sides rewrote existing lines: a real conflict
                    state = 3
                elif state == 3 and l.startswith(">>>>>>> "):
                    state = 0
                elif state == 2:
                    base_lines += 1
                else:
                    out.append(l)
        text = "\n".join(out)
        try:
            compile(text, f, "exec")
        except SyntaxError:
            return False
        done[f] = text
    for f, text in done.items():
        with open(os.path.join(tree, f), "w") as fh:
            fh.write(text)
        subprocess.run(["git", "add", "--", f], cwd=tree)
    return True


def hand_to_land_doc(name, t, conflict_text):
    """A branch that cannot merge onto master becomes a LAND doc (see land_doc), not a chain of fixer tasks: the doc
    persists across workers and days, a free slot picks it up (drain mode first), and the integrator lands everything
    else unbothered. The branch is capped (`merge_capped`): it is no longer a landing candidate and is never re-probed.
    The doc's newest `Branch:` Status line is where the next worker continues. This replaced the fix-merge-* fixer
    chain and its depth/idle caps (owner, 2026-11-15)."""
    files = sorted(set(l.split("Merge conflict in ")[-1].strip() for l in conflict_text.splitlines() if "Merge conflict in" in l))
    why = "conflicts with master"
    _cap_merge_fix(name, "land doc: %s %s" % (name, why))
    land_doc(name, t, why, "Branch: %s\nConflicting files: %s" % (t["branch"], ", ".join(files) or "see `git merge master`"))


def commit_doc(path, message):
    """Commit one doc onto master as a PATH-LIMITED commit. A worker is cut from a git commit, so a doc that is
    only an untracked file in MAIN is invisible to it and blocks the ledger merge (2026-11-13: "would be overwritten by
    merge", every job's marker held on verify-ledger). `commit --only -- <path>` takes that one path and leaves the rest
    of MAIN's index and working tree exactly as they were. Nothing is committed when the doc is already tracked and
    unchanged. A merge in progress (MERGE_HEAD) refuses the path-limited commit ("cannot do a partial commit during a
    merge"): the retry below waits for it to clear, bounded like the lock retry, and a filing that still cannot commit
    leaves MAIN exactly as it was — the path unstaged, a doc this call put there removed — because a doc left staged or
    untracked in MAIN is a phantom bug doc: the feed's globs read the working tree, but every worker starts from a
    master commit that does not have the doc, so feeding it spawns a worker with nothing to fix and nothing to `git rm`
    (2026-12-17: two LAND docs staged by exactly this failed filing were fed as real bugs, twice)."""
    top = C.git("rev-parse", "--show-toplevel", cwd=C.MAIN, check=False)
    if not top or os.path.realpath(top) != os.path.realpath(C.MAIN):
        # MAIN must be its own repository root. Otherwise `git add` would stage into an ENCLOSING repo (a scratch
        # directory under a worktree's .tmp does exactly this), and the commit would land in the wrong tree.
        sys.exit("gate doc %s: MAIN %s is not a git repository root (toplevel %r); refusing to commit into another repo"
                 % (path, C.MAIN, top))
    rel = os.path.relpath(path, C.MAIN)
    # Was the path tracked BEFORE this call? A failed filing must leave MAIN as it was: the path unstaged, and a doc
    # that was not tracked removed from disk too — `git reset` of a staged-new path drops the index entry but leaves
    # the file untracked, which is the same phantom (and still "would be overwritten by merge" fodder). A doc that
    # WAS tracked keeps its uncommitted edits (whatever appended them is not this call's to destroy); only the
    # brand-new doc this call was filing is removed.
    was_tracked = bool(C.git("ls-files", "--error-unmatch", "--", rel, cwd=C.MAIN, check=False))
    C.git("add", "--", rel, cwd=C.MAIN)
    if not C.git("diff", "--cached", "--name-only", "--", rel, cwd=C.MAIN):
        return
    # A concurrent git process (the integrator's probe merge, a worker's commit) can hold .git/MERGE_RR.lock or
    # index.lock for a moment: retry. C.git would sys.exit on the failure, and a SystemExit out of here ended the
    # swarm process silently (2026-11-14 13:43 and 2026-11-15 10:31, both "Unable to create .../MERGE_RR.lock").
    # A merge in progress gets the same bounded wait: one that is about to finish clears MERGE_HEAD and the next
    # attempt goes through; a stuck one (a conflict nobody resolved) exhausts the attempts and fails clean below.
    last = ""
    for attempt in range(6):
        r = subprocess.run(["git", "commit", "-q", "--only", "-m", message, "--", rel],
                           cwd=C.MAIN, capture_output=True, text=True)
        if r.returncode == 0:
            return
        last = (r.stderr or r.stdout).strip()
        if "nothing to commit" in (r.stdout + r.stderr):
            return                        # the doc's content is already on master: the record exists, nothing to add

        if "lock" not in last and "during a merge" not in last and "MERGE_HEAD" not in last:
            break
        time.sleep(2 + 2 * attempt)
    # The failed filing undoes what this call did, so MAIN keeps no trace of it: unstage the path (verified to
    # exit 0 DURING a merge — the "needs merge" warnings are for the unmerged paths reset is not asked about),
    # then remove the doc when this call is what put it on disk.
    C.git("reset", "-q", "--", rel, cwd=C.MAIN, check=False)
    if not was_tracked and os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass
    raise RuntimeError("could not commit %s: %s" % (rel, last[:300]))


def commit_gate_doc(path, job, branch):
    """Commit one gate doc (see commit_doc)."""
    commit_doc(path, "gate: %s is red on master (branch %s); the doc is the work\n\nFiled by the integrator's gate round."
               % (job, branch))


def _gate_off_patterns():
    """The anchored regexes tools/gates.json has turned OFF, or () when the
    file cannot be read (the self-tests run against a tree without one, and a
    missing policy file must not turn into a crash on the red-gate path)."""
    try:
        return tuple(C.gates_cfg().get("off", {}))
    except (OSError, ValueError):
        return ()


def gate_doc(culprit, t, failing, files=()):
    """A red landing gate is not handed to a chain of fresh workers. The gate's failure is a bug like any other, so it
    gets a doc: bugs/gate-<job>.md, one per failing job, which the feeder routes easy -> mid -> hard like every doc.
    The culprit is superseded (its claims release, so the doc can be worked on master) and held (`hold` keeps it out
    of the landing candidates, so it cannot go red again in a loop). With culprit None the job was already red on
    master: only the docs are written and no branch is held. An existing doc is left alone. Returns the doc paths.
    If no usable job name is given, nothing is attributed: no doc is invented and no branch is held (2026-11-12 a
    phantom "landing" job was invented from an empty failing list, and the swarm fed that doc to a worker). A job that
    tools/gates.json already turned OFF is not filed either: its OFF entry names the doc that tracks it, and a second
    doc for one bug makes two lanes work it."""
    # A job name becomes a file name: keep only things that are job names (never a path such as a failing stdlib file).
    jobs = [j for j in (failing or []) if re.fullmatch(r"[\w.-]+", j)]
    # A job that gates.json already turned OFF is already tracked by the doc its
    # OFF entry names (control.py gate off requires one). Filing a per-job doc
    # for it would be a second doc for one bug — the shape that gets two lanes
    # working the same failure — and it is how 2026-11-14 filed per-job gate
    # docs for bootstrap-stage2-dumps and bootstrap-stage3-dumps on top of the
    # recover-land OFF entry's long-standing report. The OFF entry is the
    # switch for that job, not a red this round has to file.
    off = _gate_off_patterns()
    already = [j for j in jobs if any(re.search(p, j) for p in off)]
    if already:
        print("gate job(s) already OFF in tools/gates.json (their entry's doc owns the "
              "red): %s — no new doc filed" % ", ".join(already))
        jobs = [j for j in jobs if j not in already]
    if not jobs:
        print("gate red but no failing job name needs a new doc (%r): nothing attributed, no branch held, no doc filed"
              % (failing,))
        return []
    branch = t["branch"] if t else "master"
    if culprit is not None:
        # Hold the culprit FIRST: if writing a doc fails, the branch must still stay out of the landing candidates,
        # or the next pass probes it, finds it red and fails the same way for ever.
        with C.registry() as reg:
            reg[culprit]["state"] = "superseded"
            reg[culprit]["hold"] = True
            reg[culprit]["gate_red"] = jobs
    if culprit is not None:
        C.retire_task(culprit)            # held for good: archive its tip, drop its tree and branch
    paths = []
    for j in jobs:
        p = os.path.join(C.MAIN, "bugs", "gate-%s.md" % j)
        paths.append(p)
        if not os.path.exists(p):
            with open(p, "w") as f:
                f.write(
                    "# Gate: %s is red on master\n\n"
                    "**Job:** `%s`. Created when branch `%s` (task `%s`) turned the gate red.\n"
                    "**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.\n\n"
                    "It is red on `%s`: reproduce it there (`python3 tools/suite.py %s`), then fix the cause. Do not skip or mark the test.\n"
                    % (j, j, branch, culprit or "master", branch, j))
                if files:
                    f.write("\nFailing files at the time:\n%s\n" % "\n".join("- `%s`" % x for x in files))
        # Tracked from the moment it exists, so a worktree cut from master sees it (an existing doc is left as written).
        commit_gate_doc(p, j, branch)
    return paths


def main():
    global INTEG
    sys.stdout.reconfigure(line_buffering=True)  # progress must be visible in a redirected log
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="merge and report, do nothing else: no gate, no landing, no fixers queued, no registry state changed")
    ap.add_argument("--only", nargs="*", help="restrict to these task names")
    ap.add_argument("--ignore-verdict", nargs="*", default=[], metavar="NAME",
                    help="take these named tasks although their worker's CONTROL-STATUS says BLOCKED or NEEDS-INFO; "
                         "an explicit decision by the owner, recorded in the landing log, never automatic")
    ap.add_argument("--jobs", nargs="*", metavar="JOB",
                    help="verify with just these suite jobs (e.g. bootstrap-stage1-transitive bootstrap-stage2-cc) "
                         "instead of the landing gate: the way a branch's heavy verification is done, by the one "
                         "integrator, never by a worker. A --jobs run only reports (it never fast-forwards master).")
    ap.add_argument("--probe", action="store_true",
                    help="PROBE: merge and gate the named branches exactly as a landing would, then report PROBE GREEN or "
                         "PROBE RED with the failing jobs, or PROBE REFUSED when there is nothing to check (all landing "
                         "jobs OFF: a refusal is not evidence against any candidate). It changes NO registry state and "
                         "never lands. The swarm uses it to find which branch breaks the gate (a binary search over the batch)")
    ap.add_argument("--no-fixers", action="store_true",
                    help="a conflicting branch is merely left out: no merge fixer is queued and nothing is superseded "
                         "(used by the bisect probes, which re-merge the same branches many times)")
    ap.add_argument("--fast", action="store_true",
                    help="FAST LANE for a branch that touches only test infrastructure/docs (infra_only): no project gate; "
                         "run the suite's own tests and the changed test files, and land on green")
    ap.add_argument("--quick", action="store_true",
                    help="run the quick tier first (self-host build + the fast jobs, minutes) and stop at the first red, "
                         "so a bad branch is rejected without paying for the full gate")
    ap.add_argument("--allow-dirty", nargs="*", default=[], metavar="NAME",
                    help="integrate these tasks although their worktree has uncommitted files (only COMMITTED "
                         "work is merged; save the stray edits first, e.g. as a patch under ../control-stray/)")
    ap.add_argument("--deadline", type=float, default=45, metavar="MINUTES",
                    help="the round's time bound, from the moment it takes the lock (default 45; 0 for none). A round "
                         "still running at its deadline has its own gate/confirm process group stopped (SIGTERM), "
                         "marks its tasks integration-failed and ends, so a stuck round cannot hold the lock for hours")
    a = ap.parse_args()

    # ONE integrator, ever. It is the single mass consumer of CPU and memory on the machine (a gate's
    # program-class jobs need 55 GB; a second gate beside it is 110), so being careful with it means
    # there is only one of it. flock, kernel-released when this process dies, so a crash cannot wedge it.
    # Opened WITHOUT truncation: a losing attempt must not wipe the holder's record (it used to, with "w").
    lock = take_integrator_lock(a.probe)
    now = time.time()
    ROUND.update(id="%d-%d" % (os.getpid(), int(now)), started=now, lock=lock, probe=a.probe,
                 deadline=(now + a.deadline * 60) if a.deadline else None)
    holder("start")

    cands = pick_candidates(a.only, a.allow_dirty, ignore_verdict=a.ignore_verdict)
    if a.only:                                       # the caller's order is the merge order (a bisect depends on it)
        cands = sorted(cands, key=lambda n: a.only.index(n))
    if not cands:
        print("nothing to integrate"); return

    if a.probe:
        # A probe gates in its own detached tree: it never touches ../work-integ or the `integ` branch, so probes can
        # run side by side. The tree is removed on every exit path.
        INTEG = os.path.join(C.PARENT, "work-probe-%s" % ROUND["id"])
        C.git("worktree", "add", "--detach", INTEG, "master")
        atexit.register(remove_probe_tree, INTEG)
    elif not os.path.isdir(INTEG):
        C.git("worktree", "add", "-B", "integ", INTEG, "master")
    else:
        C.git("switch", "-C", "integ", "master", cwd=INTEG)
    tasks = C.load()
    merged = []
    holder("merge")
    for name in cands:
        r = subprocess.run(["git", "merge", "--no-ff", "-m", "integrate %s" % name, tasks[name]["branch"]],
                           cwd=INTEG, capture_output=True, text=True)
        if r.returncode and union_resolve(INTEG):
            subprocess.run(["git", "commit", "-q", "--no-edit"], cwd=INTEG)
            merged.append(name); print("merged %s (append-only test conflicts kept both sides)" % name)
            continue
        if r.returncode:
            subprocess.run(["git", "merge", "--abort"], cwd=INTEG)
            print("CONFLICT %s:\n%s" % (name, conflict_lines(r.stdout)))
            if a.no_fixers or a.probe:               # a probe: just leave it out, no side effects
                print("(probe) %s conflicts: left out" % name)
            elif a.dry_run:                          # a dry run reports; it never enqueues fixers or touches the registry
                print("(dry-run) %s conflicts: left out" % name)
            else:
                hand_to_land_doc(name, tasks[name], r.stdout)   # caps the branch and files its LAND doc
        else:
            merged.append(name); print("merged %s" % name)
    print("MERGED: %s" % " ".join(merged))
    ROUND["merged"] = merged
    if not merged or a.dry_run:
        print("merged: %s (dry-run or nothing to gate)" % merged); return

    if a.fast:
        bad = [f for f in C.git("diff", "--name-only", "master...integ", cwd=INTEG).splitlines() if not is_infra_file(f)]
        if bad:
            print("NOT test infrastructure (%s): the fast lane refuses; use the gate" % ", ".join(bad[:5])); sys.exit(1)
        changed = [f for f in C.git("diff", "--name-only", "master...integ", cwd=INTEG).splitlines()
                   if f.startswith("test_") and f.endswith(".py")]
        checks = [["python3", "test_suite.py"], ["python3", "tools/suite.py", "smoke", "-j2"]]
        checks += [["python3", "tools/memslot.py", "--gb", "8", "--label", "fast:" + f, "--", "python3", f]
                   for f in changed if f != "test_suite.py"]
        print("fast lane for %s: %d check(s)" % (merged, len(checks)))
        base_fail, _ = test_failures(C.MAIN)          # what test_suite.py already reports red on master itself
        for c in checks:
            if c == ["python3", "test_suite.py"]:
                now_fail, r = test_failures(INTEG)
                open(os.path.join(INTEG, "fast.log"), "w").write(r.stdout + r.stderr)
                if now_fail - base_fail or (r.returncode != 0 and not now_fail):
                    print("RED in the fast lane: test_suite.py has NEW failures vs master: %s" % sorted(now_fail - base_fail))
                    with C.registry() as reg:
                        for n in merged: reg[n]["state"] = "integration-failed"
                    sys.exit(1)
                print("test_suite.py: no new failures vs master (still red on master itself: %s)" % sorted(base_fail & now_fail))
                continue
            if run(c, INTEG, os.path.join(INTEG, "fast.log")) != 0:
                with C.registry() as reg:
                    for n in merged: reg[n]["state"] = "integration-failed"
                print("RED in the fast lane: %s (see %s/fast.log); master untouched" % (" ".join(c[:4]), INTEG)); sys.exit(1)
        with master_lock():
            land_on_master()
        mark_landed(merged)
        print("GREEN (fast lane): master is now %s; integrated %s" % (C.git("rev-parse", "--short", "master"), merged))
        return
    if a.quick and not a.jobs:
        print("quick tier for %s: %s" % (merged, " ".join(QUICK)))
        qrc = run(["python3", "tools/suite.py"] + QUICK, INTEG, os.path.join(INTEG, "quick.log"))
        if qrc != 0:
            with C.registry() as reg:
                for n in merged: reg[n]["state"] = "integration-failed"
            print("RED in the quick tier (exit %d): master untouched; tasks marked integration-failed: %s" % (qrc, merged))
            print(subprocess.run("sed -n '/^FAILED:/,/^suite:/p' quick.log | head -12", shell=True, cwd=INTEG,
                                 capture_output=True, text=True).stdout)
            sys.exit(1)
    # A landing runs the cheap landing gate (tools/gates.json `landing`) minus every gate that is OFF for a backlog.
    # The full suite is NOT run here, and not by any landing path: tools/verify_landed.py runs it once per interval,
    # under this same lock, and files a fixer if it goes red.
    gate_cmd = ["python3", "tools/suite.py"] + (a.jobs if a.jobs else C.gates_cfg()["landing"] + C.gate_skip_args())
    # The landing gate can be OFF for a backlog (tools/gates.json). If every landing job is OFF there is nothing to
    # run, and the round is refused below rather than landed on zero evidence (2026-11-12: a round landed ungated after
    # the red was turned off, and broke stdlib-syntax on master).
    landing_left = [g for g in C.gates_cfg()["landing"]
                    if not any(re.search(pat, g) for pat in C.gates_cfg().get("off", {}))]
    if not a.jobs and not landing_left:
        # Nothing would be checked at all: landing anyway would fast-forward master on zero evidence. The OFF entries are
        # an audited decision (control.py gate off names a doc and a worker), but they are not a licence to land blind.
        msg = ("every landing job is OFF (%s): refusing to land %s ungated (master untouched). "
               "Re-enable one with `python3 tools/control.py gate on '<pattern>'` once the red is fixed"
               % (", ".join(C.gates_cfg()["landing"]), " ".join(merged)))
        if a.probe:
            # NOT "PROBE RED": a refused probe is not evidence against a candidate. The swarm reads PROBE GREEN/RED and
            # bisects RED to a culprit; a refusal must stop the round (probe() yields EMPTY) or every candidate looks
            # like the culprit and the first one is held and retired (2026-11-12: two finished branches were lost).
            print("PROBE REFUSED: " + msg)
            sys.exit(1)                      # no registry state either: a probe reports, it does not act
        with C.registry() as reg:
            for n in merged: reg[n]["state"] = "integration-failed"
        print(msg)
        sys.exit(1)
    else:
        print("gating %s: %s in %s (log %s/gate.log) ..." % (merged, " ".join(gate_cmd), INTEG, INTEG))
        regenerate_generated(INTEG)
        holder("gate")
        rc = run(gate_cmd, INTEG, os.path.join(INTEG, "gate.log"), step="gate")
    if a.jobs:
        print("--jobs run finished with exit %d; master NOT touched (only a full gate lands)" % rc)
        sys.exit(rc)
    failed = []
    if rc != 0 and not a.jobs:
        # A red gate under load is often a timeout, not a verdict (2026-09-30: gimplegenerators 450-616 s, runner's
        # 10 s per-program limit, each spawning a pointless fixer). Confirm it the way a human would: re-run exactly
        # the jobs that failed, ALONE, on the same tree. If they pass alone the red was contention, not the branch.
        failed = failed_job_names(os.path.join(INTEG, "gate.log"))
        if failed:
            print("gate red on %s: confirming by re-running them alone" % ", ".join(failed))
            holder("confirm")
            if run(["python3", "tools/suite.py"] + failed, INTEG, os.path.join(INTEG, "confirm.log"), step="confirm") == 0:
                print("the red did NOT reproduce when the failed jobs ran alone (load): treating the gate as green")
                rc = 0
            else:
                failed = failed_job_names(os.path.join(INTEG, "confirm.log")) or failed
            print("FAILED_JOBS: %s" % " ".join(failed))
    if rc != 0 and failed:
        bf = failing_files(os.path.join(INTEG, "build", "suite.log"))     # the branch's failing files (stdlib sweep)
        pre = []
        for j in failed:
            mf = red_on_master(j)
            new_files = [f for f in bf if f not in (mf or [])] if (j == "stdlib-syntax" and mf is not None) else []
            if j == "stdlib-syntax" and new_files:
                print("stdlib-syntax is red on master, but %d file(s) fail only with this round: %s"
                      % (len(new_files), " ".join(new_files[:10])))
            if is_preexisting(j, bf if j == "stdlib-syntax" else [], mf):
                pre.append(j)
        if pre:
            print("PRE-EXISTING on master (not this round's): %s; their docs are written, no branch is held" % " ".join(pre))
            if not a.probe:                  # a probe changes no state: it reports the pre-existing jobs, files nothing
                gate_doc(None, None, pre)
            failed = [j for j in failed if j not in pre]
            if not failed:
                print("no failing job is new against master: the round is judged on the jobs that master also passes")
                rc = 0
    judg = subprocess.run("grep -h -E '^skip [a-z_./]+:|FAILED: [0-9]+' build/suite.log gate.log | sort | uniq -c | tail -20",
                          shell=True, cwd=INTEG, capture_output=True, text=True).stdout
    open(os.path.join(INTEG, "gate-judgement.txt"), "w").write(judg)
    # The gate's exit code is not enough: 2026-09-29 it exited 0 with a job TIMEOUT that its own tally
    # had silently dropped. Any TIMEOUT/ERROR job line in suite.log makes the round red, whatever `make` said.
    bad = subprocess.run(r"grep -E '^\[ *[0-9]+/[0-9]+\] (TIMEOUT|ERROR) ' build/suite.log", shell=True, cwd=INTEG,
                         capture_output=True, text=True).stdout.strip()
    if rc == 0 and bad:
        print("gate exited 0 but suite.log records:\n" + bad + "\ntreating the round as RED")
        rc = 1
    if rc != 0 and not a.probe:
        # A red landing gate STOPS the round: master is untouched and the merged tasks are marked integration-failed
        # (the branches remain, so the next round re-tries them). gates.json is never edited to make a red round pass,
        # and the failing jobs get a doc so the failure is tracked instead of landed over.
        names = failed or re.findall(r"\] (?:TIMEOUT|ERROR) (\S+)", bad)
        if names:
            print("FAILED_JOBS: %s" % " ".join(names))
            gate_doc(None, None, names)
    if a.probe:
        jobs = failed_job_names(os.path.join(INTEG, "gate.log")) if rc else []
        files = failing_files(os.path.join(INTEG, "build", "suite.log")) if rc else []   # the sweep's own section
        print("PROBE %s: %s" % ("GREEN" if rc == 0 else "RED", " ".join(merged)))
        print("FAILED_JOBS: %s" % " ".join(jobs))
        print("FAILED_FILES: %s" % " ".join(files))
        sys.exit(rc)
    if rc == 0:
        holder("land")
        with master_lock():
            land_on_master(None if a.jobs else lambda: run(gate_cmd, INTEG, os.path.join(INTEG, "gate.log"), step="regate"))
        mark_landed(merged)
        print("GREEN: master fast-forwarded to %s; integrated %s" % (C.git("rev-parse", "--short", "master"), merged))
    else:
        with C.registry() as reg:
            for n in merged: reg[n]["state"] = "integration-failed"
        print("RED (exit %d): master untouched. tasks marked integration-failed: %s" % (rc, merged))
        print(subprocess.run("grep -E 'FAIL|ERROR|RESOURCE' build/suite.log | head -20", shell=True, cwd=INTEG,
                             capture_output=True, text=True).stdout)
        sys.exit(1)


def run_guarded(entry):
    """Run ENTRY (main). A --probe must end with exactly one verdict line. Any exception, or a SystemExit with a message,
    that escapes before the PROBE line used to leave swarm.probe() with nothing to classify: EMPTY, and re-probed
    unchanged forever. Now it prints `PROBE ERROR: ...` and exits 2, which swarm.classify_probe reads as ERROR."""
    if "--probe" not in sys.argv:
        return entry()
    try:
        return entry()
    except SystemExit as e:
        if isinstance(e.code, str):          # sys.exit("message"): the message is the failure, say so
            print("PROBE ERROR: %s" % e.code, flush=True)
            sys.exit(2)
        raise                                # an int exit (0/1) already printed its own verdict (PROBE RED/REFUSED)
    except BaseException as e:
        print("PROBE ERROR: %s: %s" % (type(e).__name__, str(e)[:300]), flush=True)
        sys.exit(2)


if __name__ == "__main__":
    run_guarded(main)
