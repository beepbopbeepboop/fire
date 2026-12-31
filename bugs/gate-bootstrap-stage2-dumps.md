# Gate: bootstrap-stage2-dumps is red (2026-12-02)

Job `bootstrap-stage2-dumps` (the self-hosted `stage2/mojo` dumping each compiler source).
`make bootstrap` run 2026-12-02, after commit `3f9b3ed` and the three uncommitted fixes in this
commit:

- `bootstrap-stage1-transitive` PASSES (it was red before the scanner import fix).
- `bootstrap-stage2-cc` links (it failed on an undefined `param_value_class` before the generator
  forwarder).
- `bootstrap-stage2-dumps:myinterpreter.py` exits 139 (a segfault) after 37 min.
- `bootstrap-stage2-dumps:fire.py` hits the 60-min job timeout.
- `bootstrap-stage2-transitive`, `bootstrap-stage3-*`, `bootstrap-verify` and `bootstrap-validate`
  are skipped behind the dumps failure, so the byte-identity check has not run.

Next step: reproduce `myinterpreter.py` under `stage2/mojo` (the segfault), and find whether the
fire.py timeout is the same fault or a slow path. Verify is the acceptance: stage1 == stage2 ==
stage3 byte for byte.

## Status 2026-12-02 (segfaults fixed; a KeyError is next)

The stage-2 binary (built from HEAD plus these fixes, in a clean copy) crashed with a segfault in
three different compiled membership tests and debug-note formats. Fixed:

- `funcs_shared._arm_is_struct_union_call` / `returns_struct_union`: `known` is annotated `set`.
  The compiled path lowered `name in known` as a list membership, and a set is not a list.
- `emit_funcs._gen_struct_method`: `_m_boxed` and the self-hosted locked-types test are typed
  `set`; both were a dict-or-tuple or getattr-or-tuple value, so membership used list lookup.
- `emit_calls` (two sites) and `emit_infra` (one site): debug notes formatted a whole AST node
  (`{node}`) with an eager f-string. In the compiled path that node's list fields crashed
  `mojo_repr_list_kinds`. They now format `node.line`.

Result: `bootstrap_test_classes.mojo` and all 80 tracked `.mojo` files dump with exit 0.

Still open: the full `./mojo --dump ../myinterpreter.py` (about 45 min) ends with
`compile_to_gimple failed: KeyError: cursor` (exit 0, so the bootstrap's reject regex is what
catches it). The `KeyError` is a compiled-dict read of a record's `'cursor'` key. Candidate
records: `emit_stmts` (`_list_iter_cursor`), `emit_calls` (`_rec` in the list-iteration helper),
`cpp_core` (`_cpp_list_iter_cursor`). Next step: find which record lacks `'cursor'` in the
compiled run, by printing the record's keys at the `rec['cursor']` sites in a copy.

## Status 2026-12-02 (KeyError fixed in b36d7b330; the build is blocked by a new regression)

The `KeyError: cursor` is resolved. Bisecting `myinterpreter.py` by chunk, then by function,
isolated it to one function, `_mojo_next(iterator, *default)`, and then to the bare
`next(name)` arm that bound a cursor for any name. In the compiled build,
`_bind_bare_list_cursor` returned `None` for a non-`map` name, and the caller's
`if _bare is not None` took that as a record and read `rec['cursor']`. The other lane landed
the same fix as `b36d7b330` (a `_bare_list_is_single_pass` predicate). With it, a verification
build dumps `myinterpreter.py` to exit 0 with no error output, and `test_gimple` is 481/0 and
`compile_stdlib` has 0 failures.

Blocked: stage2 no longer builds from HEAD. `gcc -fgimple` fails on `ownership_destruct.py`
line 1446 (`names |= n`, "cannot convert to a pointer type"). Fixed in `9964e2c74` (a pointer slot of a destructured tuple is read as its own type). It was introduced by `c9f9094f1` (the
returned-tuple slot join); the parent of that commit builds. Until it is fixed, the stage-2
dumps and the rest of `make bootstrap` cannot be run from HEAD.

## Current blocker (2026-12-02, after 9964e2c74)

HEAD still fails the gcc stage with 95 "expected expression before '('" errors from the unpack
arity guard. That guard emitted casts as `mojo_raise_unpack_error` call operands, which `-fgimple`
rejects; fixed by `780ec7cf1` (operands routed through `int64_t` temps), refined in `42909bb25`.
Pinned by `test_unpack_length_error.py` (`check_guard_call_operands`). Not yet re-run through the
full stage2 build; that is the owner's gate.

## Status 2026-12-03 (the `names |= n` error is back in a full `fire.py` build at HEAD)

A `make -j20` of fire.py's whole closure at HEAD (`Already up to date`, so this is `9964e2c74`'s
tree) still reports `ownership_destruct.py:1446` `names |= n` ("cannot convert to a pointer type")
and `:1537` `if names & _captured`. Either the 2026-12-02 fix does not cover this shape, or it
regressed. Not yet reproduced in isolation. Filed alongside the cross-module
vararg call-packing errors in the same log, since fixed upstream (f1955324f).

## Status 2026-12-13 (stage1 closure stub-free and stage2-cc links; two fanout items still fail in the compiled binary)

