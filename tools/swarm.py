#!/usr/bin/env python3
"""The light-gate swarm: keep N workers on bugs/ docs, land what they finish, verify after landing.

    python3 tools/swarm.py [--target N] [--interval 120]   # --target defaults to the pool total (tools/pool.json)

One pass, repeated:
  1. FEED    keep the queue stocked: each missing worker slot gets the next free bugs/ doc, formal docs included
             (bugs/ is easy class); not a doc any live task, queued task or external `control.py claim` holds. A doc
             is re-fed as long as nothing says stop. A doc whose bug report carries a line `STOP: <reason>` is NOT fed:
             the feeder logs the reason every pass it reaches that doc. That line is the only stop: there is no retry
             count. Each re-feed logs what the previous attempt produced (commits, or none).
  2. REFILL  `control.py refill --target N --prefix bug-,fix-` -- a worker that finishes frees its slot at once.
  3. LAND    finished bug-*/fix-* branches are merged by `integrate.py`; a conflicting branch is handed to a LAND doc
             (bugs/LAND-*.md) (integrate.hand_to_land_doc). The campaign is tools/pool.json `mode`: `build` lands everything fast
             in one pass; `drain` (the default) lands batches of 8,
             finishing work (fix-gate/fix-merge/fix-proof/fix-orch, bug-land-*) first, in priority.json order.
  4. VERIFY  after a landing, `verify_landed.py` (make check + stdlib-dylib) runs in the background on master; red files a
             fix-landed-* task that the next REFILL starts.
The integrator and the verifier each take their own flock, so only one of each ever runs."""
import argparse, atexit, fcntl, signal, glob, hashlib, json, os, re, subprocess, sys, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C
import integrate as I
import task_text as T

