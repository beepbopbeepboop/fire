# GIR self-host worklist part 3: params/41 must be refused as the reference refuses it

Split from `GIR_selfhost_worklist` (hard). The worklist line for `params/41` said the program is
"refused by the Python reference too; not a self-host bug, needs the `_mojo_dflt_` cell design".
This part takes only the refusal half. The `_mojo_dflt_` cell design (making the program compile)
stays in `GIR_selfhost_worklist.md`, which is why the original doc is not deleted.

## Goal

The self-hosted compiler must refuse `tools/pydiff_corpus/params/41_mutable_default_beside_module_global.py`
the same way the Python reference does, rather than crashing or emitting a `.ci` for it.

## Measured (2026-12-10, reference)

`python3 fire.py --dump-full tools/pydiff_corpus/params/41_mutable_default_beside_module_global.py`
exits 1 with
`RuntimeError: cannot compile this program to a single .ci: it uses 4 C++20-coroutine generator symbol(s) (_mojogen_g_destroy, _mojogen_g_resume, _mojogen_g_start, _mojogen_g_value) ...`.
The cause is the mutable default on the generator `g`, whose companion `.cpp` cannot be returned by
`compile_to_gimple`. `python3 fire.py run` on the same file prints `[1]` and exits 0, so only the
single-`.ci` path refuses.

## Acceptance

- The self-hosted `--dump-full` on the file exits 1 and prints the same refusal class
  (`cannot compile this program to a single .ci`), with no SIGSEGV and no partial `.ci` written.
- The reference's refusal stays unchanged.

## Done when

New test `test_gir_selfhost_worklist_part3.py` (added by this part). It runs the reference
`python3 fire.py --dump-full <file>` and the self-hosted `--dump-full` on the same file (binary in
`SELFHOST_OUT`), and asserts both exit 1 and both contain `cannot compile this program to a single .ci`.
It fails when `SELFHOST_OUT` is unset.

## Notes

- Find where the self-hosted path turns a generator's companion request into a crash or a silent
  output, and make it take the same refusal branch that `compile_to_gimple` takes.
- Do not add a `params/41` special case. The refusal must come from the generator-companion check.
