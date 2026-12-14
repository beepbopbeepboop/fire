# gate-gimple part2: pin the `_instance_module_object` `.links` sidecar cache paths

Parent: the `gate-gimple` gate doc in `bugs/hard/` (its SPLIT line names this part).

## Goal

F9 in the parent (commit `b3de56e83`, `monomorphize.py`) made the CAS object for a standalone module
compile publish a `.links` sidecar under its key, made a cache hit return the memoised dependency list, and made a
hit whose object predates the sidecar rebuild once to learn it. The parent records that only the MISS path was
exercised by probes:

> F9's rebuild-once-on-hit path and memo-hit path are new code exercised only on miss paths in probes so far.

The subject is `monomorphize.py::_instance_module_object` (~line 1392), with the memo `_INSTANCE_MODULE_OBJECTS`
(~line 1356). Pin all of its cache paths with a fast unit test — no compiler build, no gcc:

1. **Miss.** `_instance_module_object` builds the object, publishes the `.o`, publishes the `.links` sidecar from
   `build_stdlib_dylib._LAST_INSTANCE_OBJECTS`, records `(path, deps)` in `_INSTANCE_MODULE_OBJECTS`, and appends
   each dep to `gen._link_objects`.
2. **Memo hit.** A second call for the same module returns the memoised path without rebuilding, and re-appends
   the memoised deps to a DIFFERENT gen's `_link_objects` (the caller whose unit links the object next).
3. **CAS hit without a sidecar.** Pre-publish a `.o` under the computed key with no `.links`, then call: the
   function rebuilds once (`cas.publish(key, '.o', build())`), publishes the `.links` sidecar from that rebuild,
   and returns the rebuilt object. A following call is then a memo hit.
4. **Build failure.** A build exception memoises the falsy `''`; the next call returns `None` without retrying
   (the documented "a module that does not compile yields None; the caller keeps today's dangling extern").

The test isolates the CAS: set `cas.CAS_DIR` to a `tempfile.mkdtemp()` (restore it in a `finally`) and clear
`monomorphize._INSTANCE_MODULE_OBJECTS` per case. Stub the compiler boundary instead of compiling —
`build_stdlib_dylib.compile_module_to_c` (return trivial C, set `_LAST_INSTANCE_OBJECTS` to two synthetic paths),
`monomorphize.subprocess.run` (no-op) and `monomorphize._verify_object_target` (no-op) — and give the fake gen a
`_parsed_import(module)` that returns a temp module source path/text and the module name. Count `build` calls to
tell a memo hit from a rebuild.

The test must be a real pin, not a smoke test: while writing it, delete the memo-hit dependency re-append in
`_instance_module_object` once and confirm case 2 fails; delete the `cas.lookup(key, '.links') is None` rebuild
branch once and confirm case 3 fails; revert both deletions before committing.

## Acceptance

- New file `test_instance_module_object_links_sidecar.py` at the repo root; `python3
  test_instance_module_object_links_sidecar.py` exits 0 and prints one PASS/OK line per case above.
- The file is declared in `test_suite.py`'s `UNREGISTERED` dict (the estate check reds on a `test_*.py` that no
  registered spec names, and this part is not allowed to register anything in `tools/suite.py`). Use the
  `_STANDALONE_TEST_REASON` group reason the other round-local pins use, or a one-line reason naming this part doc.
- It runs in well under 5 s, invokes no compiler or gcc, and writes only inside its temporary CAS dirs (nothing
  under `~/.gmojo` or the repo's `build/`).
- With the memo-hit dependency re-append removed, case 2 fails; with the missing-sidecar rebuild removed, case 3
  fails. Both red-before experiments are recorded in the test's docstring (or a comment) with what the failure
  was.
- No production source is changed: this part adds a pin for behaviour that already landed. If a case fails on its
  merits, that is a real defect — fix it at source in this part's commit and say so in the doc's Status.

## Done when

Test: `test_instance_module_object_links_sidecar.py`.
Command: `python3 test_instance_module_object_links_sidecar.py`

exits 0 with all four cases PASS.

## Status

Created 2026-12-13 by the replan of the `gate-gimple` gate doc. Nothing landed yet.
