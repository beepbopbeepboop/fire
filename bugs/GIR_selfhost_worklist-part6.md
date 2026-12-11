# GIR self-host worklist part 6: `!a` conversion dropped on a literal f-string

Split from `GIR_selfhost_worklist` (hard). In a literal f-string, the `!a` conversion is dropped
in the compiled path, so the value is formatted with `str` where CPython uses `ascii()`.

Affected corpus program: `strings/10_fstring_conversions.py`.

## Goal

Make the compiled f-string lowering honour the `!r`, `!s` and `!a` conversions on a literal f-string
(as it already does on a non-literal one, if it does; measure that first).

## Acceptance

- `strings/10_fstring_conversions.py` is OK under the self-hosted binary.
- `f"{x!a}"` for a non-ASCII string prints the `ascii()` escaping, matching CPython.
- The doc states whether the non-literal f-string path already handles `!a`; if it does, the fix
  reuses that path and does not add a parallel one.

## Done when

New test `test_gir_selfhost_worklist_part6.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/10_fstring_conversions.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Find where the f-string parser stores the conversion character and where the literal-chunk
  path reads it. The drop is at the handoff between them.

## Status (2026-12-10): planning round — measurement and plan, no fix landed

### Measured

- **The reference (python-hosted) compiled path is already correct.** `python3 fire.py --dump-full
  10_fstring_conversions.py` (copy in a scratch dir) lowers every `!a` interpolation through
  `mojo_repr_str_or_none(...)` then `mojo_ascii_escape(...)`, e.g. `text!a` at the `print` near
  line 1213 of the `.ci`, and `'é'!a` near line 1231. `python3 fire.py run` prints `'\xe9'` for that
  line, matching CPython. So the defect exists only in the SELF-HOSTED binary (`mojo_selfhost`), which
  is what `CODEGEN`'s corpus runs.
- **The non-literal path also handles `!a`.** `mojo/backend_gimple/cpp_core.py::_cpp_string_literal_expr`
  and `emit_exprs.py::_lower_StringLiteral` both have a `!a` arm that calls `mojo_ascii_escape`
  (runtime: `runtime/fire_runtime.c`, `mojo_ascii_escape`). The conversion is parsed by one
  function, `mojo/middle/resolve_shared.py::_parse_fstring_parts`, for every consumer, so there is
  no separate parser to reuse or duplicate. The fix must stay in the shared consumers.
- **Likely mechanism (unconfirmed).** `emit_exprs.py` (~line 563) reads the parser's tuples with
  `for kind, text, _spec, _conv in parts:`. `resolve_shared.py` (~lines 2277-2300) documents that
  a tuple-unpack from an UNKNOWN iterable types each slot `int64_t` (the "storage default"). Under
  the self-hosted build the `_conv` slot is therefore a boxed word, so `_conv == 'a'` (and
  `== 'r'`) compares an address, the arm is skipped, and the value falls to `_stringify_value`
  (plain `str`). The existing workaround in the same loop, `_as_str(_pv2)` on the lit path, shows
  the established fix shape: `fire_compiler._as_str` (~line 5292) re-tags a boxed slot as `str`.
  Note the same untyped slots `_spec` (`if _spec and not _conv`) and `_pc` are read the same way.

### Decision needed

- Confirm the mechanism on the self-hosted binary before choosing the fix. Two candidates, both
  applied at the one consumer: (a) re-tag each slot read in the main `for` loop with `_as_str`
  (the `_pv2` pattern) and compare `_conv`/`_spec` as re-tagged strings; or (b) give the loop
  targets a typed source, e.g. index the tuple and annotate, so the slot is never unknown. (b)
  is the root-cause fix if the mechanism holds; (a) is the established local idiom. Prefer (b) if
  the self-hosted compiler can type an indexed tuple read, otherwise (a).

### Implementation plan

1. Confirm the mechanism: build the self-host binary once (`python3 tools/selfhost_probe.py build
   <dir>` under memcap, ~15 min, 10 GB, integrator's job) and run `probe <dir>` on the corpus file.
   Then `dump-full` the self-hosted output and grep for `mojo_ascii_escape` in the `main` body;
   absence confirms that the `!a` arm is skipped.
2. Fix at `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral`'s main loop (~line 563), the
   same consumer `_fstring_sub_exprs` in `emit_infra.py` (~line 8621) reads. Apply the same change
   to both loops and to the `cpp_core.py` loop (`for kind, part_text, spec, conv in parts`, line
   1329, fed by `_parse_fstring_parts` at line 1312) only if the probe shows it too.
3. Regression test `test_gir_selfhost_worklist_part6.py` (new): the Done-when test as written
   above, plus a reference-path check that `dump-full` of `10_fstring_conversions.py` contains
   `mojo_ascii_escape` for the `!a` interpolations (this passes now, so it guards the reference
   path but cannot by itself show the self-host bug).

### Done-when correction

The Done-when command does not match the tool. `tools/selfhost_probe.py probe` takes the BUILD
DIRECTORY, not the binary, and prints `identical` / `DIFFERENT` per program, never `OK`. Change the
assertion to `identical` for `10_fstring_conversions`, and read `SELFHOST_OUT` as the directory
holding `mojo_selfhost`.

### Not verified here

The self-hosted binary was not built in this round (light-worker rule: a 15-minute, 10 GB build).
The mechanism above is inferred from source comments, not observed.

## Status (2026-12-10, round 2): Done-when test landed; fix still not landed

### Landed

- `test_gir_selfhost_worklist_part6.py`: the Done-when test, with the corrected assertion
  (`probe <SELFHOST_OUT> tools/pydiff_corpus/strings/10_fstring_conversions.py`, verdict line must
  read `identical`). It fails when `SELFHOST_OUT` is unset or holds no `mojo_selfhost`
  (verified: exit 1 with SELFHOST_OUT unset). It is not registered in `tools/suite.py`.

### Read this round (by source only; no self-host build)

- `gen` is an untyped parameter of `_lower_StringLiteral` (`emit_exprs.py:462`), so
  `parts = gen._parse_fstring_parts(val)` (`emit_exprs.py:531`) is an unknown-receiver call. The
  `-> list[tuple[str, str, str, str]]` annotation on the callee (`resolve_shared.py:2845`) does not
  reach that call site, so the four slots of `for _pk, _pv, _ps, _pc in parts` (`:542`) and
  `for kind, text, _spec, _conv in parts` (`:563`) are not typed by it. This is the same failure
  the callee's own docstring records for the old unannotated version.
- Candidate root-cause fix (b): annotate the call-site local, `parts: list[tuple[str, str, str, str]]
  = gen._parse_fstring_parts(val)`, in `_lower_StringLiteral`. NOT verified: nothing in the middle
  tier shows that an annotated local types a `for` tuple target on the self-hosted path. Check
  with `dump-full` on the self-hosted binary before landing it.
- Candidate (a), the idiom already used in the plain-literal loop (`_as_str(_pv2)`, `:549`), is
  the fallback if (b) does not type the loop targets.

### Next step (unchanged in substance)

1. Build once (`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   integrator's job) and run `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`.
   Expect `DIFFERENT`; the diff must show the `!a` / `!r` interpolations lowered as plain `str()`.
