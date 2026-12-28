# test_type_string_ratchet_call_sites.py expects the pre-lenient list-read accessor

**Symptom:** `python3 test_type_string_ratchet_call_sites.py` reports
2 failures on master (0ecc5b462, measured 2026-12-27):

    FAIL consume_elements('MojoList *', 'int64_t') fetches int:
      got ... 'mojo_list_get_int_fast_lenient' ...
      want ... 'mojo_list_get_int' ...
    FAIL consume_elements('MojoList *', 'int') fetches int, coerces: (same shape)

The two `consume_elements` checks pin the element-fetch accessor a
comprehension/loop-local element load lowers to; the codegen now emits
`mojo_list_get_int_fast_lenient` where the test still expects
`mojo_list_get_int`.

## Context

- PRE-EXISTING: reproduces with the working tree reverted to master.
- The file is NOT registered in `tools/suite.py` (the registered
  `type-string-ratchet` job runs `test_type_string_ratchet.py`, a different
  file, and is itself disabled red — `bugs/gate-type-string-ratchet.md`,
  first known not working `00775d970c` "rustbench: lenient inlinable list
  read for loop-internal element loads"). The accessor switch
  (`_fast_lenient` for loop-internal element loads) is the same change
  family that doc records, so these two checks likely went stale in
  00775d970c and nobody saw it: an unregistered test is run by no gate.
- The rest of the file passes (the `mojo_class_getattr(mojo_classobj_tag(cls), ...)`
  class-word read check and the float-bit-accessor checks are green).

## Next step

Decide which accessor is correct for a loop-internal element load whose
kind is known (the `_fast_lenient` switch was deliberate — read its commit
and `bugs/gate-type-string-ratchet.md`), then either update the two
expected strings to the accessor the codegen emits today, or restore the
plain accessor if the switch was wrong. Do NOT delete the checks: they are
the only pin on which accessor `consume_elements` lowers to. Consider
registering the file (or its checks) in `tools/suite.py` once green, so
the pin cannot go stale again — registration is a suite change, decide it
with the fix.
