# step-22 verdicts (chunk b)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 12 | test_formal_hostmods_conformance.py | T | build: test_formal_hostmods_conformance.py imports 'exec_budget', which is not a stdlib or sibling | Was a parser bug (see Status 2026-12-13): parses now; next refusal is the unresolved `exec_budget` import (`exec_budget.py` is a SKIP_FILE in `formal/imports.py`). | afe54a437 |
| 13 | test_formal_interop.py | T | build: test_formal_interop.py imports 4 modules this backend cannot build, and every one of them | Was a parser bug (see Status 2026-12-13): parses now; first named blocker is the unresolved `exec_budget` import. | afe54a437 |
| 14 | test_formal_os_backing.py | T | build: test_formal_os_backing.py imports 2 modules this backend cannot build, and every one of t | Was a parser bug (see Status 2026-12-13): parses now; first named blocker is the unresolved `exec_budget` import. | afe54a437 |
| 15 | test_formal_shlex.py | T | build: test_formal_shlex.py imports 2 modules this backend cannot build, and every one of them i | Was a parser bug (see Status 2026-12-13): parses now; first named blocker is the unresolved `exec_budget` import. | afe54a437 |
| 16 | test_formal_str_methods.py | T | build: test_formal_str_methods.py imports 'exec_budget', which is not a stdlib or sibling module | Was a parser bug (see Status 2026-12-13): parses now; next refusal is the unresolved `exec_budget` import. | afe54a437 |
| 17 | test_llm/dumb_gemm.mojo | T | [FloatLiteral] * m * k is a REPETITION, and this path can only lower one whose count it can read | Runtime repetition count `[0.0]*(m*k)` (lines 49-51) is not a build-time literal; formal frame-only path cannot reserve dynamic slots. Still true 2026-12-13 (see Status). | 3484a6f6e |
| 18 | test_pin_FORMAL_declared_parameter.py | T | build: test_pin_declared_param_fix_present: 'os' has no home: module-level symbol table empty for  | Formal path refuses the module-level name `os` read inside the Python test function (no register/slot/constant home). Unchanged 2026-12-13. | 5851f1e29 |
| 19 | test_regress_callable_ctype_param.py | T | build: test_regress_callable_ctype_param.py imports 'mojo.middle', which is not a stdlib or sibl | `mojo/middle` is in SKIP_DIRS in `formal/imports.py`, so the resolver deliberately does not resolve compiler-internal packages. Message changed since 2026-11-07; reason corrected (see Status). | 5851f1e29 |
| 20 | test_regress_gencodec_pinned.py | T | build: sys.path.insert(): `sys.path` is not a module with a library on this link line — `path` is | Formal path refuses a call through a value a module hands back (`sys.path.insert()`); wording changed since 2026-11-07, refusal the same in substance. | 5851f1e29 |
| 21 | test_regress_split_coro.py | T | build: test_regress_split_coro.py imports 'mojo.backend_gimple', which is not a stdlib or sibling | `mojo/backend_gimple` is in SKIP_DIRS in `formal/imports.py`, so the resolver deliberately does not resolve compiler-internal packages. Reason corrected (see Status). | 2c0f32aaf |
| 22 | test_regress_stale_budget_literal_fix.py | T | build: `isinstance(...)` is not lowered on this path, and the reason is a property of the NAME r | Formal path refuses `isinstance` (a run-time type question) in the Python test body; message changed since 2026-11-07. | 2c0f32aaf |

T=11 M=0 S=0 C=0

## 2026-12-13: rows 12-16 were a parser bug, now fixed; all rows re-measured

Branch `work/a20n03-step-22-verdicts-b`, fix commit `afe54a437` (this doc's
update rides its own commit on the same branch). All eleven files were
rebuilt directly with `fire.py build --formal --no-prove` on 2026-12-13;
the messages above are the current first-100-chars. None of the eleven
builds. The sweep itself no longer contains ten of them: root `test_*.py`
drivers are out of sweep scope (`skip_root_tests` in
`tools/formal_sweep.py`'s `find_source_files`, since `e66a345f1`), and
row 17's `test_llm/` is in `formal/imports.py`'s SKIP_DIRS.

Rows 12-16 (the five `Expected ASSIGN got COLON` parse errors) shared one
root cause that the November reason ("Not Mojo source (Python test file
swept as Mojo)") misnamed — the same misnomer chunk a corrected on
2026-11-22 for its rows 2, 7 and 11. Each file's first `if case...:` (a
variable literally named `case`: `if case.oracle[0] != "value":`,
`if case == "":`, `if case.refusal:`, ...) was taken by `_parse_if_cond`
for Mojo's `if case <pattern> = <value>:` form on the name alone, and
refused at the header colon. `_is_match_case_if` in `fire_compiler.py`
now discriminates on a depth-0 `ASSIGN` before the depth-0 `COLON`, so
ordinary `case`-variable conditions parse as expressions in `if`/`elif`/
`while`/`comptime if` alike, and the genuine pattern form still binds as
`MatchCaseIf`. Regression cases `case_named_variable_in_conditions` and
`match_case_if_wildcard_still_parses` in `test_interp_oracle.py` (34
passed). After the fix all five files parse and stop at import
resolution on `exec_budget`, a driver helper in SKIP_FILES — an
unresolved-import verdict, not a parse verdict.

What remains, unchanged in substance: row 17 (runtime repetition counts
need dynamic frame slots on the formal path — a programme-sized piece of
formal/model list handling, not attempted here) and rows 18/20/22 (the
formal path refusing Python-test-body constructs: a homeless module
name, a call through a module value, `isinstance`). Rows 12/13/14/15/16,
18, 19, 20, 21 and 22 only re-enter any census if root test drivers are
re-scoped into the sweep, which `e66a345f1` deliberately ended.

