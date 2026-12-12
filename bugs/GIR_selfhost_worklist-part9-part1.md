# GIR self-host worklist part 9 part 1: a `chain` subcommand that diffs the four PARAM-CHAIN steps between the reference and the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part9.md` (hard). Its Plan, step 2, needs the same
measurement run on both the reference path and the self-hosted binary, then read side by side. The
trace that prints the four steps already landed (`12cae84a2`, `_gmh_trace_param_chain` in
`mojo/backend_gimple/module_gen.py`, env-gated by `GMH_PARAM_CHAIN=fn:param[,...]`). What is missing
is the tool that runs both sides and says which step differs. Today a person does that by hand.

## Goal

Add `tools/selfhost_probe.py chain <SELFHOST_OUT> <fn:param> [...]`. It runs the reference compile
and the self-hosted compile of one corpus program with `GMH_PARAM_CHAIN` set, parses the
`PARAM-CHAIN` stderr lines, and prints one row per pair with the four steps side by side. It names
the FIRST step (in chain order: `container_obs`, `noncontainer_obs`, `container_types`, `inferred`)
whose value differs.

## Acceptance

- `python3 tools/selfhost_probe.py chain <dir> digits:acc` (program defaulting to
  `tools/pydiff_corpus/funcs/32_recursion_accumulator.py`, overridable with `--file <path>`) prints
  one row per pair: the four step values from each side, and `first differing step: <name>` or
  `all four steps identical`.
- Exit status is 0 when every pair matches on all four steps, and nonzero otherwise, with the
  differing step named in the output.
- The reference side runs with no binary; the self-hosted side needs `<dir>/mojo_selfhost` and
  refuses cleanly (nonzero, a message naming the missing path) when it is absent.
- No change to the compiler: `_gmh_trace_param_chain` is read as it is. Unset `GMH_PARAM_CHAIN` must
  leave emitted C byte-identical (the trace already guarantees this; the tool must not set it for
  any other run).
- The integrator's first run of this subcommand against the built binary is what decides part 2's
  step. Its result is written into `bugs/GIR_selfhost_worklist-part9-part2.md`'s Goal, not here.

## Done when

New test `test_gir_selfhost_worklist_part9_chain.py` (added by this part). It needs no binary and no
build. It feeds canned `PARAM-CHAIN` stderr text to the parsing and first-difference function that the
subcommand uses, and asserts: (a) identical sides report `all four steps identical` and exit 0; (b)
sides that differ only in `container_types` report `first differing step: container_types`; (c)
sides that differ in both `container_obs` and `container_types` report `container_obs` (the earlier
step). Run it with `python3 -m unittest test_gir_selfhost_worklist_part9_chain`.

## Notes

- Do not reuse `test_gir_selfhost_worklist_part9_part1.py` (that is the landed `_param_ctype` test,
  commit `42900519d`) or `..._part2.py` (the reference oracle, `8d81be0ff`) or `..._part3.py` (the
  trace pin, `12cae84a2`). Their names are taken.
- The reference side can reuse the path `selfhost_probe.py probe` already takes for the reference
  output. Do not add a second reference runner (CLAUDE.md: no parallel implementations).
- The subcommand does not run the self-host build. The build is the integrator's (about 15 min,
  10 GB); this part only reads what the built binary prints.
