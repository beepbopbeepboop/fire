# SUITE: test_gimple_generator_runner.py has 4 failing cases on HEAD

Found 2026-12-08 while verifying the generator-signature default fix
for a compiled async function (the companion `.cpp` used to spell such a
default as the undefined bare csym).

## What was run

    python3 tools/memslot.py --gb 8 --label gen-runner -- python3 test_gimple_generator_runner.py

On an untouched export of HEAD (`git archive HEAD`, run from its own dir with a
`.tmp/` present, since the test writes `.tmp/_part2_open_regression.txt`):

    510 passed, 4 failed

The same 4 fail on the fixed tree too, so they predate that change.

## The failing cases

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

## Next step

Not yet diagnosed. For each case: compile the `test_*` source with
`gimple_codegen.compile_to_gimple_with_cpp` (or the matching build helper),
run it, and read the stderr/exit code to see whether it is a crash or a
silent wrong value. Start with case 4, since it is the generator-signature
default path that is nearest the async-default work.
