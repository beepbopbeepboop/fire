# PART 4 — built c-analyzer LINKS but crashes at runtime (`IndexError` / `AttributeError: pprint`)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.
**Scope:** one commit. **Depends on:** link fixes (done); runtime half
improves with Part 1; **separate** from Parts 1–3.

## Objective

`fire.py build` now succeeds, but the produced c-analyzer **crashes at
runtime**. Goal: run correctly (matching CPython `python3 -m c_analyzer
...`). This part is distinct from "no undefined symbols."

## Verified facts

- `/tmp/ca_fixZ` (built, `.tmp/ca` cwd, `fire.py build` exit=0): 
  `Unhandled exception: IndexError: list index out of range`, exit 1.
  Output is terse (no traceback). 
- `.tmp/ca` original summary also: `exit 0` + `IndexError`. 
- `reg-analyzer-build` (**different** tree: `Tools/cases_generator`, NOT
  c-analyzer; pre-existing red on clean HEAD incl. "no bug doc tracks this
  job"): compiled `... exit 1: Unhandled exception: AttributeError: pprint`.
  `AttributeError: pprint` may be the same class or a separate stubbed
  `pprint`. Honest: not proven identical.
- **CPython** `python3 -m c_analyzer` with no args **also fails** (needs
  args; `add_commands_cli(...)`). So pick a fixed argv for A/B (e.g. a
  real `cmd_*` + a `.h`/`.c` file), compare CPython vs compiled on
  **identical input**. 
- read_table-class stub returning `0` (Part 1) produces `IndexError`; a
  runtime-stubbed callee may cause `AttributeError`. Disambiguate once
  Part 1 lands and read_table isn't stubbed.

## Root cause

Not a link error. Likely one of: (a) a still-stubbed generator returning
`0` where a sequence/object is expected (Part 1/3); (b) a runtime-stubbed
attribute/callee (`pprint`, `print`, `AttributeError`); (c) a real
semantic divergence (list index on empty; `_match.is_*` etc.). **Unknown**
until a backtrace is captured.

## Implementation plan

1. **Capture a real backtrace.** Build a tiny compiled repro; run under
   `lldb` (arm64 macOS; `CLAUDE.md` documents lldb + `fire_runtime.c`
   instrumentation + disassembly; ASan blocked: `gcc-mp-15` no libasan,
   clang rejects gcc-extension `...`). The current `Unhandled exception`
   prints no frame. Add source-level `fprintf` in `runtime/fire_runtime.c`
   at the raising site OR a minimal `__mojo_*` traceback hook.
2. **A/B identical argv.** CPython `python3 -m c_analyzer <args> <file>`
   vs. compiled `./c_analyzer <args> <file>`; diff stdout/stderr/exit.
   (`test_interp_oracle` style: same text, require identical output; see
   `test_gimple_tables_consumer_link` shape.) 
3. **Find `pprint`.** `grep` c-analyzer for `pprint`; check `_supported`
   runtime shim / `mojo_print`. `AttributeError: pprint` suggests an
   attribute lookup `pprint` on an object that lacks it in compiled mode.
4. **Fix root** (not silence): real `pprint` lowering, real sequence, or
   remove the stub once Part 1 makes the generator run. No `except:`
   masking; honest runtime error only if truly unsupported.

## Files / functions

- `runtime/fire_runtime.c`; `mojo/middle/exprtypes.py`;
  `mojo/backend_gimple/emit_*`; `fire.py` runtime shim. `pprint` source
  location to find. `_unhandled`/`Unhandled exception` printing site.

## Tests

- compiled-vs-CPython A/B on fixed argv + file; exit code + output match.
- minimal repro for `pprint` / `IndexError`. shared gate.

## Honest unknowns

Exact crashing site (need backtrace). Whether `AttributeError: pprint` ==
`IndexError` class. Whether argv-less runs are even valid (CPython fails
too). Largely gated on Part 1.