# exec_budget lives at the repo root, not in tools/: put the root on the path
# (the tu_grind.py/pydiff.py shape) so ctl/ctl_script below can run their
# steps through run_captured's CPU+wall bound. The root on sys.path is also
# what run_captured's lazy `from tools import procrun` needs.
_ROOT = os.path.dirname(HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from exec_budget import BudgetExceeded, run_captured  # noqa: E402

PREFIXES = ("bug-", "fix-")
CTL_TIMEOUT_S = 900          # a control.py step that is not done in 15 minutes is wedged, not slow; ctl/ctl_script use it as BOTH the wall and the CPU bound (see there)
def marker(word):
    """A doc's control line `WORD: <value>` as a regex. The line is written by workers inside Markdown, and the
    commonest way to write it is as a heading (`# SPLIT: ...`, 2026-11-12: a replan's perfectly good decomposition
    was ignored for that reason, the replan ran a second time, and a person had to delete the `# `), so a leading
    heading, quote, bullet or bold/code markup is accepted. Mid-line prose never matches: the word must start the line."""
    return re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]*|[-*+][ \t]+)?[*_`]*%s:[*_`]*[ \t]*(.+?)[ \t]*[*_`]*[ \t]*$" % word, re.M)


STOP = marker("STOP")   # the stop indicator: a line `STOP: <reason>` in the bug doc


def state_path():
    return os.path.join(C.ctl_dir(), "swarm.json")


def load_state():
    try:
        return json.load(open(state_path()))
    except (OSError, ValueError):
        return {"fed": {}}


_SEEN = {}                    # message key -> time it was last printed
REPEAT_QUIET_S = 3600         # an unchanged status line is printed again at most this often
COUNTER_LINES = ("guard:", "cleanup:", "config:", "feed ", "land:", "wait ", "held ")   # a count moving is not news


def log(msg):
    """Print one timestamped line, unless the same line was printed within REPEAT_QUIET_S. Passes run every few
    minutes and most of them find the same state as the last one, so the log used to be 90% repeats (356 `guard:`,
    246 `wait hard/...`, 209 `holding ...` in one run); a line that is an EVENT (a spawn, a landing, a retire) names
    a pid or a task and never repeats exactly. Counter lines compare with their digits blanked."""
    key = re.sub(r"\d+", "#", msg) if msg.startswith(COUNTER_LINES) else msg
    now = time.time()
    if now - _SEEN.get(key, -REPEAT_QUIET_S) < REPEAT_QUIET_S:
        return
    _SEEN[key] = now
    print("%s %s" % (time.strftime("%T"), msg), flush=True)


# The live-session guard, set once per pass by live_guard(). A task whose worktree an opencode session is still
# driving is BUSY: its agent is working, whatever the registry says (the CLI process may be gone while the session
# keeps running). Busy tasks are never retired, continued, landed, or cleaned, and their claims are held for the feed.
BUSY = {"names": set(), "claims": set()}

# The code this process is running, and the lock fd that proves it is the one swarm. Both are set in
# main() before the first pass; stale_code() compares the hash to the files now.
_CODE_HASH = None
_LOCK_FD = None
SCRIPT = os.path.abspath(__file__)


def code_hash():
    """Hash of every tools/*.py (name + contents): the code the swarm runs. Cheap (a few dozen small
    files) and content-based, so touching a file without changing it does not count as a change."""
    h = hashlib.sha1()
    for p in sorted(glob.glob(os.path.join(HERE, "*.py"))):
        h.update(os.path.relpath(p, HERE).encode())
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()


def stale_code():
    """Re-exec when tools/*.py no longer matches the code this process loaded. Python read the module
    once at start, so a fix landed after that (e2aca65eb, the reclass crash) keeps failing in memory
    every pass until a human restarts the swarm — 157 identical crashes in swarm.out. Re-exec at the
    pass boundary: the pid is unchanged, so the workers the swarm spawned stay its children. The lock
    fd is closed first, or the new image would see its own lock and exit. Never raises."""
    if _CODE_HASH is None or code_hash() == _CODE_HASH:
        return False
    log("tools/*.py changed (%s -> %s); reloading the swarm" % (_CODE_HASH[:8], code_hash()[:8]))
    global _LOCK_FD
    if _LOCK_FD is not None:
        try:
            os.close(_LOCK_FD)
        except OSError:
            pass
        _LOCK_FD = None
    try:
        os.execv(sys.executable, [sys.executable, SCRIPT] + sys.argv[1:])
    except Exception as e:                       # exec failed: keep the old code, try again next pass
        log("reload failed: %r; keeping the code this process loaded" % (e,))
    return False


def live_guard():
    """Refresh BUSY from the opencode sessions. Returns False when the listing cannot be read: the pass then changes
    nothing that depends on knowing what is live (no feed, continue, retire, land)."""
    try:
        dirs = C.live_session_dirs()
    except (RuntimeError, OSError, ValueError) as e:
        # fail closed: with no listing, "nothing is live" is unknown, and feeding or landing on that guess is how a
        # live worker gets a second one on its doc (2026-11-03). The pass does its bookkeeping and nothing else.
        log("guard: %s; session listing unreadable, this pass feeds and lands nothing" % e)
        BUSY["names"], BUSY["claims"] = set(), set()
        return False
    tasks = C.load()
    names = C.busy_task_names(dirs, tasks)
    claims = set()
    for n in names:
        claims.update(tasks[n].get("claims", []))
    BUSY["names"], BUSY["claims"] = names, claims
    log("guard: %d task(s) with a live opencode session in their tree" % len(names))
    return True


def drop_queued_busy():
    """A queued task that names a doc a busy session is working on would start a second worker on it: drop it."""
    for f in os.listdir(C.qdir()):
        if not f.endswith(".json"):
            continue
        path = os.path.join(C.qdir(), f)
        item = json.load(open(path))
        clash = sorted(set(item.get("claims", [])) & BUSY["claims"])
        if clash:
            os.remove(path)
            log("dropped queued %s: %s is held by a live session" % (item.get("name", f), ", ".join(clash)))


def apply_orch_reviews():
    """Act on the verdicts of orchestration reviewers (control.enqueue_orch_review), once per pass, BEFORE the feed and
    the retire step: a FORWARD reviewer that committed nothing is retired as a no-commit worker, and its log, where the
    verdict is, goes with its tree.
      FORWARD  the chain is converging: reset the cap now, the capped branch is handed to fixers again from depth 0.
      FIXED    the reviewer fixed the orchestration: wait until its branch has LANDED (its registry entry is gone), so
               the reset happens on the fixed code (a landing reloads the swarm), then reset.
      STOP / no verdict   the cap stays (a review that cannot help is not retried past MAX_CAP_REVIEWS)."""
    for path in C.sweep_review_docs():
        log("removed orchestration review doc %s: nothing still needs it" % os.path.relpath(path, C.MAIN))
    for name, t in C.load().items():
        cr = t.get("cap_review")
        if not cr or cr.get("applied"):
            continue
        rname = cr["reviewer"]
        r = C.load().get(rname)
        if cr.get("verdict") == "FIXED":          # recorded earlier: waiting for the fix to land
            if r is None:
                C.reset_cap(name, "FIXED")
                log("orchestration review of %s: FIXED and landed; the cap is reset, the new code handles it" % name)
            continue
        if r is None:
            log("orchestration review of %s: reviewer %s is gone without a verdict; it stays capped" % (name, rname))
            with C.registry() as reg:
                reg[name]["cap_review"]["applied"] = "no verdict"
            continue
        if C.state_of(r) == "running":
            continue
        v = C.orch_verdict(r)
        if v == "FORWARD":
            C.reset_cap(name, "FORWARD")
            log("orchestration review of %s: FORWARD (%s); the cap is reset and the chain may continue" % (name, rname))
        elif v == "FIXED":
            with C.registry() as reg:
                reg[name]["cap_review"]["verdict"] = "FIXED"
            log("orchestration review of %s: FIXED by %s; the cap is reset once its fix has landed" % (name, rname))
        else:
            with C.registry() as reg:
                reg[name]["cap_review"]["applied"] = v or "no verdict"
                reg[name]["cap_review"]["verdict"] = v or "none"
            log("orchestration review of %s: %s by %s; it stays capped (see %s)"
                % (name, v or "no ORCH-VERDICT line", rname, cr.get("doc", "its review doc")))


def drop_queued_unserved(unserved):
    """A queued task whose class no slot serves can never start, and its claim keeps the doc from the only thing that
    can move it: the replan skips a doc whose claim a queued task holds. 2026-11-12: `bug-hard-suite-gimplerunner-part2`
    waited for a `hard` slot that does not exist, and `SUITE_gimplerunner-part2` was never decomposed. The queue entry
    is dropped (the feed or the replan re-queues the doc at a class that can run it). Returns how many were dropped."""
    n = 0
    for f in os.listdir(C.qdir()):
        if not f.endswith(".json"):
            continue
        path = os.path.join(C.qdir(), f)
        item = json.load(open(path))
        if item.get("cls") in unserved:
            os.remove(path)
            log("dropped queued %s: its class %s has no slot, so it could never start (its doc is replanned instead)"
                % (item.get("name", f), item["cls"]))
            n += 1
    return n


def busy_by_class():
    """Running workers per task class: a task counts in its own class (its `cls`), whichever slot it runs on, so a
    slot that also takes another class does not hide that class's load. Stale registry entries (a dead pid still
    marked running) are not counted, or a dead worker would pin its class at capacity forever."""
    pool = C.load_pool()
    slot_cls = {sl["name"]: C.slot_class(sl) for sl in pool["slots"]}
    busy = {c: 0 for c in C.CLASSES}
    tasks = C.load()
    live = C.live_names(tasks) or frozenset()        # the same working rule as control.running_by_slot
    for name, t in tasks.items():
        if C._working(name, t) and (C.alive(t.get("pid")) or name in live):
            busy[t.get("cls") or slot_cls.get(t.get("pool"), "easy")] += 1
    return busy


def held_claims():
    held = set(BUSY["claims"])                  # a live session holds its docs, whatever its registry state
    for t in C.load().values():
        if C.holds_claims(t):                   # the same rule spawn uses: live work, or commits not yet landed
            held.update(t.get("claims", []))
    for f in os.listdir(C.qdir()):
        if f.endswith(".json"):
            held.update(json.load(open(os.path.join(C.qdir(), f))).get("claims", []))
    for e in C.external().values():
        held.update(e["claims"])
    return held


def stop_reason(doc):
    """The reason in the doc's `STOP:` line, or None. A missing doc has no stop (the feed reads it from the glob)."""
    try:
        m = STOP.search(open(os.path.join(C.MAIN, doc_path(doc)), encoding="utf-8").read())
    except OSError:
        return None
    return m.group(1) if m else None


def doc_hash(doc):
    """Content hash of the doc now (None if it is gone): a no-progress attempt is re-fed only once this changes."""
    try:
        return hashlib.sha1(open(os.path.join(C.MAIN, doc_path(doc)), "rb").read()).hexdigest()
    except OSError:
        return None


def skip_hits(base, skips):
    """The pool's skip patterns that a doc's base name matches (empty when it is a real bug doc). The one test every
    path that picks docs uses: the feed, the replan, and the explanation of a wedged doc."""
    return [x for x in skips if base.startswith(x) or x in base]


def master_docs():
    """The bugs/ paths MASTER has (relative to C.MAIN: a top-level doc, a "mid/" or "hard/" one,
    a parked record), as a set.

    The feeder's contract: a worker is cut FROM master, so a doc that exists only in MAIN's working tree or
    index — staged by a commit_doc whose filing failed, left by a reclass that died, hand-written — is
    invisible to any worker it queues: the worker starts from a master commit, finds no doc, and has
    nothing to fix and nothing to `git rm` (2026-12-17: two LAND docs staged on top of a conflicted merge
    were fed as real bugs, one worker each, both with empty trees — the ORCH phantom-LAND-doc bug). An
    unreadable master yields the empty set: queue nothing and say so, rather than fall back to the
    worktree view — that fallback IS the bug."""
    r = subprocess.run(["git", "ls-tree", "-r", "--name-only", "master", "--", "bugs"],
                       cwd=C.MAIN, capture_output=True, text=True)
    if r.returncode:
        log("master docs: cannot read master's bugs/ tree (%s); no doc is queueable until it can be read"
            % ((r.stderr or r.stdout).strip()[:200]))
        return set()
    return set(r.stdout.split())


def bug_docs(base):
    """Every bugs/ doc (rel path without .md) whose base name is `base` AND that exists on master (see
    master_docs): every caller asks "is this claim's doc real" — the survey's "the doc IS on master", a
    reclass's move target, a continuation's doc path — and a worktree-only file is not a doc any worker
    cut from master can see."""
    on_master = master_docs()
    return [os.path.relpath(p, os.path.join(C.MAIN, "bugs"))[:-3]
            for p in glob.glob(os.path.join(C.MAIN, "bugs", "**", base + ".md"), recursive=True)
            if os.path.relpath(p, C.MAIN) in on_master]


def last_attempt(base):
    """Summary of the most recent registry task that held this doc, for the feed log: its commits, or none."""
    tasks = [t for t in C.load().values() if "bug:" + base in t.get("claims", [])]
    if not tasks:
        return None
    t = max(tasks, key=lambda t: t.get("started", ""))
    n = C.ahead(t)
    return "%d commit(s) (%s)" % (n, C.state_of(t)) if n else "NO commit (%s)" % C.state_of(t)


def task_name(doc):
    return ("bug-" + re.sub(r"[^a-z0-9]+", "-", doc.lower()))[:40].rstrip("-")


def doc_path(doc):
    return "bugs/%s.md" % doc


ESCALATE_AFTER = C.load_pool().get("classes", {}).get("escalate_after", 1)   # no-commit attempts before a doc moves up a class (pool.json)


CLASS_DIR = {"easy": "", "mid": "mid/", "hard": "hard/"}   # the class IS the directory: bugs/, bugs/mid/, bugs/hard/


def dir_class(doc):
    """A doc's class is where its file sits: bugs/<doc>.md is easy, bugs/mid/ mid, bugs/hard/ hard. bugs/ is the
    formal lane's and is not in the swarm's feed globs, so it has no class here."""
    head = doc.split("/", 1)[0] if "/" in doc else ""
    return {"mid": "mid", "hard": "hard"}.get(head, "easy")


def doc_class(doc, st, base):
    """The class a doc is queued in: where its file is. A reclass moves the file (apply_moves), so there is no second
    record to disagree with the location."""
    return dir_class(doc)


def escalate(c):
    i = C.CLASSES.index(c)
    return C.CLASSES[i + 1] if i + 1 < len(C.CLASSES) else None


def enqueue_doc(doc, base, cls, name, start=None):
    """Queue one worker on DOC in class CLS. START names the branch a continuation resumes; otherwise the doc's newest
    unlanded attempt decides where the worker starts (tools/task_text.py), and master when there is none. Returns True
    when the queue took it."""
    p = T.plan(doc, continue_from=start)
    if start and not p["start_branch"]:        # the branch no longer has the doc (it was fixed there): start from master
        log("%s: its branch %s has no doc; starting from master" % (doc, start))
    cmd = [sys.executable, os.path.join(HERE, "control.py"), "enqueue", name,
           *sum((["--claim", c] for c in C.doc_claims(base)), []), "--task", p["text"], "--cls", cls]
    if p["start_branch"]:
        cmd += ["--base", p["start_branch"]]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=C.MAIN).returncode == 0


def feed_docs(pool):
    """Every doc path the feeder considers this pass: the pool's `feed` globs over MAIN's working tree,
    intersected with the bugs/ tree master has (master_docs). The intersection is the phantom-doc fix: a
    doc that is only staged or untracked in MAIN is not queueable, because every worker starts from a
    master commit where the doc does not exist."""
    on_master = master_docs()
    return sorted(set(p for g in pool["feed"] for p in glob.glob(os.path.join(C.MAIN, g))
                      if os.path.relpath(p, C.MAIN) in on_master))


def feed():
    """Keep every pool slot supplied: enqueue queued tasks until the total running + queued reaches the pool's total
    slot count (plus one buffer), drawn from the pool's `feed` globs (skipping the pool's `skip` prefixes, and any doc
    a live task or external claim holds). Only docs MASTER has are considered (feed_docs). A doc's class decides which
    slots may run it (pick_slot), not whether it may be queued: we do not limit by class, only by each slot's own
    count."""
    global _DELETED_BASES
    pool = C.load_pool()
    _DELETED_BASES = deleted_bases_on_any_branch()
    try:
        skips = pool.get("skip", [])
        st = load_state()
        held, made = held_claims(), 0
        busy_slot = C.running_by_slot()
        # free slots, not total queued: queued tasks whose slots are full or whose class has no
        # slot must not block a free slot from getting work.
        need_total = sum(max(0, sl["count"] - busy_slot.get(sl["name"], 0)) for sl in pool["slots"])
        paths = feed_docs(pool)
        # Cheap (easy) docs first: under load, finish small wins before heavy work.
        def _cls_rank(p):
            rel = os.path.relpath(p, os.path.join(C.MAIN, "bugs"))
            doc = rel[:-3] if rel.endswith(".md") else rel
            c = dir_class(doc)
            return C.CLASSES.index(c) if c in C.CLASSES else 0
        paths = sorted(paths, key=lambda p: (_cls_rank(p), p))
        for p in paths:
            if need_total <= 0:
                log("feed: no free slot anywhere in the pool; %d doc(s) not considered this pass" % len(paths))
                break
            rel = os.path.relpath(p, os.path.join(C.MAIN, "bugs"))
            doc = rel[:-3] if rel.endswith(".md") else rel
            base = os.path.basename(doc)
            reason = block_reason(doc, st, pool, busy_slot, held)
            if reason:
                continue                       # the reason is a view (swarm.py --feed / --why), not a line per pass
            cls = doc_class(doc, st, base)
            name = task_name(doc)
            if name in C.load() or os.path.exists(os.path.join(C.qdir(), name + ".json")):
                # Is this the SAME doc already queued/running (same claim)? Then don't enqueue a duplicate
                # under a renamed name — that is what piled copies of one doc into the queue.
                existing_claims = None
                if name in C.load():
                    existing_claims = C.load()[name].get("claims")
                else:
                    try:
                        existing_claims = json.load(open(os.path.join(C.qdir(), name + ".json"))).get("claims")
                    except (OSError, ValueError):
                        existing_claims = None
                doc_claims = ["bug:" + os.path.basename(doc)]
                same_doc = (existing_claims is not None and existing_claims == doc_claims)
                if same_doc:
                    continue                # already queued/running; skip this pass
                name = C.free_task_name(name, 40 + 5)       # different doc, same truncated name: rename
                log("renamed %s: %s" % (doc, name))
            prev = last_attempt(base) if st["fed"].get(doc) else None
            if prev:
                log("re-feed %s: previous attempt %s" % (doc, prev))
            if not enqueue_doc(doc, base, cls, name):
                log("FAILED to queue %s (class %s)" % (doc, cls))
                continue
            made += 1
            need_total -= 1
            sl = C.pick_slot({"pool": None, "cls": cls}, busy_slot)
            if sl:
                busy_slot[sl["name"]] = busy_slot.get(sl["name"], 0) + 1
            else:
                log("queued %s but no slot accepts class %s" % (doc, cls))
            st["fed"][doc] = st["fed"].get(doc, 0) + 1
        json.dump(st, open(state_path(), "w"), indent=1)
        return made
    finally:
        _DELETED_BASES = None


_DELETED_BASES = None

def deleted_bases_on_any_branch():
    """All bug stems deleted on any branch (one git query for the whole feed pass)."""
    r = subprocess.run(["git", "log", "--all", "--diff-filter=D", "--name-only", "--", "bugs"],
                       capture_output=True, text=True, cwd=C.MAIN)
    bases = set()
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("bugs/") and line.endswith(".md"):
            bases.add(os.path.basename(line)[:-3])
    return bases


def deleted_on_a_branch(base):
    """Whether some branch has deleted this doc: the one git query the DONE ratchet needs, run before anything else."""
    if _DELETED_BASES is not None:
        return base in _DELETED_BASES
    r = subprocess.run(["git", "log", "--all", "--diff-filter=D", "--oneline", "--",
                        "bugs/%s.md" % base, "bugs/mid/%s.md" % base, "bugs/hard/%s.md" % base],
                       capture_output=True, text=True, cwd=C.MAIN)
    return bool(r.stdout.strip())


RESCUE_CAP = 2   # rescue tasks per pass: they are judgement work, and a flood would clog the easy queue


def _doc_deleted_on_master(base):
    """Whether master's history shows a bugs/ doc with this stem deleted (the class dirs, exact stem) —
    the survey's evidence for 'someone closed it outside the swarm; verify with the test case'."""
    r = subprocess.run(["git", "log", "master", "--diff-filter=D", "--oneline", "--",
                        "bugs/%s.md" % base, "bugs/mid/%s.md" % base, "bugs/hard/%s.md" % base],
                       capture_output=True, text=True, cwd=C.MAIN)
    return bool(r.stdout.strip())


def survey_dead_work(st, dry_run=False):
    """Dead attempts with unlanded commits whose origin doc is NOT on master — the families nothing
    else will ever pick up.

    The feeder globs bugs/ on master, so a doc that is gone (RENAMED — class moves and human renames
    keep most of the stem — deleted as fixed by work outside the swarm, or never landed from a branch
    at all) is invisible to it; continue_partial abandons those attempts with "no bug doc left: it is
    fixed", an assumption that is wrong in all three cases and leaves the work rotting in its
    worktree (cmd_cleanup refuses unmerged trees by design). This pass gathers the cheap evidence —
    rename candidates, the branch's own test files, whether master's history shows the doc deleted —
    and queues ONE rescue worker per claim family (the furthest-along attempt leads, the way
    task_text.start_from continues a doc), capped per pass.

    The worker's first job is the TEST-CASE verdict against current master: the doc's absence decides
    nothing. A passing test means the work is landed and the tree resets for cleanup; a failing one
    means the work is outstanding, and it moves to the CURRENT master tip — rebased, conflicts and
    all — before it lands. De-duplication: one marker per claim family keyed by the branch head, so
    a queued or handled rescue at the same tip is never repeated, and new commits on the branch
    (new work) re-arm it."""
    st.setdefault("rescued", {})
    reg = C.load()
    dropped = C.dropped_branches()        # a DROP decided at a branch's tip is terminal for that tip
    aheads = {}

    def _ahead(name, t):
        if name not in aheads:
            aheads[name] = C.ahead(t)
        return aheads[name]

    # Phase 1 — eligible dead attempts, grouped by their first bug:/gate: claim; the furthest-along
    # attempt (most commits, ties to the newer) leads each family.
    groups = {}
    running_claims, running_branches = set(), set()
    for name, t in reg.items():
        state = C.state_of(t)
        if state == "running":
            running_claims.update(t.get("claims", []))
            if t.get("branch"):
                running_branches.add(t["branch"])
            continue
        if not name.startswith(PREFIXES) or name in BUSY["names"]:
            continue
        # integrated = landed (its branch is on master); DONE belongs to the integrator.
        # abandoned / superseded are the swarm's own RELEASE markers (a continued round,
        # a spent restart chain) — they still count: the branch carries the work, and
        # for a family whose doc is gone nothing else will ever pick it up (the
        # prelude-sort family: every attempt abandoned, branches holding commits, the
        # doc never on master). The grouping takes the furthest along.
        if state == "integrated" or C.verdict(t) == "DONE":
            continue
        branch = t.get("branch") or ""
        claims = [c for c in t.get("claims", []) if c.startswith(("bug:", "gate:"))]
        if not branch or not claims or _ahead(name, t) <= 0:
            continue                      # retire_dead owns the no-commit ones; DONE belongs to the integrator
        if dropped.get(branch) == branch_head(branch):
            continue                      # the land worker DROPped this tip (its LAND doc is gone on purpose): not work to carry
        key = claims[0]
        cur = groups.get(key)
        if cur is None or (_ahead(name, t), t.get("started", "")) > (cur[1][0], cur[1][1].get("started", "")):
            groups[key] = (name, (_ahead(name, t), t))
    # Phase 2 — one rescue per family, capped. A family is spoken for by a RUNNING task's claim or
    # branch, or by any QUEUED task naming it (the queue files' raw text — the same cheap scan
    # classify_retirable_branches uses).
    qtext = ""
    for f in sorted(os.listdir(C.qdir())):
        if f.endswith(".json"):
            qtext += open(os.path.join(C.qdir(), f), errors="replace").read()
    n = 0
    for key in sorted(groups):
        if n >= RESCUE_CAP:
            log("rescue: cap %d per pass reached; %d famil(y/ies) wait for the next" % (RESCUE_CAP, len(groups) - n))
            break
        name, (ahead, t) = groups[key]
        branch = t["branch"]
        base = key.split(":", 1)[1]
        if key in running_claims or branch in running_branches or ('"%s"' % key) in qtext:
            continue
        if key.startswith("bug:") and bug_docs(base):
            continue                      # the doc IS on master (bugs/xhard/ parked records count here by
                                          # design, owner 2026-12-13: parked families are never re-rescued)
        head = branch_head(branch)
        marker = st["rescued"].get(key)
        if marker and marker.get("head") == head:
            mtask = marker.get("task") or ""
            if mtask in reg or os.path.exists(os.path.join(C.qdir(), mtask + ".json")):
                continue                  # that tip's rescue is queued, running, or landed
            # A stale marker: the rescue task is GONE (sync's stale-queue pruning ate
            # one before the rescue exemption existed; a hand-deletion does the same)
            # and the tip has not moved — re-arm the family instead of suppressing it
            # forever. A terminal registry entry still counts as handled: a spent
            # rescue chain is not re-queued by the survey; a person decides.
        is_bug = key.startswith("bug:")
        candidates = T.rename_candidates(base) if is_bug else []
        tests = T.branch_test_files(branch)
        deleted = _doc_deleted_on_master(base) if is_bug else False
        text = T.rescue_plan(branch, ahead, t.get("worktree"), base, candidates, tests, deleted,
                             is_bug=is_bug)
        slug = re.sub(r"[^a-z0-9-]+", "-", base.lower()).strip("-")
        rname = C.free_task_name("fix-rescue-" + slug, 60)
        cmd = [sys.executable, os.path.join(HERE, "control.py"), "enqueue", rname,
               *sum((["--claim", c] for c in t.get("claims", []) if c.startswith(("bug:", "gate:"))), []),
               "--task", text, "--cls", t.get("cls") or "easy", "--base", branch,
               "--meta", json.dumps({"rescue": name})]
        if dry_run:
            log("rescue(dry): %s -> %s on %s: %d commit(s), %s not on master%s"
                % (name, rname, branch, ahead, key,
                   ("; renamed-doc candidates: " + ", ".join(candidates)) if candidates else ""))
            n += 1
            continue
        if subprocess.run(cmd, capture_output=True, text=True, cwd=C.MAIN).returncode != 0:
            log("rescue: FAILED to queue %s for family %s" % (rname, key))
            continue
        st["rescued"][key] = {"head": head, "task": rname, "when": time.time()}
        log("rescue: queued %s for %s's dead attempt on %s (%d commit(s)); doc not on master — the "
            "worker's first job is the test-case verdict, and outstanding work rebases to the master tip"
            % (rname, name, branch, ahead))
        n += 1
    if not dry_run:
        json.dump(st, open(state_path(), "w"), indent=1)
    return n


def landable(base):
    """The tasks whose landing would resolve BASE: a DONE verdict, commits master lacks, and not
    already handed to a fixer. Cheap on purpose — only the tasks that name this doc, so `why` stays
    fast where a full pick_candidates sweep (a `git status` per worktree) would not be."""
    claim = "bug:" + base
    return [n for n, t in C.load().items()
            if claim in t.get("claims", []) and C.verdict(t) == "DONE"
            and C.ahead(t) > 0 and not t.get("fixer")]


def claim_held(base):
    """Whether BUG:BASE's claim is held, and by what. Cheap: only the tasks that name this doc pay
    for holds_claims (which runs `git rev-list` per task), not the whole registry."""
    claim = "bug:" + base
    if claim in BUSY["claims"]:
        return "a live opencode session is driving its tree"
    for n, t in C.load().items():
        if claim in t.get("claims", []) and C.holds_claims(t):
            return "task %s (%s)" % (n, C.state_of(t))
    for f in os.listdir(C.qdir()):
        if f.endswith(".json"):
            it = json.load(open(os.path.join(C.qdir(), f)))
            if claim in it.get("claims", []):
                return "queued task %s" % it.get("name", f)
    for n, e in C.external().items():
        if claim in e.get("claims", []):
            return "external claim %s" % n
    return None


def block_reason(doc, st, pool, busy, held):
    """The first feed condition that keeps DOC from being queued now, or None when it may be queued. The one verdict
    the feed and the views share, so a view can never disagree with what the feed does. `held` is the set of
    'bug:BASE' claims held now (held_claims()); `busy` is running_by_slot()."""
    base = os.path.basename(doc)
    cls = doc_class(doc, st, base)
    if skip_hits(base, pool.get("skip", [])):
        return "skip pattern: its name matches %s from the pool's skip list" % skip_hits(base, pool.get("skip", []))
    if "bug:" + base in held:
        return "held: a live task or an external claim holds it"
    # Same bug family (split parts) — don't queue another part while one is already queued/running.
    fam = "bug:" + base
    m = re.search(r"-part\d+$", fam)
    fam = fam[:m.start()] if m else fam
    for c in held:
        if not c.startswith("bug:"):
            continue
        cf = c
        mm = re.search(r"-part\d+$", cf)
        cf = cf[:mm.start()] if mm else cf
        if cf == fam:
            return "held: same bug family is already queued or running (%s)" % c
    np = T.no_progress_reason(base)
    if np:
        return np
    if deleted_on_a_branch(base):          # cheap git check first: landable() reads the registry
        done = landable(base)
        if done:
            return "DONE ratchet: a branch deleted it; %d DONE task(s) will land it (e.g. %s)" % (len(done), done[0])
    if base in st.get("pending", {}):
        return "held: due a reclass to %s (queued only after the doc moves)" % st["pending"][base]
    stop = stop_reason(doc)
    if stop:
        return "STOP line in the doc: %s" % stop
    split = split_reason(doc)
    if split:
        if split_all_landed(doc):
            return "SPLIT: every part has landed (%s); the parent needs a final verify and delete, not a replan" % split
        return "SPLIT: decomposed into parts that carry the work (%s)" % split
    if not any(C.accepts(sl, cls) and C.slot_free(sl, busy) for sl in pool["slots"]):
        return "no free %s slot (%s)" % (cls, ", ".join(
            "%s count %d busy %d%s" % (sl["name"], sl["count"], busy.get(sl["name"], 0),
                                       ", banned" if sl["model"] in C.dead_models() else "")
            for sl in pool["slots"] if C.accepts(sl, cls)) or "no slot takes class " + cls)
    return None


def _doc_rel(doc):
    """A bugs/ path, or a path relative to bugs/, with or without .md, as the bare doc name the feed uses."""
    if doc.startswith("bugs/"):
        doc = doc[5:]
    return doc[:-3] if doc.endswith(".md") else doc


def why(doc):
    """Why DOC is not being fed right now, with the detail the feed does not compute per pass (which task holds it, and
    the in-flight state). Answers 'this bug is wedged and nothing says why' without waiting for a pass."""
    pool = C.load_pool()
    st = load_state()
    doc = _doc_rel(doc)
    base = os.path.basename(doc)
    reason = block_reason(doc, st, pool, C.running_by_slot(), held_claims())
    if reason and reason.startswith("held:"):
        reason = "held: %s" % (claim_held(base) or "a live task or an external claim holds it")
    if reason:
        return reason
    name = task_name(doc)
    if name in C.load():
        return "in flight: task %s is %s" % (name, C.state_of(C.load()[name]))
    return "would be fed on the next pass"


def feed_view():
    """Every doc the feed considers, with the reason it waits or 'eligible', grouped by reason. Computed now, from the
    same block_reason the feed uses; nothing is logged for it. The same master intersection as the feed (feed_docs):
    a worktree-only file is not a doc the feed would queue, so it is not in the view either."""
    pool = C.load_pool()
    st, busy, held = load_state(), C.running_by_slot(), held_claims()
    groups = {}
    for p in feed_docs(pool):
        doc = _doc_rel(os.path.relpath(p, os.path.join(C.MAIN, "bugs")))
        reason = block_reason(doc, st, pool, busy, held) or "eligible"
        groups.setdefault(reason.split(" (")[0].split(":")[0], []).append(doc)
    for key in sorted(groups, key=lambda k: (k == "eligible", -len(groups[k]))):
        print("%5d  %s" % (len(groups[key]), key))
        if key == "eligible" or "-v" in sys.argv:
            for d in groups[key][:20]:
                print("        %s" % d)
    return 0


def ctl_script(script, args, timeout=CTL_TIMEOUT_S):
    """ctl for another tools/ script (cpu_cap.py), under the ctl bound below."""
    try:
        return run_captured([sys.executable, os.path.join(HERE, script)] + list(args),
                            cwd=C.MAIN, cpu_s=timeout, wall_s=timeout, subject=script)
    except BudgetExceeded as e:
        log("%s %s: timed out after %d s (%s bound); the pass goes on without it"
            % (script, " ".join(args), timeout, e.kind))
        return subprocess.CompletedProcess(args, 1, "", "")


def ctl(args, timeout=CTL_TIMEOUT_S):
    """Run one control.py subcommand under a bound. A pass runs these in sequence, and an untimed child that wedges
    holds the whole pass: no feed, no refill, every slot idle (2026-11-20: cleanup ran 6+ minutes a pass and the feed
    never came). A breach is logged, and the pass goes on without that step.

    The bound is exec_budget.run_captured's CPU+wall pair, both at `timeout`: the WALL bound is the wedge detector it
    has been since 2026-11-20 -- a step blocked on I/O never burns CPU, so a CPU bound alone would never trip -- and
    the CPU bound is sized to the same value so that no legitimate step is cut earlier than the wall bound that
    governed it (the formal/lean.py `--version` probe's shape). What run_captured adds over subprocess.run(timeout=)
    is the tree kill: a breach stops the child's whole process group, where TimeoutExpired stopped only the child
    control.py itself spawned. Its stdin is /dev/null, where subprocess.run inherited ours."""
    try:
        return run_captured([sys.executable, os.path.join(HERE, "control.py")] + list(args),
                            cwd=C.MAIN, cpu_s=timeout, wall_s=timeout, subject="control.py")
    except BudgetExceeded as e:
        log("control %s: timed out after %d s (%s bound); the pass goes on without it"
            % (" ".join(args), timeout, e.kind))
        return subprocess.CompletedProcess(args, 1, "", "")


def probe_free():
    """Ask every banned daily free tier one word (control.py probe-free), so its ban ends when it answers."""
    r = ctl(["probe-free"])
    for l in r.stdout.splitlines():
        if l.strip():
            log(l)


def refill(target):
    """Run one refill and log every line it prints: each refused start carries its reason (a held claim, a banned slot,
    a breaker), so a stuck bug is visible in the log rather than silent."""
    r = subprocess.run([sys.executable, os.path.join(HERE, "control.py"), "refill", "--target", str(target),
                        "--prefix", ",".join(PREFIXES)], capture_output=True, text=True, cwd=C.MAIN)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    for l in lines[:-1]:
        log(l if l.startswith("refill:") else "refill: " + l)   # control.py labels its own lines
    return lines[-1] if lines else ""


SPLIT = marker("SPLIT")   # a doc decomposed into parts by a replan


def part_stem(part):
    """A `SPLIT:` entry (a bare name, `bugs/mid/<name>.md` or `<name>.md`) as the doc's bare name."""
    stem = part.strip()
    stem = re.sub(r"^bugs/", "", stem)
    stem = re.sub(r"^(easy|mid|hard)/", "", stem)
    return re.sub(r"\.md$", "", stem)


def split_parts(line, own=None):
    """The part names in a `SPLIT:` line's value. Workers annotate the line (`part1 landed: the where-clause text`,
    `(fixed, deleted 2026-11-12)`), and the commas inside a note were read as part names, so a good split looked like
    five missing parts and the doc was replanned again (2026-11-12, eight docs). So: parenthesised notes are dropped,
    and an entry counts only if it is shaped like a doc name (no spaces); the doc's own name, which one worker listed
    among its parts, is not a part of itself."""
    line = re.sub(r"\([^)]*\)", " ", line)
    names = []
    for tok in line.split(","):
        tok = tok.strip().strip("`*_ ").rstrip(".")
        if re.fullmatch(r"[\w./-]+", tok) and part_stem(tok) != own:
            names.append(tok)
    return names


def part_state(part):
    """`exists` (a doc on disk, in whatever class directory it was filed), `landed` (no doc, but a branch deleted it:
    a part's doc is deleted by the fix that closes it, so this is a part's NORMAL end) or `missing` (never filed)."""
    stem = part_stem(part)
    if glob.glob(os.path.join(C.MAIN, "bugs", "**", stem + ".md"), recursive=True):
        return "exists"
    return "landed" if deleted_on_a_branch(stem) else "missing"


def part_exists(part):
    return part_state(part) == "exists"


def split_reason(doc):
    """The parts listed in the doc's `SPLIT:` line, or None. A SPLIT doc's parts carry the work, so
    the feeder leaves the original alone (it stays at its class — the ladder is one-way).

    Only a split whose parts all exist or have LANDED counts. A part that was never filed is an orphan: the original
    would stay parked forever with nothing working it, so None lets the replan queue again (2026-11-11). A part whose
    doc is gone because its fix landed is not an orphan: treating it as one re-decomposed a parent whose parts were
    partly done, every time a part closed (2026-11-12)."""
    try:
        with open(os.path.join(C.MAIN, doc_path(doc)), encoding="utf-8") as f:
            m = SPLIT.search(f.read())
    except OSError:
        return None
    if not m:
        return None
    parts = split_parts(m.group(1), own=os.path.basename(doc))
    if not parts or any(part_state(p) == "missing" for p in parts):
        return None
    return m.group(1)


def split_all_landed(doc):
    """True when the doc is SPLIT and every part has landed: nothing is left in the parts, so the parent needs a final
    verify and a delete by a person (or a worker told to), not another replan."""
    reason = split_reason(doc)
    if not reason:
        return False
    parts = split_parts(reason, own=os.path.basename(doc))
    return bool(parts) and not any(part_state(p) == "exists" for p in parts)


def unserved_classes(pool=None, *, warn_only=False):
    """Classes the pool documents but cannot serve: no slot of that class has any count.

    A doc at such a class can never be worked, and the escalation ladder has no way out of it —
    2026-11-10: `hard` is documented as "bugs/hard/*.md (Opus 5.5)" while opus has count 0 and has
    never run a task, so 25 hard docs sat there with no path forward.

    warn_only: when True, omit classes whose lack of a slot is an accepted policy recorded in
    pool.json's classes.unserved_policy — the configured handling (e.g. replan) applies, so the
    swarm must not warn on every pass."""
    pool = pool or C.load_pool()
    accepted = (pool.get("classes") or {}).get("unserved_policy") or {}
    out = {}
    for cls in C.CLASSES:
        slots = [sl for sl in pool["slots"] if C.accepts(sl, cls)]
        if not any(sl.get("count", 0) > 0 for sl in slots):
            if warn_only and cls in accepted:
                continue
            out[cls] = [sl["name"] for sl in slots]
    return out


REPLAN_TASK = """You REPLAN a bug doc. You do NOT fix the bug.

Read %(doc)s. It sits at a class the pool cannot serve (%(cls)s has no slot: %(slots)s), so it can
never be worked as written. Decompose it instead:

1. Decide the parts. Each part is a self-contained piece of work, small enough for the EASY class
   (bugs/), which the pool serves. Never file a part at %(cls)s.
2. File each part as a new doc named "<base>-part1", "<base>-part2", ... under bugs/ (easy).
   A hard doc's replan produces easy work by policy: do not file parts under bugs/mid/ or bugs/hard/.
   Each part doc must have:
   - a title and a Goal;
   - a "## Acceptance" section with the observable result;
   - a "## Done when" section naming ONE quick test (a file path and the command that runs it,
     cheap enough to run in the gate's fast tier) that proves the part is fixed. A part with no
     runnable test is not a part: write a test or make the part smaller.
   Commit each new doc.
3. Check your work before the SPLIT line: every part you named must exist on disk under bugs/ and
   open with its title. Then add one line at the top of the ORIGINAL doc, in exactly this form:
   SPLIT: <base>-part1, <base>-part2, ...
   Write it as a plain line of text: no leading `#`, `>`, `-` or bold (a heading is tolerated, but plain is the form).
   Commit it. The original stays at its class; its parts carry the work. A SPLIT line naming a part
   that is not on disk is ignored, and the doc is replanned again.
4. Finish with the REPORT block and CONTROL-STATUS: DONE.

Do not try to fix the bug yourself. Do not delete the original doc."""


def replan_unserved():
    """Queue a replan for every doc at a class the pool cannot serve. Returns how many.

    This is the only way such a doc can move without breaking the ladder: an easy worker decomposes
    it into parts filed at EASY (bugs/), and the original is marked SPLIT. A hard-doc replan's parts
    are easy work by policy (2026-11-13): filing them at mid put the backlog on the one iceman slot
    and left qwen idle, and the parts had never been easy, so there was no ladder step to preserve."""
    pool = C.load_pool()
    unserved = unserved_classes(pool)
    if not unserved:
        return 0
    servable = [c for c in C.CLASSES if c not in unserved]
    drop_queued_unserved(unserved)
    # The glob below reads MAIN's working tree, but a replan worker starts from master: a doc that is
    # only staged or untracked there is invisible to it (master_docs — the phantom-LAND-doc bug).
    on_master = master_docs()
    made = 0
    for cls, slots in sorted(unserved.items()):
        for path in sorted(glob.glob(os.path.join(C.MAIN, "bugs", cls, "*.md"))):
            if os.path.relpath(path, C.MAIN) not in on_master:
                continue                  # not on master: no worker can see it, so there is nothing to replan
            base = os.path.basename(path)[:-3]
            if skip_hits(base, pool.get("skip", [])):
                continue                  # an index or README is not a bug doc: nothing to split (2026-11-10: a
                                          # replan of bugs/hard/README.md was queued and ran on qwen)
            name = "fix-replan-" + re.sub(r"[^a-z0-9]+", "-", base.lower())[:40].rstrip("-")
            qpath = os.path.join(C.qdir(), name + ".json")
            if os.path.exists(qpath):
                # self-heal: sync used to rewrite a queued task's class from its doc, which parked
                # every replan at the unserved class it was meant to escape
                it = json.load(open(qpath))
                if it.get("cls") != "easy":
                    old = it.get("cls")
                    it["cls"] = "easy"
                    with open(qpath, "w") as f:
                        json.dump(it, f, indent=1)
                    log("replan %s: corrected its queued class %s -> easy" % (name, old))
                continue
            _prev = C.load().get(name)
            # A live entry, or one with unlanded commits, is work in flight or work to land: leave it.
            # A TERMINAL entry with no commits is a dead attempt (the replan died before filing anything);
            # treating any entry as "already queued" parked the doc forever (2026-11-13).
            if _prev is not None and (C.state_of(_prev) not in C.TERMINAL or C.ahead(_prev) > 0):
                continue
            if split_reason("%s/%s" % (cls, base)) or claim_held(base):
                continue
            text = REPLAN_TASK % {"doc": "bugs/%s/%s.md" % (cls, base), "cls": cls,
                                  "slots": ", ".join(slots), "servable": ", ".join(servable)}
            subprocess.run([sys.executable, os.path.join(HERE, "control.py"), "enqueue", name,
                            *sum((["--claim", c] for c in C.doc_claims(base)), []), "--task", text, "--cls", "easy"],
                           capture_output=True, text=True, cwd=C.MAIN)
            log("replan bugs/%s/%s.md: class %s has no slot (%s); queued %s to split it into parts at easy"
                % (cls, base, cls, ", ".join(slots), name))
            made += 1
    return made


def reclass_on_failure(st, base, doc):
    """Count a no-commit attempt at the doc's class; after ESCALATE_AFTER of them the doc is due one class up. The move
    itself is apply_moves': the doc's file goes to the new class's directory once nothing unlanded touches it. The top
    class keeps its docs (they wait for a hard slot)."""
    fails = st.setdefault("fails", {})
    fails[base] = fails.get(base, 0) + 1
    cur = doc_class(doc, st, base)
    nxt = escalate(cur)
    if nxt and fails[base] >= ESCALATE_AFTER:
        st.setdefault("pending", {})[base] = nxt
        fails[base] = 0
        log("reclass %s: %s -> %s after %d no-commit attempts (moves when nothing unlanded touches it)"
            % (doc, cur, nxt, ESCALATE_AFTER))


def _busy_bases(tasks):
    """Bug bases a live or unlanded task holds: a running worker, or a live task with commits not on master. Its branch
    carries the doc at its old path, so moving the doc under it would conflict."""
    busy = set()
    for t in tasks.values():
        if C.state_of(t) in C.TERMINAL:
            continue
        if C.state_of(t) == "running" or C.ahead(t) > 0:
            busy |= {c[4:] for c in t.get("claims", []) if c.startswith("bug:")}
    return busy


def _move_citations(old, new):
    """Rewrite the tracked files that cite the doc's old path to its new one, so no citation dangles after the move."""
    r = subprocess.run(["git", "grep", "-l", "-F", old], capture_output=True, text=True, cwd=C.MAIN)
    return [f for f in r.stdout.split() if f]


_GIT_LAST_ERR = ""


def _git(*a):
    """(returncode, stdout) for a git command in the main checkout. Never exits: a pass must survive a failed move.

    This is the ONE git entry point of a pass (tests replace it, so `make check` never runs git and needs no git binary).
    git's stderr is left in `_GIT_LAST_ERR` for a caller that must quote the reason, so no caller ever needs a second,
    uninterceptable `subprocess.run(["git", ...])`."""
    global _GIT_LAST_ERR
    r = subprocess.run(["git", *a], cwd=C.MAIN, capture_output=True, text=True)
    _GIT_LAST_ERR = r.stderr
    return r.returncode, r.stdout


def move_busy_bases():
    """Docs a live opencode session is working on: a move would leave that session on a path that no longer exists."""
    return {c[4:] for c in BUSY["claims"] if c.startswith("bug:")}


HARD_INDEX = "bugs/hard/README.md"   # the hand-maintained index `test_dangling_doc_refs.HardIndexIsTrue` checks


def _sync_hard_index(body, moves):
    """`body` (bugs/hard/README.md) updated for `moves` [(base, old, new)]: a doc moving INTO bugs/hard/ gains its
    index row, a doc moving OUT loses it. This is the one keeper of the invariant the move itself breaks: a reclass
    commits only the doc's move (and its path citations), so a doc landing in bugs/hard/ arrived unindexed and
    `doc-refs-stale-verdicts` went red on master (f26e815e52 moved a LAND doc into
    bugs/hard/ with no row; the same class of breakage, hand-fixed four times before). Rows are the table's own
    first-cell spelling, `| `<base>.md` | see doc | workers |`, appended at the end as the hand fixes did."""
    lines = body.splitlines()

    def row_for(base):
        return "| `%s.md` | see doc | workers |" % base

    def has_row(base):
        return any(l.lstrip().startswith("|") and ("`%s.md`" % base) in l for l in lines)

    for base, old, new in moves:
        was_hard = old.startswith("bugs/hard/")
        is_hard = new.startswith("bugs/hard/")
        if is_hard and not was_hard and not has_row(base):
            lines.append(row_for(base))
        elif was_hard and not is_hard:
            lines = [l for l in lines
                     if not (l.lstrip().startswith("|") and ("`%s.md`" % base) in l)]
    return "\n".join(lines) + "\n"


def apply_moves(st):
    """Move each doc due a class into its class's directory (git mv), rewrite the path citations to it, keep
    bugs/hard/README.md's index in step for docs crossing into or out of bugs/hard/ (_sync_hard_index), and commit the
    move to master as one docs-only commit. A doc waits (and is retried next pass) while a worker holds it, while a branch
    with unlanded commits touches it, while the integrator runs, or while anything it would commit is dirty in the main
    checkout. The commit names only the paths it moves, so the user's uncommitted edits are never swept in."""
    for base, c in st.pop("cls", {}).items():        # migration: escalations used to be a second record of the class
        st.setdefault("pending", {}).setdefault(base, c)
    if not st.get("pending"):
        return
    pend = st["pending"]
    try:
        with open(os.path.join(C.ctl_dir(), "integrator.lock"), "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                log("reclass waits: the integrator is running (it holds the lock)")
                return
            if _git("diff", "--cached", "--name-only")[1].split():
                log("reclass waits: the main checkout has staged changes")
                return
            busy_bases = {c[4:] for t in C.load().values() if C.state_of(t) == "running"
                          for c in t.get("claims", []) if c.startswith("bug:")}
            busy = busy_bases | move_busy_bases()
            plan = []     # (base, old_rel, new_rel, cited_files)
            for base, to in sorted(pend.items()):
                if base in busy:
                    continue
                cands = [d for d in bug_docs(base) if "/" not in d or d.split("/", 1)[0] in ("mid", "hard")]
                if not cands:
                    del pend[base]               # the doc is gone or fixed: nothing to move
                    continue
                cur = cands[0]
                if dir_class(cur) == to:
                    del pend[base]
                    continue
                old, new = "bugs/%s.md" % cur, "bugs/%s%s.md" % (CLASS_DIR[to], base)
                plan.append((base, old, new, _move_citations(old, new)))
            if not plan:
                return
            # The hard index is part of the move when a doc crosses into or out of bugs/hard/ (see
            # _sync_hard_index): previewed here so a dirty index waits like any other touched file instead of
            # being swept into the reclass commit, and skipped where the tree keeps no index to sync.
            index_path = os.path.join(C.MAIN, HARD_INDEX)
            index_body = open(index_path, encoding="utf-8").read() if os.path.exists(index_path) else None
            index_moves = [(b, o, n) for b, o, n, _cited in plan]
            index_preview = _sync_hard_index(index_body, index_moves) if index_body is not None else None
            dirty = {l[3:] for l in _git("status", "--porcelain", "--untracked-files=no")[1].splitlines()}
            touched = {p for _, o, n, cited in plan for p in [o, n] + cited}
            if index_preview is not None and index_preview != index_body:
                touched.add(HARD_INDEX)
            hit = sorted(touched & dirty)
            if hit:
                log("reclass waits: uncommitted edits to %s" % ", ".join(hit[:3]))
                return
            paths = sorted(touched)
            # Every citation is rewritten in memory first, across all the moves at once: a doc may cite another doc that
            # moves in the same pass, so a file can be both a citer and a moved doc. Then the writes, then the moves.
            text = {}
            for base, old, new, cited in plan:
                for f in cited:
                    text.setdefault(f, open(os.path.join(C.MAIN, f), encoding="utf-8").read())
                    text[f] = text[f].replace(old, new)
            if index_body is not None:   # sync against the citation-rewritten body when the index cites a moved doc
                current = text.get(HARD_INDEX, index_body)
                synced = _sync_hard_index(current, index_moves)
                if synced != current:
                    text[HARD_INDEX] = synced
            originals = {f: open(os.path.join(C.MAIN, f), encoding="utf-8").read() for f in text}
            done = []
            try:
                for f, body in text.items():
                    open(os.path.join(C.MAIN, f), "w", encoding="utf-8").write(body)
                for base, old, new, cited in plan:
                    os.makedirs(os.path.dirname(os.path.join(C.MAIN, new)), exist_ok=True)
                    rc, _ = _git("mv", old, new)     # through the seam: `make check` must never run git
                    if rc:
                        raise RuntimeError("git mv %s %s failed: %s"
                                           % (old, new, (_GIT_LAST_ERR or "").strip()))
                    done.append((old, new))
            except Exception:                    # put back what this pass changed, then report it
                for old, new in reversed(done):
                    _git("mv", new, old)
                for f, body in originals.items():
                    open(os.path.join(C.MAIN, f), "w", encoding="utf-8").write(body)
                raise
            _git("add", "--", *sorted(text))
            msg = ("bugs: %s\n\nThe swarm moved %d doc(s) to the directory of their class (the class is the location).\n\n"
                   "Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>\n") % (
                ", ".join(sorted(b for b, *_ in plan)), len(plan))
            mpath = os.path.join(C.ctl_dir(), "reclass-msg.txt")
            open(mpath, "w").write(msg)
            rc, _ = _git("commit", "-q", "-F", mpath, "--", *paths)
            if rc:
                raise RuntimeError("commit of the reclass failed; the moves are staged in the main checkout")
            for base, *_ in plan:
                del pend[base]
            log("reclass: moved %s" % ", ".join("%s -> %s" % (o, n) for _, o, n, _ in plan))
    except Exception as e:
        log("reclass failed: %r\n%s" % (e, traceback.format_exc()))
    finally:
        json.dump(st, open(state_path(), "w"), indent=1)


def _unpark_stem(spec):
    """The parked doc's path under bugs/xhard/ (no `.md`), from a stem, a
    `<stem>.md`, or a `bugs/xhard/<stem>.md` path. Anything that is not a plain
    relative doc path is refused rather than guessed at."""
    s = (spec or "").strip()
    for pfx in ("bugs/xhard/", "xhard/", "bugs/"):
        if s.startswith(pfx):
            s = s[len(pfx):]
            break
    if s.endswith(".md"):
        s = s[:-3]
    if (not s or s.startswith("/") or "\\" in s or ".." in s.split("/")
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./+:-]*", s)):
        raise ValueError("not a parked bug doc name: %r" % spec)
    return s


def unpark_doc(spec, to):
    """Resume a parked doc: move it out of `bugs/xhard/` into its class
    directory, rewrite every LIVE citer of its parked path to the new path,
    keep `bugs/hard/README.md` in step, and commit all of it as one
    docs-only commit naming only the touched paths. Returns
    `(old, new, rewritten)` with `rewritten` the sorted citer/index paths.

    This is the sanctioned resume `apply_moves` cannot do: that pass rewrites
    citers and syncs the index for ITS moves, but excludes parked docs from
    its candidates (the `("mid", "hard")` filter), so a hand `git mv` out of
    the parked directory rewrote neither and left every parked-path citation
    dangling (the xhard-unpark filing, steps 1-3; the guard half of step 3
    is `dangling_doc_refs.stale_parked_citations`).

    Citers are classified by that guard rather than by a fresh spelling of
    its rule: the post-move tree is simulated (`have` with the old path
    removed and the new one added), so a citation of this doc at its parked
    path is exactly a stale row, a still-parked doc's citation resolves,
    a gone doc's is the ratchet's case, and a frozen parked record is pruned
    by the guard's own prefix rule. The one citer the simulation cannot see
    is the moved doc citing itself (it is parked, hence pruned, at scan
    time), so it is added explicitly when its own text carries the old path.

    Refused (ValueError/RuntimeError, nothing moved): no parked doc at the
    path, a doc already at the destination, an unknown class, a live or
    unlanded task holding the doc, the integrator running, staged changes,
    or uncommitted edits to any path this would touch. `tools/control.py
    unpark` is the CLI front door (it delegates here, swarm owning moves);
    a hand `git mv` remains possible and the stale-parked guard is what
    names its citers afterwards."""
    if to not in CLASS_DIR:
        raise ValueError("unknown class %r (want one of %s)"
                         % (to, ", ".join(CLASS_DIR)))
    stem = _unpark_stem(spec)
    base = stem.rsplit("/", 1)[-1]
    old, new = "bugs/xhard/%s.md" % stem, "bugs/%s%s.md" % (CLASS_DIR[to], stem)
    if not os.path.isfile(os.path.join(C.MAIN, old)):
        raise ValueError("no parked doc at %s" % old)
    if os.path.exists(os.path.join(C.MAIN, new)):
        raise ValueError("%s already exists; refusing to move over it" % new)
    busy = _busy_bases(C.load()) | move_busy_bases()
    if base in busy:
        raise ValueError("a live or unlanded task still holds bug:%s; "
                         "unpark it once nothing holds it" % base)
    # Lazy: dangling_doc_refs needs the repo root on sys.path (inserted above
    # at import), and its only business here is the classification below.
    import dangling_doc_refs as D
    with open(os.path.join(C.ctl_dir(), "integrator.lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("the integrator is running (it holds the lock); "
                               "unpark when it is not")
        if _git("diff", "--cached", "--name-only")[1].split():
            raise RuntimeError("the checkout has staged changes; commit or "
                               "unstage them before an unpark")
        cited = _move_citations(old, new)
        have_after = (D.existing_docs(C.MAIN) - {old}) | {new}
        rows = D.stale_parked_citations(root=C.MAIN, citers=cited,
                                         have=have_after)
        rewrite = sorted({r[0] for r in rows if r[2] == stem + ".md"})
        moved_body = open(os.path.join(C.MAIN, old), encoding="utf-8").read()
        if old in moved_body and old not in rewrite:
            rewrite.append(old)
        # Every citation is rewritten in memory first (a citer may be the
        # hard index, which the sync then adjusts), then the writes, then
        # the move — the apply_moves order, so a failed move restores both.
        index_path = os.path.join(C.MAIN, HARD_INDEX)
        index_body = open(index_path, encoding="utf-8").read() \
            if os.path.exists(index_path) else None
        text = {}
        for f in rewrite:
            text[f] = open(os.path.join(C.MAIN, f),
                           encoding="utf-8").read().replace(old, new)
        if index_body is not None:
            current = text.get(HARD_INDEX, index_body)
            synced = _sync_hard_index(current, [(base, old, new)])
            if synced != current:
                text[HARD_INDEX] = synced
        touched = {old, new} | set(text)
        dirty = {l[3:] for l in _git("status", "--porcelain",
                                     "--untracked-files=no")[1].splitlines()}
        hit = sorted(touched & dirty)
        if hit:
            raise RuntimeError("uncommitted edits to %s; commit or stash "
                               "them elsewhere first" % ", ".join(hit[:3]))
        originals = {f: open(os.path.join(C.MAIN, f),
                             encoding="utf-8").read() for f in text}
        done = False
        try:
            for f, body in text.items():
                open(os.path.join(C.MAIN, f), "w", encoding="utf-8").write(body)
            os.makedirs(os.path.dirname(os.path.join(C.MAIN, new)),
                        exist_ok=True)
            rc, _ = _git("mv", old, new)
            if rc:
                raise RuntimeError("git mv %s %s failed: %s"
                                   % (old, new, (_GIT_LAST_ERR or "").strip()))
            done = True
        except Exception:                    # put back what this changed
            if done:
                _git("mv", new, old)
            for f, body in originals.items():
                open(os.path.join(C.MAIN, f), "w", encoding="utf-8").write(body)
            raise
        if text:
            _git("add", "--", *sorted(text))
        msg = ("bugs: unpark %s to %s\n\n%s moved out of bugs/xhard/ by the "
               "sanctioned unpark: every live citation of its parked path "
               "was rewritten to the new path and bugs/hard/README.md kept "
               "in step, in this one commit.\n" % (base, new, old))
        mpath = os.path.join(C.ctl_dir(), "unpark-msg.txt")
        open(mpath, "w").write(msg)
        rc, _ = _git("commit", "-q", "-F", mpath, "--", *sorted(touched))
        if rc:
            raise RuntimeError("commit of the unpark failed; the moves are "
                               "staged in the checkout")
        return old, new, sorted(text)


def branch_head(branch):
    """The commit a worker's branch points at, or '' when the branch is gone."""
    r = subprocess.run(["git", "rev-parse", "--verify", "-q", branch], capture_output=True, text=True, cwd=C.MAIN)
    return r.stdout.strip() if r.returncode == 0 else ""


def continue_partial(st):
    """A worker that exited without DONE has not finished the bug. Its branch is continued by a new worker, on the same
    doc, from the branch's tip: a round that moved the branch is progress and keeps the doc's class; a round that did
    not move it is no progress, so the doc moves up a class (reclass_on_failure) and the next worker starts there.
    The integrator lands only DONE work. Returns how many workers were queued."""
    track = st.setdefault("track", {})    # doc -> the branch tip its open round started from
    n = 0
    for name, t in C.load().items():
        if not name.startswith(PREFIXES) or t.get("state") in C.TERMINAL or name in BUSY["names"]:
            continue
        if C.state_of(t) not in ("exited-ok", "exited-err") or C.verdict(t) == "DONE" or not C.ahead(t):
            continue                       # still running, DONE (the integrator takes it), or no commits (retire_dead)
        base = next((c[4:] for c in t.get("claims", []) if c.startswith("bug:")), None)
        docs = bug_docs(base) if base else []
        if not docs:
            continue                       # no bug doc left: it is fixed (or not ours), nothing to continue
        doc = docs[0]
        head = branch_head(t["branch"])
        if not head:
            continue
        start = track.get(doc, {}).get("head")
        moved = (head != start) if start is not None else C.ahead(t) > 0
        if not moved:
            reclass_on_failure(st, base, doc)
            log("no progress on %s: its round made no commits; the doc moves up a class" % doc)
        if base in st.get("pending", {}):
            # The doc is due a class and cannot move while a worker or an unlanded branch holds it
            # (apply_moves: _busy_bases). Queueing the next worker here, in the OLD class, is what made the
            # move impossible: the new worker held the doc again before apply_moves could run, so a doc was
            # "escalated" every 2nd attempt and never moved (34 attempts on one bug, all in its first class).
            # Release the exited task instead and queue nothing: the doc moves on the next pass, and the
            # feeder then queues it in the NEW class, resuming from the newest unlanded branch (task_text.plan).
            subprocess.run([sys.executable, os.path.join(HERE, "control.py"), "mark", name, "abandoned"],
                           capture_output=True, cwd=C.MAIN)
            log("hold %s for its reclass to %s: released %s, nothing queued in the old class"
                % (doc, st["pending"][base], name))
            continue
        cls = doc_class(doc, st, base)
        cont = task_name(doc)
        if cont in C.load() or os.path.exists(os.path.join(C.qdir(), cont + ".json")):
            cont = C.free_task_name(cont, 40 + 5)
        if enqueue_doc(doc, base, cls, cont, start=t["branch"]):
            track[doc] = {"head": head, "name": cont}
            subprocess.run([sys.executable, os.path.join(HERE, "control.py"), "mark", name, "abandoned"],
                           capture_output=True, cwd=C.MAIN)
            log("continue %s on %s as %s (class %s)" % (doc, t["branch"], cont, cls))
            n += 1
    json.dump(st, open(state_path(), "w"), indent=1)
    return n


def retire_dead():
    """Retire every worker that is finished and holds nothing: it exited (or failed integration) with NO commits, so
    there is no work to land or decide. The registry entry is abandoned here, in the same pass, so it can never block a
    retry of its bug. A limit kill bans its slot until the limit's reset (control.py); any other no-commit exit counts as
    a failed attempt at its doc's class (reclass_on_failure), and the doc is fed again at once. Nothing is held back."""
    st = load_state()
    n = 0
    # The first pass after this rule existed retires the whole backlog of old no-commit entries. Those attempts were
    # counted when they happened, so the backlog is retired WITHOUT counting them again (no mass reclass).
    backfill = not st.get("retire_backfilled")
    for name, t in C.load().items():
        if not name.startswith(PREFIXES) or C.state_of(t) == "running" or C.holds_claims(t) or name in BUSY["names"]:
            continue
        if C.state_of(t) in C.TERMINAL:
            continue
        subprocess.run([sys.executable, os.path.join(HERE, "control.py"), "mark", name, "abandoned"], capture_output=True)
        n += 1
        if not backfill and C.limit_hit(t) and t.get("pool"):   # an old log's limit line is history, not a live ban
            _sl = C.find_slot(t["pool"])
            if _sl is not None:
                C.mark_dead(t["model"], _sl, C.limit_reset(t))
                log("retired %s: a limit kill, slot %s banned until its reset" % (name, t["pool"]))
            else:
                log("retired %s: a limit kill, but slot %s is no longer in pool.json" % (name, t["pool"]))
            continue
        if not backfill:
            for c in t.get("claims", []):
                if c.startswith("bug:") and bug_docs(c[4:]):
                    reclass_on_failure(st, c[4:], bug_docs(c[4:])[0])
        log("retired %s: %s with no commits%s" % (name, C.state_of(t), " (backlog, not counted)" if backfill else ""))
    st["retire_backfilled"] = True
    json.dump(st, open(state_path(), "w"), indent=1)
    return n


def fresh_first(names, tasks):
    """Branches that have never been tried to land go before any that already failed integration. A failed branch
    must not hold a fresh one back: it can conflict, or turn a batch red, and the fresh branches still land."""
    fresh = [n for n in names if C.state_of(tasks[n]) != "integration-failed"]
    return fresh if fresh else names


def probe(batch):
    """Merge and gate `batch` exactly as a landing would, changing NO state (integrate.py --probe). Returns
    (verdict, merged, failing, out): verdict GREEN/RED/EMPTY; merged is the set that was merged; failing the jobs."""
    r = subprocess.run([sys.executable, os.path.join(HERE, "integrate.py"), "--probe", "--only"] + batch,
                       capture_output=True, text=True, cwd=C.MAIN)
    verdict, merged, failing = classify_probe(r.stdout + r.stderr)
    return verdict, merged, failing, r.stdout + r.stderr


def classify_probe(out):
    """(verdict, merged, failing) for one probe's output. GREEN/RED: the gate ran. BUSY: another integrator holds the
    lock. ERROR: the probe itself died with an exception (integrate.py prints PROBE ERROR). EMPTY: no verdict at all
    (a refusal, or a process that ended without reporting). Only GREEN and RED say anything about the batch."""
    if "another integrator" in out:                  # the lock is held (the post-landing verifier runs under it)
        return "BUSY", [], []
    pm = re.search(r"^PROBE (GREEN|RED): ?(.*)$", out, re.M)
    if not pm:
        return ("ERROR" if re.search(r"^PROBE ERROR", out, re.M) else "EMPTY"), [], []
    fm = re.search(r"^FAILED_JOBS: ?(.*)$", out, re.M)
    failing = fm.group(1).split() if fm else []      # JOBS only: a failing file is not a job (see failed_files)
    return pm.group(1), pm.group(2).split(), failing


def failed_files(out):
    """The failing stdlib files a probe printed (FAILED_FILES): for the gate doc's body, never its name."""
    ff = re.search(r"^FAILED_FILES: ?(.*)$", out, re.M)
    return ff.group(1).split() if ff else []


def find_culprit(seq, failing):
    """The branch that turns the gate red when added to the ones before it: binary search for the smallest red prefix
    of `seq` (the whole of `seq` is red, with the jobs `failing`; prefixes before the culprit are green). A sub-probe
    that is neither GREEN nor RED (the lock was busy, nothing to merge) proves nothing, so the search stops and names no
    culprit: (None, [])."""
    lo, hi = 0, len(seq)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        v2, _, f2, _ = probe(seq[:mid])
        if v2 == "RED":
            hi, failing = mid, f2
        elif v2 == "GREEN":
            lo = mid
        else:
            return None, []
    return seq[hi - 1], failing or []


# A batch whose probe gave no verdict twice in a row is not probed a third time: a model reads the evidence and decides
# (probe_triage.py). Two is the bound on blind retries; it is the reason this loop cannot run all night.
PROBE_STRIKE_LIMIT = 2


def save_state(st):
    with open(state_path(), "w") as f:
        json.dump(st, f, indent=1)


def batch_key(batch, tasks):
    """The identity of a probe attempt: the sorted names AND each branch's tip. A strike against this key means 'this
    exact batch failed to produce a verdict'; a new commit on any branch is a new key, so real progress is never blocked."""
    parts = []
    for n in sorted(batch):
        sha = C.git("rev-parse", "--verify", "-q", tasks[n]["branch"], cwd=C.MAIN, check=False)
        parts.append("%s@%s" % (n, sha or "?"))
    return " ".join(parts)


def strike_probe(st, key):
    """Count one probe of KEY that gave no verdict. Returns the strikes so far, and saves the ledger."""
    ledger = st.setdefault("probe_strikes", {})
    rec = ledger.setdefault(key, {"n": 0, "parked": False, "retried": False})
    rec["n"] += 1
    while len(ledger) > 200:                # keep the ledger small: drop the oldest keys (dicts keep insertion order)
        ledger.pop(next(iter(ledger)))
    save_state(st)
    return rec["n"]


def clear_probe_strikes(st, key):
    if st.get("probe_strikes", {}).pop(key, None) is not None:
        save_state(st)


def probe_parked(st, key):
    return bool(st.get("probe_strikes", {}).get(key, {}).get("parked"))


def resolve_stuck_batch(st, key, batch, tasks, out, verdict):
    """Two probes of KEY gave no verdict. A Sonnet triager reads the evidence and returns ONE decision; the swarm
    applies it. The triager can file a branch's LAND doc (which caps it), allow one retry, or park the batch. It
    cannot land anything, edit gates.json, or mark a test expected-fail: the decision set is closed in probe_triage."""
    import probe_triage as PT
    rec = st["probe_strikes"][key]
    log("triage: %s gave no verdict %d times in a row; asking the reviewer (%s)" % (verdict, rec["n"], PT.MODEL))
    try:
        decision = PT.ask(batch, out, verdict)
    except Exception as e:                  # no usable decision: park, which is the safe default (no re-probe, no landing)
        log("triage: no usable decision (%r); parking the batch" % (e,))
        decision = {"action": "park", "branch": None, "reason": "triage failed: %s" % e}
    log("triage: %s %s: %s" % (decision["action"], decision.get("branch") or "", decision.get("reason", "")[:300]))
    if decision["action"] == "land_doc":
        name = decision["branch"]
        I._cap_merge_fix(name, "land doc: %s: probe triage: %s" % (name, decision.get("reason", "")[:200]))
        I.land_doc(name, tasks[name], "probe keeps giving no verdict: %s" % decision.get("reason", "")[:200],
                   "Branch: %s\nTriage: %s" % (tasks[name]["branch"], decision.get("reason", "")))
        batch.remove(name)
    elif decision["action"] == "retry" and not rec["retried"]:
        rec["retried"] = True               # one retry per key, then it parks
        rec["n"] = 0
    else:
        rec["parked"] = True
    save_state(st)


def land():
    # build mode (tools/pool.json `mode`): high volume, no batch cap. The cap (8) existed because a batch meant one
    # HEAVY gate run and one conflict storm; the landing gate is cheap now (tools/gates.json `landing`), a conflicting
    # branch is peeled off to a merge fixer inside the loop below, and a red is bisected to its culprit by
    # find_culprit, so everything finished lands in ONE pass instead of queueing 8 at a time behind it.
    # drain mode: work the master patch down - batches of 8 (a red gate poisons few; the rest land next pass), and
    # finishing work lands before fresh docs. Both modes gate with the same cheap landing gate.
    build = C.mode() == "build"
    LAND_BATCH = 0 if build else 8
    proofs = []
    stuck = []
    names = [n for n in I.pick_candidates(quiet=True, proof_out=proofs, stuck_out=stuck) if n.startswith(PREFIXES) and n not in BUSY["names"]]
    for n, deleted in proofs:               # a DONE branch that deletes a doc without a test: a reviewer decides, not a person
        if n.startswith(PREFIXES) and n not in BUSY["names"]:
            tn = C.load()[n]
            log("proof review: %s deletes %s with no test changed; handing it to a reviewer (TEST or NOTESTCASE)"
                % (n, " ".join(deleted)))
            I.enqueue_proof_review(n, tn, deleted)
    for n, why, detail in stuck:            # a finished branch nothing will land or continue: its LAND doc carries it
        if n.startswith(PREFIXES) and n not in BUSY["names"]:
            tn = C.load()[n]
            log("stuck: %s (%s); filing its LAND doc" % (n, why))
            I._cap_merge_fix(n, "land doc: %s: %s" % (n, why))     # capped: no longer a candidate, never filed twice
            I.land_doc(n, tn, why, "Branch: %s\n%s" % (tn["branch"], detail))
    names = fresh_first(names, C.load())
    if not build:
        # drain: the work that carries finished patches to master goes first, in priority.json order, then the rest.
        names = sorted(names, key=lambda n: (0 if n.startswith(C.FINISHING_PREFIXES) else 1, C.priority_key(n)))
    else:
        names = sorted(names, key=C.priority_key)
    if not names:
        return None
    tasks = C.load()
    batch, landed = list(names), False
    if LAND_BATCH:
        batch = batch[:LAND_BATCH]                     # drain: a red full gate poisons few; the rest land next pass
    st = load_state()
    while batch:
        key = batch_key(batch, tasks)
        if probe_parked(st, key):
            # Escalated and parked: this exact batch (names AND branch tips) is not probed again until a tip moves or
            # the triage decision changes the candidate set. This is the bound that stops the loop.
            log("landing: parked, not re-probed (%s); it waits for a branch to change" % " ".join(batch)[:200])
            break
        log("landing: probing %d branch(es) behind the landing gate: %s" % (len(batch), " ".join(batch)[:300]))
        _t0 = time.time()
        verdict, merged, failing, out = probe(batch)
        log("landing: probe %s in %.0f s (merged %d of %d)" % (verdict, time.time() - _t0, len(merged), len(batch)))
        if verdict in ("EMPTY", "ERROR"):   # no verdict: say what it printed, and count it against this batch
            log("landing: probe gave no verdict (%s); its last lines: %s" % (
                verdict, " | ".join(out.strip().splitlines()[-4:])[:400]))
        for c in re.findall(r"^CONFLICT (\S+):", out, re.M):           # a branch that cannot merge: its LAND doc
            if c in batch:
                log("conflict %s: filing its LAND doc" % c)
                try:
                    I.hand_to_land_doc(c, tasks[c], I.conflict_section(out, c))
                except (Exception, SystemExit) as e:
                    # One branch's doc failing must not end the pass for every other branch. The branch is capped before
                    # the doc is filed (hand_to_land_doc), so it is not a candidate on the next pass either way.
                    log("conflict %s: its LAND doc could not be filed (%r); it is left capped" % (c, e))
                batch.remove(c)
        if verdict == "BUSY":
            log("integrator busy (another integrator round holds the lock); landing waits for the next pass")
            break
        if verdict in ("EMPTY", "ERROR"):
            n = strike_probe(st, key)
            if n >= PROBE_STRIKE_LIMIT:
                resolve_stuck_batch(st, key, batch, tasks, out, verdict)
            break
        if verdict == "GREEN" or verdict == "RED":
            clear_probe_strikes(st, key)
        if not merged:
            break
        if verdict == "GREEN":
            r = subprocess.run([sys.executable, os.path.join(HERE, "integrate.py"), "--only"] + merged,
                               capture_output=True, text=True, cwd=C.MAIN)
            for line in (r.stdout + r.stderr).splitlines():
                if line.startswith(("GREEN", "RED", "CONFLICT", "another integrator", "master moved", "landing waits")):
                    log(line[:200])
            landed = "GREEN" in (r.stdout + r.stderr)
            break
        # RED: the batch as a whole fails the gate. Find the one branch that breaks it; that branch goes to a fixer
        # with its failing tests named, and the rest of the batch is probed again (and lands when it is green).
        culprit, failing = find_culprit(merged, failing)
        if culprit is None:
            log("red: the batch is red but the culprit search was inconclusive (a sub-probe gave no GREEN/RED); "
                "nothing is held and no gate doc is filed")
            n = strike_probe(st, key)
            if n >= PROBE_STRIKE_LIMIT:
                resolve_stuck_batch(st, key, batch, tasks, out, "RED-INCONCLUSIVE")
            break
        log("red: %s breaks the gate (%s); it is held and bugs/gate-<job>.md is the work, the rest of the batch continues"
            % (culprit, " ".join(failing) or "jobs unknown"))
        I.gate_doc(culprit, tasks[culprit], failing, failed_files(out))
        batch = [n for n in batch if n != culprit]
    return landed


def verify_async():
    subprocess.Popen([sys.executable, os.path.join(HERE, "verify_landed.py")], cwd=C.MAIN, start_new_session=True,
                     stdout=open(os.path.join(C.ctl_dir(), "verify.out"), "a"), stderr=subprocess.STDOUT)


def pid_path():
    return os.path.join(C.ctl_dir(), "swarm.pid")


def take_lock(path=None):
    """Become the one swarm. An exclusive flock on the pid file is the ownership proof: the kernel releases it when the
    holder dies, so the file's contents can be stale but the lock cannot. The fd stays open for the life of the process
    (subprocess closes inherited fds, so no child holds the lock). Exits if another live swarm holds it."""
    path = path or pid_path()
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = os.read(fd, 65536).decode(errors="replace").strip()
        os.close(fd)
        sys.exit("another swarm holds %s (run: python3 tools/swarm.py --who): %s" % (path, holder))
    me = {"pid": os.getpid(), "ppid": os.getppid(), "started": time.strftime("%FT%T"),
          "cwd": os.getcwd(), "argv": sys.argv}
    os.ftruncate(fd, 0)
    os.write(fd, (json.dumps(me) + "\n").encode())
    return fd


def who(path=None):
    """Print the lock holder, verified: the pid in the lock file must still be alive, and its command line must be this
    script. Stop it with `kill -TERM <pid>` only after this has printed it."""
    path = path or pid_path()
    if not os.path.exists(path):
        print("no swarm has ever taken %s" % path)
        return 0
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raw = os.read(fd, 65536).decode(errors="replace")
        os.close(fd)
        info = json.loads(raw)
        ps = subprocess.run(["ps", "-o", "pid=,ppid=,lstart=,command=", "-p", str(info["pid"])],
                            capture_output=True, text=True).stdout.strip()
        print("LOCK HELD by the swarm recorded in %s:" % path)
        print(raw.strip())
        if not ps:
            print("live process: NOT FOUND (the lock is held but the recorded pid is gone: report it)")
        else:
            print("live process: %s" % ps)
            print("command is tools/swarm.py: %s" % ("yes" if "swarm.py" in ps else "NO: do not kill it"))
        return 0
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    print("lock is free: no swarm is running (last recorded in %s)" % path)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", type=int, default=None, help="default: the pool's total slots (tools/pool.json)")
    ap.add_argument("--interval", type=int, default=120, help="seconds between passes (0: one pass)")
    ap.add_argument("--log-file", default=os.path.join(C.ctl_dir(), "swarm.out"), help="file to write pass log to (default: .git/control/swarm.out)")
    ap.add_argument("--who", action="store_true", help="print the verified lock holder and exit")
    ap.add_argument("--why", metavar="DOC", default=None,
                    help="print why a bug doc is not being fed (a bugs/ path or a base name), and exit")
    ap.add_argument("--feed", action="store_true", help="show, grouped by reason, every doc the feed considers and why it waits")
    ap.add_argument("--survey-dead", action="store_true",
                    help="run only the dead-work survey and exit: queue rescue tasks for dead attempts "
                         "whose origin doc is not on master (renamed / closed outside the swarm / never "
                         "landed), each worker's first job being the test-case verdict against current master")
    ap.add_argument("--dry-run", action="store_true",
                    help="with --survey-dead: log what would be queued, queue nothing, write no state")
    ap.add_argument("--unpark", metavar="DOC", default=None,
                    help="resume a parked doc: move it from bugs/xhard/ to its --to class "
                         "directory, rewrite live citers of its parked path, sync the hard "
                         "index, and commit it all as one commit; then exit. "
                         "(control.py unpark delegates here.)")
    ap.add_argument("--to", choices=list(CLASS_DIR), default=None,
                    help="the class an --unpark resumes the doc into (easy=bugs/, mid, hard)")
    a = ap.parse_args()
    if a.unpark:
        if not a.to:
            ap.error("--unpark requires --to <easy|mid|hard>")
        try:
            old, new, rewritten = unpark_doc(a.unpark, a.to)
        except (ValueError, RuntimeError) as e:
            sys.exit("unpark: %s" % e)
        print("unparked %s -> %s (%d file(s) rewritten: %s)"
              % (old, new, len(rewritten), ", ".join(rewritten) or "none"))
        sys.exit(0)
    if a.feed:
        sys.exit(feed_view())
    if a.who:
        sys.exit(who())
    if a.why:
        sys.exit(why(a.why))
    # Landings move master in C.MAIN (the tree this file lives in), so that tree must have master checked out.
    if C.git("branch", "--show-current", cwd=C.MAIN, check=False) != "master":
        sys.exit("%s does not have master checked out, so landings cannot move it." % C.MAIN)
    # redirect output to the log file so it is captured without a shell redirect
    if a.log_file:
        os.makedirs(os.path.dirname(os.path.abspath(a.log_file)), exist_ok=True)
        _lf = open(a.log_file, "a", buffering=1)
        sys.stdout = _lf
        sys.stderr = _lf
    global _CODE_HASH, _LOCK_FD
    _LOCK_FD = take_lock()     # held until this process exits
    # 2026-11-15: the swarm vanished mid-landing with no log line. Catchable signals now say so; a SIGKILL cannot be
    # caught, but then the log ends with no "stopped" line, which is itself the evidence.
    log("started: pid %d, ppid %d, target %s, mode %s" % (os.getpid(), os.getppid(), a.target, C.mode()))
    atexit.register(lambda: log("stopped: pid %d exiting normally" % os.getpid()))
    for _sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(_sig, lambda n, f: (log("stopped: pid %d got %s (ppid %d)" % (os.getpid(), signal.Signals(n).name, os.getppid())),
                                          sys.exit(128 + n)))
    if a.survey_dead:
        n = survey_dead_work(load_state(), dry_run=a.dry_run)
        log("survey-dead: %d rescue task(s) %s" % (n, "would be queued (dry run)" if a.dry_run else "queued"))
        return
    _CODE_HASH = code_hash()   # the code this process runs; a change means re-exec (stale_code)
    while True:
        try:
            stale_code()            # a landed tools/*.py fix must reach this process, not wait for a restart
            guard_ok = live_guard()
            if guard_ok:
                apply_moves(load_state())        # a class change is a file move, so it lands before the feed reads the tree
            ctl(["reap"])  # jobs of finished workers
            # keep the control plane honest: reconcile queue/registry with the filesystem and recover dead workers
            sr = ctl(["sync", "--restart-dead"])
            for line in (sr.stdout or "").splitlines():
                if line.strip():
                    text = line.strip()
                    log(text if text.startswith("sync:") else "sync: " + text)   # control.py labels its own lines
            # safe, conservative cleanup every pass: only removes merged/clean/idle trees with no outside claim
            cr = ctl(["cleanup"])
            for line in (cr.stdout or "").splitlines():
                if line.strip() and ("removed" in line.lower() or "deleted" in line.lower() or "worktree" in line.lower()):
                    log("cleanup: " + line.strip())
            fed = cont = retired = rescued = 0
            if guard_ok:
                unserved = unserved_classes(warn_only=True)
                if unserved:
                    log("config: class(es) with docs but no slot: %s" % ", ".join(
                        "%s (%s count 0)" % (c, "/".join(s)) for c, s in sorted(unserved.items())))
                apply_orch_reviews()
                replanned = replan_unserved()
                if replanned:
                    log("replan: queued %d replan task(s) for docs at an unserved class" % replanned)
                fed = feed()
                cont = continue_partial(load_state())
                retired = retire_dead()
                rescued = survey_dead_work(load_state())
            probe_free()
            drop_queued_busy()
            log("feed +%d, continued %d, abandoned %d, rescued %d; %s" % (fed, cont, retired, rescued,
                                                                          refill(a.target if a.target is not None else C.pool_total())))
            ctl_script("cpu_cap.py", ["ratchet"])
            if guard_ok and land():
                verify_async()
                ctl(["cleanup"])  # landed trees go
                log("landed; post-landing verifier started")
        except (Exception, SystemExit) as e:      # an unattended loop must survive one bad pass. SystemExit too: control.git()
            #   and friends call sys.exit on a failed git command, which is not an Exception and used to end this
            #   process with no log line (2026-11-14 13:43, 2026-11-15 10:31: a MERGE_RR.lock collision)
            log("pass failed: %r\n%s" % (e, traceback.format_exc()))   # the traceback names the line; the repr alone cost a code read (2026-11-12)
        if not a.interval:
            return
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