2. Apply (b) at the single call site in `_lower_StringLiteral`; re-probe. If still `DIFFERENT`, apply
   (a) to the `kind, text, _spec, _conv` loop only.
3. Only after the probe reads `identical` (and the `10_fstring_conversions` corpus file is OK), `git rm`
   this doc in the same commit and run `python3 tools/dangling_doc_refs.py --ratchet`.

## Status (2026-12-10, round 3): reference-path guard landed; self-host fix still not landed

### Landed

- `test_gir_selfhost_worklist_part6.py` gained an always-on `reference_guard()`: it runs
  `fire.py --dump-full` on a copy of `10_fstring_conversions.py` in a scratch dir and requires
  exactly 2 `mojo_ascii_escape (` calls (the two `!a` interpolations). It passes now (measured
  2026-12-10: 2 calls, 1.9 s, 0.1 GB) and guards the reference path against regression. It cannot
  show the self-hosted bug.
- The Done-when self-host check is unchanged: it still fails when `SELFHOST_OUT` is unset (verified:
  exit 1, message "SELFHOST_OUT is unset") and still needs a `mojo_selfhost` built by
  `tools/selfhost_probe.py build`.

### Not landed, and why

- The candidate fix (b) (annotate `parts: list[tuple[str, str, str, str]]` at the
  `gen._parse_fstring_parts(val)` call in `emit_exprs.py::_lower_StringLiteral`) is NOT applied.
  Nothing on this tree shows that an annotated local types a `for` tuple target on the self-hosted
  path (`resolve_shared.py` ~2270-2320 types unknown iterables as `int64_t`, and the annotation's
  reach into that path is unverified). Landing it unobserved risks a wrong-but-exit-0 self-host
  change, so it waits for the probe.

### Next step (unchanged, now the only remaining work)

1. Integrator: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   then `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`. Expect `DIFFERENT`;
   confirm the `!a` / `!r` interpolations lower as plain `str()` by grepping the self-hosted
   `dump-full` for `mojo_ascii_escape` in `main`.
2. Apply (b) at the call site in `_lower_StringLiteral`; re-probe. If still `DIFFERENT`, apply (a)
   (`_as_str`-retag) to the `kind, text, _spec, _conv` loop in `emit_exprs.py` (~line 563).
3. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet`, and register the test in `tools/suite.py`.

## Status (2026-12-10, round 4): candidate fix (b) landed; self-host effect NOT verified

### Landed

- `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral`: the call-site local is now annotated,
  `parts: list[tuple[str, str, str, str]] = gen._parse_fstring_parts(val)`. This is the candidate
  (b) from round 2. The annotation is a type-only change on the reference path.

### Measured

- Reference path unchanged: `fire.py --dump-full` of `10_fstring_conversions.py` before and after
  the edit gives byte-identical `.ci` files (`cmp`), with 2 `mojo_ascii_escape` calls both times.
- `test_gir_selfhost_worklist_part6.py` (the Done-when test): the reference guard passes; the
  self-host check FAILS with `SELFHOST_OUT is unset`, as designed. It cannot pass in a light
  worker, which cannot build the self-hosted binary.

### Not verified (integrator's job)

- Whether the annotation types the loop targets on the self-hosted path. The mechanism is still
  inferred, not observed.

### Next step

1. Integrator: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   then `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py`.
2. If the probe still reads `DIFFERENT`, apply (a) (`_as_str` re-tag of `_conv`/`_spec`) to the
   `kind, text, _spec, _conv` loop in `emit_exprs.py` (~line 568) and re-probe.
3. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet`, and register the test in `tools/suite.py`.
- Quick test not completed: `test_gimple.py` (18k lines, no case filter) ran for over 10 minutes
  under `memslot --gb 8` with no result and was stopped by hand before it reported. This is NOT a
  pass. The integrator should run it, or the `_lower_StringLiteral` f-string cases, on a gate.
