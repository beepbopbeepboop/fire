# Gate: linkmode is red on master

**Job:** `linkmode`. Filed by the full gate at `14306aa866`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py linkmode`), then fix the cause.

## Gate ledger

- **Last known working:** `bb76a6ad50` integrate fix-gate-extend-register-refusal
- **First known not working:** `1bc54ef549` Merge master into gir-fix (worklist: keep both Status sets)
- **Seen red in the full gate at:** `14306aa866` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-14306aa8.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-linkmode.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status (2026-12-28, lane fix-rescue-linkmode — PARTIAL: locus 1 landed and pinned; the red case now fails at `shutil`; job stays disabled)

The one red case is `test_link_mode.py::test_uncompiled_module_marker_raises_from_a_sibling_module`
(sibling `mk/helper.py` does top-level `import argparse`, `build()` returns
`argparse.ArgumentParser(prog="x")`).

- On master `14b5cb720`: `rc=1 stdout=''` (an unhandled exception inside argparse's construction chain).
- On this branch: `rc=0 stdout="loud: shutil.get_terminal_size: module 'shutil' is not compiled into this binary\n"`.
  The argparse dylib now constructs `ArgumentParser`; the first uncompiled call is `shutil`, reached from
  `HelpFormatter.__init__`. The fixture's exact text (`argparse.ArgumentParser: ...`) therefore still does not
  match. The expectation note at the end of this doc still applies: the fixture must not be rewritten to
  match this output.

**Locus 1 — landed (`module_gen._gmp_compile_imports` no-source discard).** A dylib member's host Lib file
counted as "compiled" after `71cd369f1` made `_compile_imported_module` refuse it, so a no-source stdlib
module stayed in `_compiled_modules` and its marker call fell into the scalar stub. The discard predicate now
mirrors that refusal via `_is_cpython_dylib_member_path`.

Pin: `test_link_mode.py::test_no_source_stdlib_import_in_sibling_module_stays_uncompiled` (sibling
`import shutil`, `shutil.get_terminal_size()`, no argparse chain). On master `90925d177` the same source
prints `silent-stub-or-ok` (rc=0), the silent stub; this branch raises the loud `shutil` message. Fails
before, passes after.

**Loci 2 and 3 — already on master, not in this branch.** `calls_shared._resolve_overload` already has the
`**kwargs` survivor filter (`_has_dstar`), and `emit_calls._lower_builtin_dict` already stores the written
keywords over the copy (the mixed form). The attempt's versions of both were dropped in the rebase as
duplicates; master's versions are the ones that count.

**Copy-constructor guards — kept, not yet pinned.** Because `_resolve_overload` now lets a `**kwargs`-only
`__init__` survive on any name, the copy-constructor lookups in `emit_loops` (×1) and `emit_methods` (×2) must
check `'copy' in param_names`. Without a pin: a probe of a `**kwargs`-only `__init__` followed by `x.copy()`
gave identical output on master and this branch, so the guard's behaviour is unmeasured. A pin needs a case
that reaches `_lmc_copy` or `_emit_fieldwise_copy_into` with a `**kwargs`-only `__init__` on a struct.

**Remaining, in order.**

1. The argparse construction chain (the `focus/LAND-codegen-stdlib-dylib-typing-literal` landing doc was DELETED at 9971c949d when its factory pin went green; this remaining chain is still open).
   The factory pin `test_argparse_argumentparser_cross_unit_runs` must print `hello`. The first uncompiled
   locus on that chain is now `shutil` inside `HelpFormatter.__init__`. Earlier measured blockers
   (`dict.pop` on an unannotated `kwargs` parameter answering the `char*.pop` stub `0`, `unknown action 0`)
   were not re-measured on this master.
2. Pin the copy-constructor guards (see above).

**Expectation note for whoever closes this:** the fixture's loud-raise expectation predates the alloc-by-tag
marker arm (`511416538`) and p21's cross-unit kwargs binding, which deliberately made marker construction
succeed for registered tags. Once the chain above lands (factory pin green), this fixture's expectation should
become the CPython outcome (construction succeeds — observable, e.g. read back `.prog`), not the raise. Until
then neither expectation passes, so the job stays `disabled=` and this doc stays.

Verification (memslot gb8, this lane, branch `work/fix-rescue-linkmode` rebased onto master `90925d177`):
- `test_no_source_stdlib_import_in_sibling_module_stays_uncompiled`: PASS on branch; on master the same
  source printed `silent-stub-or-ok` (FAIL).
- `test_uncompiled_module_marker_raises_from_a_sibling_module`: still FAIL (the `shutil` text above).
- `test_uncompiled_marker_alias.py`: PASS.
- Not run: `compile_stdlib.py` and `build_stdlib_dylib.py` (the integrator's stdlib gate, required for
  `mojo/backend_gimple/module_gen.py`), the full `linkmode` job (integrator's gate).
