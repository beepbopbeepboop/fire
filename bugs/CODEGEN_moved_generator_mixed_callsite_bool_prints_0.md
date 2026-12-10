# CODEGEN: a mixed-type call-site bool captured by a moved generator prints as 0

Found while fixing `CODEGEN_bool_capture_of_moved_generator_prints_0`
(branch work/bug-codegen-bool-capture-of-moved-genera). That fix types a
capture `bool` only when the bool-ness is PROVABLE (bool literal binder,
`bool`-annotated parameter, or every visible call site provably bool).
The mixed shape below is not provable statically, so it keeps the
`object` capture -- but the value still loses its bool tag at the
generator-start boundary, which is a separate dynamic-word bug.

## Repro

    def outer(showtb):
        def gen():
            yield 0
            print("restore", showtb)
        for v in gen():
            print(v)

    outer(False)
    outer(1)

CPython prints `restore False` then `restore 1`. The compiled build
prints `restore 0` then `restore 1`. Exit 0: silent wrong output.

## What is known

- Not a print bug in general: the same mixed calls through an ORDINARY
  function (`def show(b): print("b", b)`; `show(False)`; `show(1)`)
  build and print `b False` / `b 1` correctly (verified on the same
  branch). The dynamic-word path preserves the tag there.
- The loss is at the moved generator's start boundary: the capture is
  passed as a plain int64 word (`mojo_list_append_int` /
  `mojo_gen_call_with` in the escaping trampoline), so by the time the
  moved body prints it, `False` is indistinguishable from `0`.
- No static capture type is sound for this shape (the parameter really
  is bool on one call and int on another), so the fix cannot be a
  better annotation in `_lower_escaping_generators`. It needs the
  dynamic path: stamp the capture as a tagged/boxed word (the
  `mojo_box_from_bool` machinery `_generator_value_kind` already uses
  for tagged yields) and read it back through the boxed accessor, or
  teach the moved generator's start shim to forward the caller's word
  kind the way an ordinary call does.

## Next step

In the escaping trampoline built by `_lower_escaping_generators`
(`mojo/middle/coro.py`), pass a capture whose evidence is "mixed: some
call sites provably bool, some provably int" as a boxed word instead of
`append_int`, and declare the moved body's parameter from the box
(`mojo_box_get_*` / `mojo_repr_boxed` as the consumer dictates). Pin
with a test next to `test_nested_generator_bool_capture.py` comparing
`outer(False)` / `outer(1)` against CPython for both the direct and
escaping shapes; the provably-bool shapes must keep printing via the
`bool` parameter from the sibling fix.
