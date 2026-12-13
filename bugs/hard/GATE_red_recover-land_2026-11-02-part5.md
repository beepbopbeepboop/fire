SPLIT: GATE_red_recover-land_2026-11-02-part5-part2, GATE_red_recover-land_2026-11-02-part5-part3, GATE_red_recover-land_2026-11-02-part5-part4
# Turn the three bootstrap gate jobs back on once the closure is stub-free (part 5)

Part 5 of 5 of the retired `GATE_red_recover-land_2026-11-02` bootstrap-recovery
umbrella. Class: easy — a config change plus one closure-level verification. It is
the activation half of that former umbrella; parts 1–4 are the code that has to be
true first.

## State today (2026-11-13)

`python3 tools/control.py gate list` showed the three jobs OFF under TWO
entries:

    OFF  ^(…|bootstrap-stage1-transitive|…)…$   …  doc bugs/hard/GATE_recover_land_remainder.md
    OFF  ^(bootstrap\-stage1\-transitive|bootstrap\-stage2\-dumps|bootstrap\-stage3\-dumps)$
         …  doc (retired `GATE_red_recover-land_2026-11-02` umbrella)

The first entry originally named the deleted `bugs/mid/GATE_red_recover_land_2026-11-02` doc
(removed in `d44f44787`), leaving 23 jobs owned by no doc. That orphan-off-entry
bug was fixed by re-pointing the entry to `bugs/hard/GATE_recover_land_remainder.md`
and adding `test_gates_off_entries_name_a_doc.py` as the pinning test. This part
must not leave `bootstrap-stage1-transitive` matched by that 23-job entry either
— narrow that entry (drop the bootstrap name) or delete the entry as part of the
same commit, and say which in the commit message.

`mojoc` is NOT in this doc's entry any more (the parent doc's 2026-11-03 status
said it had been re-enabled here); it is still held OFF by the orphaned first
entry, so it is the orphan doc's to re-enable, not this part's.

## Goal

With parts 1–4 landed:

1. `python3 tools/suite.py bootstrap-stage1-transitive` passes: the Python
   `--dump-full` closure of `fire.py` contains no
   `unavailable in compiled mode` and no `# ERROR: compiling imported module`.
2. The chain that job unblocks passes:
   `bootstrap-stage2-cc`, `bootstrap-stage2-dumps`,
   `bootstrap-stage2-transitive`, `bootstrap-stage3-dumps`,
   `bootstrap-stage3-transitive`.
3. `tools/gates.json` no longer turns off
   `bootstrap-stage1-transitive`, `bootstrap-stage2-dumps` or
   `bootstrap-stage3-dumps` by any entry, and the orphaned first entry no
   longer matches `bootstrap-stage1-transitive`.
4. The retired `GATE_red_recover-land_2026-11-02` umbrella doc is deleted in the
   same commit, and `python3 tools/dangling_doc_refs.py --ratchet` passes after
   fixing anything it names.

If the closure dump still names a weak stub that parts 1–4 do not explain, fix
it here only if it is a one-symbol registration of the shape parts 1–2 already
handle; otherwise file it as a new `bugs/` doc with a minimal probe and leave
this part's jobs OFF, rather than turning the gate back on around a known stub.

## Acceptance

- Steps 1–3 above, each observed in `build/suite.log` (a PASS line per job),
  not inferred from a partial run.
- A fresh landing gate (`python3 tools/control.py gate list`) shows no OFF
  entry matching any of the three names.
- The umbrella doc is gone; its parts remain.
- No job was made green by an `expect=` marker, a skip, or a narrowed reject
  regex — the closure must genuinely be complete (the `reject` regexes in
  `tools/suite.py` stay as they are).

## Done when

File: `tools/suite.py` (the registry entry for the job; the job itself is the
test).

Command: `python3 tools/suite.py bootstrap-stage1-transitive`

It runs the one `tiny` closure job (measured 1.1-1.4 GB in the registry) whose
`reject=CLOSURE_INCOMPLETE` is exactly the parent doc's failure. Red today:
the dump contains the weak stubs / the `exprtypes` `# ERROR`. The rest of the
chain is the same command with each job name in turn.

## Where to start

- `tools/suite.py:2600-2690` — the five job registrations and their `deps`.
- `python3 tools/control.py gate off/on` — the only writer of
  `tools/gates.json`; do not hand-edit the JSON, and put the doc's name in the
  entry while it is still OFF.
- `bootstrap-stage1-transitive` needs `bootstrap-stage1-dumps` first (it is a
  dependency, run automatically by `suite.py`), and `stage2-cc` builds
  `stage2/mojo` from `stage1/fire.ci`.

## Status 2026-12-12 — measured: one stub left, and it is not a one-symbol registration

Step 3 is already done: `tools/gates.json` no longer matches any of the
three bootstrap jobs (`python3 tools/control.py gate list` shows only
`^(mojoc|selfhost)$` OFF), and `test_gates_bootstrap_jobs_not_off.py`
passes 2/2. The orphaned first entry no longer sweeps in
`bootstrap-stage1-transitive`.

Step 1 was measured by actually turning the job on in a scratch edit
(remove `disabled=` in `tools/suite.py`, delete
`bugs/gate-bootstrap-stage1-transitive.md`, take the name out of both
`expected_disabled` censuses in `test_suite.py`) and running the named
command with a raised timeout for machine contention:

    python3 tools/suite.py --timeout 14400 bootstrap-stage1-transitive

Result (`build/suite.log`): `bootstrap-clean` + `bootstrap-stage1-dumps`
42/42 pass; `bootstrap-stage1-transitive` **FAIL** (1488 s, peak
15.4 GB — a failed run, so not a trusted measurement):

```
exit 0, but the output contains
'# ERROR: compiling imported module|unavailable in compiled mode'
```

There is no `# ERROR: compiling imported module` line. Enumerating stub
definitions in the produced `stage1/fire.ci` gives exactly **2
definitions of 1 name**, `__mgco_contextlib_w_start`, called only from
`__mgco_contextlib__run_word_body` — `runtime/host_shims/contextlib.mojo:87`
`async def _run_word(w): await w()`. A minimal probe
(`compile_to_gimple` on `async def run_word(w): await w()`) reproduces
it in isolation (2 stub definitions; a defined-async callee gives 0).
Full probe, root cause (`mojo/middle/coro.py:_await_drive_stmts` builds
`{base}_start` for a parameter name) and fix plan:
`bugs/hard/CODEGEN_await_callable_param_stackswitch_stub.md`.

Per this doc's rule — fix a remaining stub here only if it is a
one-symbol registration — the job was **not** re-enabled: the scratch
edits were reverted exactly, the gate doc restored, and
`bootstrap-stage1-transitive` still carries
`disabled='bugs/gate-bootstrap-stage1-transitive.md'` (censuses back to
twelve). Step 2 (stage2/stage3 chain) was not run: it is part2's doc,
its first job is still disabled under
`bugs/gate-bootstrap-stage2-dumps.md`, and the undefined cpp-only
`_make_closure` externs in the stage-1 artifact are in its way.

Next round: fix `CODEGEN_await_callable_param_stackswitch_stub` (its
plan steps 1–4), then re-enable as described there (its last paragraph:
registry line, gate-doc deletion, both censuses twelve → eleven), and
re-run this doc's command to a PASS line in `build/suite.log` before
deleting this doc. The umbrella doc named in Goal 4 was already retired
by the split at the top of this file; nothing cites it any more.
