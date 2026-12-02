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
