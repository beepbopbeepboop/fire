# CODEGEN: a generator with a float-AND-str-observed parameter prints the float truncated; the plain twin prints it correctly

Found 2026-12-23 while fixing the generator-construction call-site-evidence
bug (that fix landed on this branch: the scalar-observation walk, the
`_int64_may_hold_float` row and the bool/None call-site tagging now see a
generator's SOURCE name). This shape was NOT in that doc's measured set and
still differs from the plain twin after that fix. Measured on this branch
(reference GIMPLE backend, compile + run vs CPython on the same text).

## Measured

```python
# generator
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g("s")
next(it)
```
- CPython `1.5\ns`; compiled `1\ns`. (The float is truncated at the
  construction site; the string is fine.)

```python
# plain twin, same body without the yield
def g(a):
    print(a)
g(1.5)
g("s")
```
- CPython `1.5\ns`; compiled `1.5\ns` — CORRECT. The two disagree.

## Why: the plain path boxes by kind through `_param_box_names`, and the
## generator construction site bypasses that table

Scalar pass (Pass 1.3d, `_gmp_scalar_params_from_observations`): the
observation set `{'double', 'char *'}` has `_has_cs`, so the slot is
recorded in `_int64_may_hold_str` and the FLOAT row is excluded by design
("those rows own the slot, and a box would hand the string or list a
MojoBox where it expects its own pointer"). `_box_float_call_args`
therefore never fires for either spelling.

The plain call site boxes anyway: `_box_param_call_args`'s `_names` falls
back to `gen._param_box_names.get(callee)`, and at emission time
`_param_box_names['g'] == {'a'}` (measured: the BOX_PARAM debug shows
`names=['a']`, and the double argument is boxed by `box_word_value`'s kind
arm — `mojo_box_from_double(1.5)`). The body's `mojo_cstr_or_int_str`
spells the 'd' box as `1.5` and the str box as `s`.

The generator construction site (`emit_calls._box_generator_start_args`)
passes `boxed_names=_bnames` EXPLICITLY to `_box_param_call_args`, so the
table fallback never runs; `_bnames` is `param_boxed_names(gen, func_node,
fname_raw)` (body contradiction / `= None` / kind tests — none fire here)
unioned with the bool/None call-site literal row (none here). Nothing boxes
the double: `_t2 = (int64_t)1.5`, the body prints `1`.

## The open question: who writes `_param_box_names['g']` for the plain twin

Measured by probing the three bare-name write sites inside
`_gmh_record_param_box_names` (the `_pb_free` loop, the two fixpoint arms):
at the end of BOTH of that function's invocations `_param_box_names['g']`
is EMPTY (the `_pb_free` loop writes `g: set()`; both fixpoint arms never
fire for `g` — `forwarded_param_names`/`param_default_none_names` answer
empty for it, logged). At emission time the row holds `{'a'}`. So the
write happens AFTER the second invocation and BEFORE emission, through a
path a grep of `_param_box_names[` / `.setdefault(` / `.update(` on the
attribute does not show. The remaining in-repo candidate writers are
`funcs_shared.register_imported_symbol`'s two (import-only — this program
has no imports) and a write through a local alias.

## Next step

1. Identify the writer: after the second `_gmh_record_param_box_names`
   invocation in `gen_module_impl`, replace `gen._param_box_names` with a
   tracing dict whose `setdefault` returns a tracing set (and whose
   `__setitem__` prints), re-run the plain twin, and read the stack off the
   first write of `g`.
2. Extend that writer's evidence source to generator source names — the
   same `_gmp_generator_def` resolution (per-gen `_generator_api` +
   `_supported_generators`) the scalar-evidence fix landed uses; the writer
   evidently keys off `all_functions`, which cannot hold the source name.
3. Consumer side: `_box_generator_start_args` should union
   `gen._param_box_names.get(fname_raw)` into `_bnames` (the plain path's
   fallback it currently bypasses), so once the writer sees the generator's
   name the construction site boxes by kind automatically.

Verification: the generator program above prints `1.5\ns`; the plain twin
keeps printing `1.5\ns`; the `gimplegenerators` suite failure set stays the
pre-existing one recorded in `bugs/gate-gimplegenerators.md`.