# CODEGEN: `globals()[name] = value` for a name the module never binds aborts the compiled analyzer

**Status: open, unclaimed here — this is the `bug:COMPILE_FAIL_Tools_cases_generator_analyzer`
area (the compiled analyzer must build and behave like CPython; that claim is held by
`fix-rescue-compile-fail-tools-cases-generator-analyzer`). Filed by the
rescue round for the compile-fail tools-cases generator analyzer bug (its doc was retired by 22adbe73a), which hit it while
running the bug family's own acceptance test and did not fix it (different
claim).**

## What was run

On master `5d7bf71c1` (2026-12-08), in a clean tree:

    python3 test_analyzer_build.py

(the acceptance test for the compiled `Tools/cases_generator` analyzer: build
CPython's analyzer with `fire.py build`, then require its stdout on
`Python/bytecodes.c` byte-identical to CPython's, plus the 1 GB peak-RSS
regression).

## What was seen

The BUILD step passes (exit 0, no `error:` line). The compiled BINARY then
exits 1 at run time:

    Unhandled exception: NotImplementedError: globals()[name] = value:
    creating a new module global at run time is not supported by the
    compiled path
    0  libmojostdlib.arm64.dylib  mojo_raise + 432
    1  libmojostdlib.arm64.dylib  mojo_unavailable_callable + 0
    2  analyzer-bin               _lexer_toplevel + 4892
    3  analyzer-bin               main + 32

The source shape is CPython's `Tools/cases_generator/lexer.py` lines 76-78:

    operators = {op: pattern for op, pattern in globals().items() if op == op.upper()}
    for op in operators:
        globals()[op] = op

A module-level loop stores into `globals()` under a run-time key. The guard
that raises is `mojo/backend_gimple/emit_infra.py`'s globals-subscript-store
lowering (~line 11039): it writes through the chain of module-global fields
it knows (`module_globals_bound_names`), and a key matching no bound name
lands in the `else` arm, which raises "creating a new module global at run
time is not supported by the compiled path".

## What was expected

The analyzer builds AND runs, with stdout byte-identical to CPython — that
is the test's contract, and it held before: `6c661dd89` (2026-11-15) landed
byte-identical compiled output on `Python/bytecodes.c` (and removed the
analyzer's part3-part2 bug doc with the fix), and `22adbe73a` (2026-11-16)
records `test_analyzer_build.py` passing on that tree. So this is a
regression in the window `22adbe73a..master`, NOT the guard's own invention:
the guard dates from `0c1bcf18a` (2026-11-13, "lower module-scope globals()
in the compiled path") and the analyzer ran fine while it existed. What
regressed is either what REACHES the guard or what `module_globals_bound_names`
/ `globals()` enumerate.

## Two hypotheses, and how to tell them apart

1. **Dict iteration feeds the store a non-key.** `for op in operators`
   iterates a dict literal. If iteration yields something other than the key
   (the shape behind the module-globals-compiled gate job, fixed by a60a8f773 — that gate job
   is red with first-bad `4278b1105f`, "integrate
   bug-codegen-dict-iteration-yields-key-te-2", 2026-12-08, the same window),
   the stored key matches no bound name and the guard fires. Distinguishing
   test: a minimal source — `COMMA = ","` at module level, `ops = {"COMMA":
   ","}`, `for op in ops: globals()[op] = op`, then read `COMMA` — compiled
   with `fire.py build`. If the gate red's fix (that doc's own work) lands,
   re-run this test FIRST: it may already be green.
2. **`globals()` enumeration grew a name the module never binds.** The
   comprehension at lexer.py:76 takes every UPPERCASE name in `globals()`;
   if the compiled module's `globals()` view now includes compiler-injected
   or provenance-qualified names (recent module-globals work: `5f61b2427`,
   `bc7b56cc2`) that are not module-level assignments in the source, those
   keys have no assignable global field and reach the raise. Distinguishing
   test: print (or lldb-break on `mojo_raise`) the key value that reaches
   the `else` arm in a minimal build of the lexer.py shape.

## Exact next step

1. Reproduce minimally (the `COMMA`/`ops` source above, `fire.py build`,
   run) — that isolates the defect from the 5000-line analyzer and says
   whether hypothesis 1 or 2 is live.
2. If the key reaching the raise is a real module-level name (COMMA etc.),
   it is hypothesis 1 (iteration) — coordinate with
   the module-globals-compiled gate bug (fixed by a60a8f773; same window, same area; if that
   fix covers this, delete this doc and note it there).
3. If the key is a compiler-injected name, the fix is on the enumeration or
   the bound-name census side (`module_globals_bound_names` /
   `emit_stmts._note_global_slot_kinds` neighbourhood), and the analyzer's
   own acceptance (`python3 test_analyzer_build.py`) is the proof.
4. Whatever the cause: `test_analyzer_build.py` must exit 0 with the
   byte-identical comparison AND the RSS check passing before this doc is
   deleted.

## Notes

- Found 2026-12-08 by the rescue round for
  the compile-fail tools-cases generator rescue doc (that doc was already
  retired on master by `02b355924`/`22adbe73a`; the rescue's own finding —
  the dataclass field-dump dunder bypass — is fixed separately in
  `mojo/backend_gimple/module_gen.py` with the
  `gimple_dataclass_field_dump_consults_the_field_dunder` pin and the p3p2
  build driver).
- The other red the same gate ledger recorded (`int64-native-arith`,
  `type-string-ratchet`) is unrelated to this shape.