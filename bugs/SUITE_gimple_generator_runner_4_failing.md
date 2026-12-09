# SUITE: test_gimple_generator_runner.py has failing cases on master

Status (2026-12-09): **1 of the original 4 remains.** The dict-key fix
below measured 520 passed, 2 failed on its branch (master before it:
518 passed, 3 failed); the tagged nested-tuple-slot fix has since
landed case 2 as well (see Landed), leaving case 4.

## Landed 2026-12-09 (fixed)

- `cls_class_attr_dict_get_yield` (case 1 below) is fixed. Root cause: the
  coroutine emitter (`mojo/backend_gimple/cpp_async.py`) stringified an Int
  dict key with `mojo_str_from_int`, which is an unregistered content string.
  The runtime finds an integer-keyed slot only through a key the int-text
  conversion registered (`mojo_int_str_transient`), so the lookup missed and
  `cls._value_map.get(k)` in a compiled generator yielded NULL and crashed on
  `x.val`. The plain path uses the `_kw` twins. The fix is
  `_cpp_dict_key_access`, which returns `('_kw', '(int64_t)(k)')` for a
  non-str key, and the get/subscript/set arms in `cpp_core.py` call the
  matching `mojo_dict_*_kw` twin. Pinned by the existing case and by
  `generator_int_key_dict_set_then_get` (set and get in one generator body).
- `scan_opcodes_nested_tuple_slot` (case 2 below) is fixed. The nested
  tuple slot was bound as the producer's private tagged pair list, so
  printing it leaked the flat `[tag, word, ...]` layout and
  destructuring it read those pairs as the tuple. The fix (`8ccdf68d0`,
  merged in `f17e9ae71a`) converts the tagged box once at the unpack
  site into an ordinary tuple (`mojo_tagged_tuple_unbox`). Pinned by
  `nested_tuple_slot_prints_and_destructures_as_a_tuple` and the
  neighbouring nested-slot cases in `test_gimple_generator_runner.py`,
  and by case 2 itself.

## Still open

- `cpp_fsutil_iter_files_walk_tree_glob_tree` (case 4 below): not fixed.
  Confirmed so far: `iter_files` in the case calls its `get_files` through
  a lambda wrapper (`get_files = (lambda *a, **k: _walk(*a, walk=_files, **k))`).
  Its result is consumed by `mojo_iter_word`, which raises
  `TypeError: object is not iterable` from `mojo_iter_boxed_list`. The word
  reaches the generic iterator and is not recognised as a generator handle.
  Not yet confirmed: whether `mojo_dyn_call` returns a generator handle or a
  plain value. Next step: make a minimal repro that calls a lambda-wrapped
  generator through a callable local, print the value's word from C, and
  check it against `mojo_iter_gen_handle`. A non-generator word means the
  dyn-call of a generator start function with kwargs (`walk=`) is mis-packed.
  The same shape with a `str` argument is refused in the compiler, which is
  correct, so that refusal is not the bug.

## Original failing cases (for reference)

1. `cls_class_attr_dict_get_yield`: expected `42\n43\n`, compiled output `''`.
2. `scan_opcodes_nested_tuple_slot`: CPython `mod\nmod\nmod\n2\nmod\nmod\n`,
   compiled `''`. (Also named in `bugs/hard/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union.md`.
   The tagged nested-tuple-slot shape behind it — printing the nested slot as
   a value and destructuring it — was fixed on 2026-12-09 by converting the
   tagged box into a real tuple at the unpack site; its own doc was deleted
   with the fix, and `nested_tuple_slot_prints_and_destructures_as_a_tuple`
   in `test_gimple_generator_runner.py` is the regression test.)
3. `cpp_coroutine_body_reads_marker_module_constant`: printed `'root'` where
   the test expects the compiled program's output to match CPython.
4. `cpp_fsutil_iter_files_walk_tree_glob_tree`: CPython `13\n31\nTrue\n0\n`,
   compiled `''`. Uses `_walk=os.walk` / `_glob=glob.iglob` runtime-callable
   defaults on a generator.

Cases 1, 2 and 4 produce empty compiled output (the program ran but printed
nothing, or died). Case 3 prints a different value.

## Case 3 (`cpp_coroutine_body_reads_marker_module_constant`)

Passes on current master (the run above). Nothing to do; it is not in the
failing set.
