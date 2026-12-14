# CODEGEN: self-host build is gcc-red at HEAD (semicolon-shape + _clscell_* error family)

Filed by the parent lane, 2026-12-13, from independent measurements by lanes
a20n87, a20n143, a20n191, a20n194 (all gb30 self-host/`mojoc` builds admitted
under memslot, peaks 17.6–18.7 GB, all `build failed`, exit 1, no
`mojo_selfhost` produced). This is the fleet-wide blocker for every GIR
self-host probe lane; it is recorded inside those docs but had no doc of its
own, so no lane could claim the fix itself.

## Symptom

The reference dump succeeds; the `gcc -fgimple` compile of the generated
closure rejects it with three error shapes (37 diagnostics / 27 distinct
sites in the a20n194 measurement):

- `expected expression before '(' token` at `return self.<method>(...)`
  sites: `fire_compiler.py:10841, 10843, 10967, 11104`;
  `myinterpreter.py:9019, 9028, 9407, 9417, 9418, 9420, 11984`;
  paired `invalid argument to gimple call` at `fire_compiler.py:11241` (x4),
  `myinterpreter.py:9021, 9030, 9344` (x4), `11985`, `5266`.
- `gimple_codegen.py:5696` `expected expression before '-' token`;
  `:5697` `non-trivial conversion in 'integer_cst'`.
- Missing `_clscell_*` members at `myinterpreter.py:1504-1507, 2608, 2634`.

Line numbers drift as the tree moves; re-measure before bisecting. The
a20n91 `__dataclass_fields__` dylib load fix is an ancestor and does NOT
unblock this build (verified by a20n194).

## Next step

1. Reproduce once: `tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out_dir>`
   (no nested memcap) and capture the first gcc errors.
2. Bisect the first site: the `return self.<method>(...)` shape suggests a
   shared semicolon/one-liner lowering in the reference codegen of
   `fire_compiler.py`/`gimple_codegen.py`; the `_clscell_*` member errors are
   a distinct mechanism. Fix the generating lowering, not the generated C.
3. Verify: clean-tree build produces `mojo_selfhost`; `print(1)` ladder runs;
   one GIR probe reports `identical`; reference halves of the GIR tests stay
   green; stdlib-syntax/stdylib verdicts unchanged.

## Done when

A from-tree self-host build succeeds (no sibling/CAS binary substituted —
the CAS fingerprint includes the worktree path, so a sibling binary is never
proof), the ladder passes, and at least one previously-blocked GIR probe
(a20n191/a20n194/a20n143 docs) runs `identical` against the fresh binary.
Then delete this doc and fix citations in the GIR docs in the same commit.

Related: `bugs/hard/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
(bootstrap criterion blocked on this), `bugs/gate-bootstrap-stage2-dumps.md`.
