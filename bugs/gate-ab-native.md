# Gate: `ab-native` is red because the native compiler's output differs from the reference's

**Job:** `ab-native`. Filed 2026-11-25 by the full gate at `ec1c68c09` (165 passed, 5 failed; the other three were fixed the same day).
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green.

The self-hosted `mojoc` now builds, starts and writes valid text (`selfhost` and `mojoc` pass), but its `.ci` is not the
reference's, so this job fails: see `bugs/hard/GIR_selfhost_compiled_output_diverges.md` for the measured divergences, the
debugging method (`tools/selfhost_probe.py`, `lldb` with ASLR on) and the next step. This job was green on 2026-10-25, when the
bootstrap chain last passed; the changes since that touch what the compiled compiler does are the presence bits (11-01), the IR
(11-13..11-21), stage 5c tagged parameters (11-20..) and the solver (11-24).

Not disabled on purpose: the gate should keep saying it is red. Reproduce: `python3 tools/suite.py ab-native`.

## Done when

`python3 tools/suite.py ab-native` is green on master (the job's own `mojoc`
dependency builds first). The regression pin for the 2026-12-08 fix below is
`python3 test_default_literal_param_ctype_erased.py`.

## Status 2026-12-08 — partial fix: default-literal parameter evidence now fires on the compiled path

`mojo/middle/funcs_shared.py::_default_literal_param_ctype` gated all four
default-literal evidence branches (`''` -> `char *`, `b''` -> `MojoBytes *`,
`0.5` -> `double`, container literal -> the container type) on
`ptype is None`. An absent annotation is the word 0 in the compiled compiler
(`fire_compiler._ann_absent`), so no branch ever fired there and an
unannotated `prefix=''` parameter was declared `int64_t` where the reference
declares `char *` — at both the definition (`_param_ctype`, whose own gates
already use `_ann_absent`) and the prototype. The same `pt is None` gates in
`module_gen`'s forward-declaration loop are converted too. All six sites now
test `_ann_absent(...)`, the conversion `_param_ctype` already carries.

Landed with `test_default_literal_param_ctype_erased.py` (red before:
erased-absent `0` returned `int64_t`; green after) and `test_gimple.py`
483 passed / 0 failed, both under `tools/memslot.py --gb 8`. Reference-path
output is unchanged (`_ann_absent(None)` is true, exactly as `None is None`
was; the pinned reference signature stays `char * greet... (char * prefix)`).

Still open: the job itself. Proving `ab-native` green needs a built `mojoc`
(self-host probe / suite run), which this round did not build; the remaining
divergences are the parent doc's memory-reclamation wall and any further
erased-annotation sites of the same class. Integrator: run
`python3 tools/suite.py ab-native` (and the self-host probe) and keep this
doc until the job is green on master.
