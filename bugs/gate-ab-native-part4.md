# Gate ab-native part 4: an erased absent return annotation must take the unannotated path

Part 4 of 4 of the split replan of `bugs/hard/gate-ab-native.md` (see its
SPLIT line). Independent of parts 1-3; this is the RETURN-annotation half of
the same `_ann_absent` contract, and the parent doc names it as the next
candidate after the parameter class.

## Goal

The parent doc's 2026-12-09 statuses close the parameter-annotation class and
name the `return_type` sites as the next candidate. The simplest one is a
directly testable module-level rewrite: `out_result.lower_pointer_out_results`
rewrites a function whose only `out` parameter is a pointer into a function
that RETURNS the pointee, and it is gated on `fs.return_type is not None`. On
the compiled path an absent return annotation is the erased word `0`, so the
gate says "annotated" and the rewrite is skipped:

    >>> from fire_compiler import FunctionDef, ReturnStmt
    >>> from mojo.middle import out_result
    >>> def mk(rt):
    ...     return FunctionDef(name='f', params=[('outv', 'Pointer[Int]')],
    ...                        return_type=rt, body=[ReturnStmt(value=None)],
    ...                        param_convs={'outv': 'out'})
    >>> s = [mk(0)]; out_result.lower_pointer_out_results(s)
    >>> s[0].return_type, s[0].params
    (0, [('outv', 'Pointer[Int]')])      # reference spelling (None): ('Pointer[Int]', [])
    >>> s = [mk('Int')]; out_result.lower_pointer_out_results(s)
    (Int, [('outv', 'Pointer[Int]')])    # annotated: unchanged, must stay unchanged

Make the gate apply the shared absence contract (`_ann_absent` / truthiness)
so both absent spellings rewrite identically, and a real return annotation is
still left alone. Then audit the rest of the return-type `is None` / `is not
None` gates in the compiler sources and convert the ones that decide
"declared vs inferred" the same way; sites whose value is a dataclass field
outside the measured erased class keep their current spelling if converting
would change reference behaviour, and the test must say which is which.

## Acceptance

- `out_result.lower_pointer_out_results` with `return_type=None` and with
  `return_type=0` produce the same rewritten function: the `out` parameter is
  removed and the return type is the pointee spelling.
- A real return annotation (`'Int'`) is NOT rewritten: the function keeps its
  parameter and its return type.
- Every `return_type is None` / `is not None` gate converted in this part is
  named in the test, and the test proves the erased spelling takes the same
  arm as `None`.
- Reference-path behaviour is unchanged: `test_gimple.py` stays green.
- The conversion uses `fire_compiler._ann_absent` (or `not <field>` where the
  site is a truthiness test), not a new predicate.

## Done when

Test: `test_erased_return_annotation_gates.py` (new, pure Python, no build).
Command: `python3 test_erased_return_annotation_gates.py`

The test builds the three `FunctionDef`s above (`None`, `0`, `'Int'`), runs
`lower_pointer_out_results`, and requires the first two results to be equal
and the third untouched. It is RED before the fix (the erased case is
skipped), GREEN after, and needs no `mojoc`.

## Where to start

- `mojo/middle/out_result.py:64-90` `lower_pointer_out_results`, line 73.
- The other return-type gates the parent doc lists under the same class:
  `mojo/middle/closures.py:771`, `mojo/middle/solvers.py:892,903`,
  `mojo/backend_gimple/module_gen.py:15283,15923,16011,17772,20151,20402`,
  `mojo/backend_gimple/emit_funcs.py:718,5017,6716`,
  `mojo/backend_gimple/emit_loops.py:4287`,
  `mojo/backend_gimple/emit_methods.py:3362`.
- `fire_compiler._ann_absent` is the contract; `out_result.py` already imports
  from `gimple_ctypes`/`fire_compiler`-adjacent modules.

## Status

- Filed 2026-12-09 by the replan of `bugs/hard/gate-ab-native.md`.
- Measured red on this tree: the erased case leaves
  `(0, [('outv', 'Pointer[Int]')])` where `None` gives
  `('Pointer[Int]', [])`.
- The parent doc's memory-reclamation wall and any residual corpus divergence
  are NOT this part; they stay in `bugs/hard/gate-ab-native.md` and
  `bugs/hard/GIR_selfhost_compiled_output_diverges.md`.
