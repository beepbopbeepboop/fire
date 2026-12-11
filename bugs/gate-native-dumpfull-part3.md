# The bytes path's `mojo_bytes_from_cstr` intermediate is never freed

Part 3 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

On the bytes path, a C string is turned into bytes by `mojo_bytes_from_cstr`, and the resulting intermediate (the
C string or the first bytes object, whichever the lowering creates) is consumed by the next call and then dropped.
Find where the lowering in `mojo/backend_gimple/` produces the `mojo_bytes_from_cstr` result and where it is consumed,
and free the intermediate after its consumer, using the existing fresh-temp registration (`free_fresh_read_operand` or
the equivalent in `emit_infra.py`). Do not free the value when the consumer keeps a reference to it.

Measure first with `compile_to_gimple` on a snippet that takes the bytes form of a string literal and passes it to a
call, to see the exact `mojo_bytes_from_cstr` call and the unfreed temp.

## Acceptance

- The generated C for the bytes snippet frees the `mojo_bytes_from_cstr` intermediate exactly once after its consumer.
- A case where the consumer stores the bytes (so it escapes) keeps its value and is not freed.
- A linked run of the snippet in a loop prints the same output as before.

## Done when

Test (new): `test_bytes_frees_cstr_intermediate.py`, in the repo root beside `test_sum_frees_fresh_operand.py`.
Command: `python3 test_bytes_frees_cstr_intermediate.py`
Red before the change on the non-escaping case, green after; the escaping case is green both before and after.

Pins that must stay green: `test_sorted_frees_fresh_operand.py`, `test_call_arg_nonescaping_frees.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