Landed in the a20bv round (see `bugs/focus/GATE_red_recover-land_2026-11-02-part5-part2.md`):

- `bootstrap-stage1-transitive` is green again and its marker/doc are gone:
  the Python `--dump-full` closure of `fire.py` completes with no weak stub
  definitions and no `# ERROR` (measured directly, memcap peak 15.0 GB).
  The stubs were the Dec-10 contextlib host shim's stack-switch shapes:
  `_run_word`'s `await w()` on a parameter (now refused by A3 eligibility
  in `mojo/middle/coro.py` and claimed by the C++ backend, with caller/
  pair backend coherence in the same fixpoint), and
  `AsyncExitStack.callback`'s nested async `_run` (its unit refused the
  captured variadic call in `cpp_core.py`'s statement arm; now declined to
  the packing expression path). Dump-full also writes the joined C++
  companion (`fire_gen.cpp`) and `make stage2/mojo` compiles and links it,
  which the shim's cpp units require (extern-only in the .ci otherwise).
- Also fixed en route: a stale `_SELFHOST_SIGS` row for
  `jit_compile_and_execute` (6 vs the definition's 7 parameters — the
  stage2-cc "conflicting types" error), `mojo_is_tuple` dereferencing
  non-list words (segfault in `_fwl_collect` on line-number ints), and
  `_kinds_row_for_write` dereferencing the ptrreg harness's synthetic
  addresses for its mirror bit (both now allocation-guarded; the
  `kinds_table` tripwire's stale 40 B header assert updated to 48 B).

Still red in this fanout, measured with the rebuilt `stage2/mojo`
(single-file `--dump`, per-item reject shapes):

- `fire.py`: `compile_to_gimple failed: object is not subscriptable`.
  Prefix bisection (top-level defs): prefix through def 19 fails earlier
  with `generator expression could not be compiled into a generator:
  __genexp_0 — a captured value the synthesized generator cannot take`;
  the only genexp in defs 8-19 is `_first_input_index`'s
  `next((i for i in range(1, len(argv)) if argv[i].endswith(...) or
  os.path.isfile(argv[i])), len(argv))` (fire.py:552), capturing the
  `argv` list parameter. The full file reaches a different error first
  (`object is not subscriptable`, defs 20-39 not yet bisected).
- `myinterpreter.py`: `compile_to_gimple failed: object is not an
  iterator`. Prefixes through def 40 dump clean; culprit is later
  (a `next(...)`/`for` over a word the compiled cursor routing does not
  claim — check `itc.has_cursor` callers against reference behaviour
  once bisected).

Next step: bisect both to a single function each (prefix dumps with the
stage2 binary, one memslot session for the loop), fix the compiled-only
divergence in the reference codegen, and re-measure with the fanout.
Each compiled-codegen fix costs a stage1 dump + relink cycle (~40 min
plus memslot queue), which is why this round lands the stage1/stage2-cc
half and leaves the fanout disabled under this doc.

## Gate ledger

- **Last known working:** none recorded (no earlier full-gate run covered this job)
- **First known not working:** not bisected: the run at c883fd525e did not report this job green (it did not run there), so there is no last_good to bisect from
- **Seen red in the full gate at:** `6c7a854115` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6c7a8541.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-bootstrap-stage2-dumps.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status 2026-12-31 (both remaining items fixed on master; the doc is the switch)

The 2026-12-13 remaining per-item failures are gone on master. The latest
remaining blockers (`fire.py`: the genexp capture refusal and
`object is not subscriptable`; `myinterpreter.py`: `object is not an
iterator`) were fixed in the Dec 29 self-host batch: `27b300cb4` (a NULL
pointer arm beside a literal None arm of a ternary is None — the
subscripted miss in `gen_stmt_WithStmt`), `db06a88d0` (`next(iter(word))`
on an untyped word), `0f5bd0c24` (the generator-argument drain's call
parameter), `fe6f0b84a` (the two generator refusals) and `48d71767f`
(genexp desugar not capturing a builtin); the surrounding self-built
divergences from the same campaign are pinned by `tools/ratchet_cases/`.

Measured evidence on master: `tools/ratchet_files.txt` is empty after
`dc1d652fc` and `f803592bb` — the sh27 self-built compiler dumps every
module in `fire.py`'s import closure (including `fire.py`,
`myinterpreter.py` and `fire_compiler.py`) and every root `.py`/corpus
program byte-identically to the reference, with exit 0. All 42
`BOOTSTRAP_INPUTS` except `fire_main.py` are in that closure/corpus, and
`fire_main.py` is the reference-dump case already pinned by
`test_bootstrap_stage2_dumps_t_print.py`.

The job stays `disabled=` only because this doc is the switch; the
upstream full-closure dump is still tracked by
`bugs/gate-bootstrap-stage1-transitive.md`, and the gate chain skips
`bootstrap-stage2-dumps` behind it. Removing the marker turns the fanout
back on for when that upstream doc clears.

## Done when

    python3 tools/memslot.py --gb 8 --label x -- python3 test_bootstrap_stage2_dumps_t_print.py

passes with this doc deleted and the fanout enabled (the test asserts the
doc is gone, the fanout has no `disabled=` marker, and the reference dump
for `fire_main.py` still writes all four non-empty artifacts).
