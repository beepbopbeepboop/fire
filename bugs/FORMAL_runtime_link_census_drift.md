# FORMAL: `formal-runtime-link` is red on stale export facts

Found 2026-12-26 while updating the runtime-header census for the Mojo-source
t-string render helpers (`mojo_tstring_render_part_{int,bool,double}`). Those
three helpers are accounted for in the census now; the failures below are
independent of that change and fail on the pre-change tree too.

## What was run

    python3 tools/memslot.py --gb 8 --label runtime-link2 -- \
      python3 test_formal_runtime_link.py

## What was seen

Both architectures fail the same six checks (229 passed, 6 failed, 235 checks):

    FAIL arm64: the set of names the dylib exports outside `runtime_abi()` is
      as expected, by class ... ['mojo_bound_method_call_packed',
      'mojo_contextvar_get', 'mojo_contextvar_reset', 'mojo_contextvar_set',
      'mojo_exc_class_name', 'mojo_lock_acquire', 'mojo_lock_enter',
      'mojo_lock_exit', 'mojo_lock_locked', 'mojo_lock_release',
      'mojo_sig_is_vararg', ...]
    FAIL arm64: 565 word-shaped entry points exported, FORMAL.md §6 phase 2
      publishes 522
    FAIL arm64: 483 reachable with no heap handle, FORMAL.md §6 phase 2
      publishes 444
    (and the same three for x86_64)

Before the render-helper census edit the same rows were 562/480 exported/
reachable against the published 522/444, so the drift (40 exported, 4 more
taking a heap handle) predates this branch. The extra-export list has also
grown past `expected_extra` in `test_formal_runtime_link.py` by eleven names:
`mojo_bound_method_call_packed`, `mojo_contextvar_get/reset/set`,
`mojo_exc_class_name`, `mojo_lock_acquire/enter/exit/locked/release`,
`mojo_sig_is_vararg`.

## Expected

`test_formal_runtime_link.py` is a registered green job in the `proofs` bucket;
its export-set check and FORMAL.md §6 phase 2 table should agree with the
built runtime dylib.

## Exact next step

1. For each of the eleven names above, decide whether it is public runtime ABI
   (declare it in `runtime/fire_runtime.h`, so `runtime_abi()` sees a signature)
   or internal-only (add it to `expected_extra` in
   `test_formal_runtime_link.py::test_link_line_is_the_dylibs_exports` with
   its class and reason).
2. Re-measure the dylib and update `FORMAL.md` §6 phase 2's exported/reachable
   rows and the prose counts around them (`78 of the 522`, `121 of the 643`),
   then re-run `python3 test_runtime_header_scan.py --fix` and
   `python3 test_formal_doc_truth.py` so the census copies stay in step.
