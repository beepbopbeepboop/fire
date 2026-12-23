# CODEGEN: eight `gimple_struct_*` format tests are red on the parent commit

Found 2026-12-23 while running `test_gimple_runner.py` in full after
`CODEGEN_forwarded_tagged_box_lost_at_hop` landed (commit d6cd0273d). The
eight failures are IDENTICAL on the parent commit (`0d730df87`), so the
hop fix did not cause them. This doc records them; it does not diagnose them.

## Failing tests (all `test_gimple_stdout`, in `test_gimple_runner.py`)

- `gimple_struct_float_formats`
- `gimple_struct_mixed_int_float_formats`
- `gimple_struct_mixed_reads_survive_a_derivation`
- `gimple_struct_mixed_reads_without_a_static_index`
- `gimple_struct_uniform_formats_still_uniform`
- `gimple_struct_keyword_arguments`
- `gimple_struct_Struct_instance`
- `gimple_struct_Struct_data_attr_call_raises`

## Measured

Each program was extracted from the test file and compiled through
`compile_mojo_to_gimple_exe` on both `0d730df87` (exported with
`git archive`) and `d6cd0273d`. The stdout is byte-identical on both trees in
all eight cases. Representative:

```
fn main():
    var p = struct.pack('<f', 1.5)
    var t = struct.unpack('<f', p)
    print(t[0])
```

- expected `1.5`, got `4609434218613702656` (the IEEE-754 bit pattern of 1.5 as an integer)
- `gimple_struct_Struct_instance` prints nothing and exits 1 on both trees.

Full-file tally at `d6cd0273d`: `793 passed, 8 failed`.

## Not yet established

- Whether these were green at some earlier commit (no bisect done).
- Where the float is lost: the `struct.pack`/`unpack` shim, the per-slot
  kind recording (`mojo_repr_list_kinds`), or the `Struct` class path.

## Next step

1. Bisect `gimple_struct_float_formats` alone over `git log` to find the
   commit that turned it red. It is a single small program, so each step
   is one compile.
2. If the bisect lands on a commit that changed `_struct`/`struct` shim
   lowering, start there; otherwise dump the generated C for the program
   and check whether `t[0]` is read with the float accessor.
