# `formal-receiver-position`: the subscript receiver lift is right; the element load it uses is not

The job `formal-receiver-position` (`test_formal_receiver_position.py`, run by the
suite with `--formal --no-prove --backend=arm64` and `--backend=x86_64`) is
red on nine cases. Four are crashes in the receiver lift, four are refusal
diagnostics whose text the test no longer matches, and one is a test
placeholder. The lift itself — `_subscript_receiver_target` in `formal/build.py`,
which answers `bs[0].m(x)` from the element type — is the part this job exists
for, and it is working for every case whose element type the source states. The
crash is one level down: the element `bs[0]` it hands to the lifted method call
is lowered to the list's *first field* (the count) instead of the element, so
the call receives the count as its receiver and dereferences it.

## What the crash is

```
def first(bs: List[Box]) -> Int:
    return bs[0].get()
```

builds and runs under CPython (`v=5`); under the image it segfaults on arm64
(`exit status -11`) and returns garbage on x86-64. The minimal `first(bs: List[Int], i) -> Int: return bs[i]`
shows the same defect without a method call: `bs[1]` returns the list length
(3) rather than the element at index 1 (2), and `bs[0]` returns 3 rather than
1. The receiver lift is not at fault — `first` is called with the list and the
index, and the list subscript `bs[0]` / `bs[i]` inside it is the only thing
that comes back wrong.

The by-value list layout the `--formal` path uses is `[count: i64][e0…]`: the
count is at offset 0 and the elements start at `BLOB_HEADER_BYTES`. A subscript
must address `base + BLOB_HEADER_BYTES + index*stride` (the blob path in
`formal/arm64_codegen.py:_emit_subscript_addr` does exactly this). The element
load the receiver lift produces instead reads the base itself — `ldr x0, [x0]`
for `bs[0]`, i.e. the count — and the method/field access then treats that
count as a pointer/box. The count is a plausible-looking pointer-sized word,
which is why the failure is a segfault rather than a wrong number.

This is the list-subscript half of the receiver family; the other four cases
(`refuse_a_subscripted_receiver_is_spelled_as_written`,
`refuse_a_method_the_element_struct_does_not_declare`,
`refuse_a_method_call_on_a_call_result_receiver`,
`refuse_a_specialized_method_call_on_a_call_result_receiver_too`) are refusal
diagnostics whose expected needle is
`` `bs[i].get(…)` cannot be lowered ``. Those four run (they do not segfault)
and the code refuses with a longer diagnostic instead: the new lift handles the
stated element type, and the unstated-element-type path still refuses, but with
the `receiver_struct`/frame wording rather than the short needle the test
carries. The test's expected message is stale for the paths that now lift; the
one place the refusal text should be the short needle is the genuinely-unstated
case, and that is a test expectation to reconcile with the emitter, not a
reason to loosen the lift.

The ninth, `a_string_literal_is_quoted_and_a_dict_display_is_an_ellipsis`, is
a placeholder: the test expects the literal `'{...}'` and the emitter spells a
dict display `'{…}'` (ellipsis). The source's own spelling is what a refusal
quotes, so the test's expectation is the thing to change, not the emitter.

## What is not yet done

The element load is still the first field. Fixing it means making the
subscript address the element (`base + BLOB_HEADER_BYTES + index*stride`)
wherever the `--formal` path lowers a subscript on a list base, not just the
receiver lift — the same defect shows in a plain `bs[1]` with no method call.
The model's `subscript_base_lowering` is the one place that decides the
`load` vs `blob` spelling; a declared `List`/`Tuple` base must answer
`("blob", 8, False, None)` so the emitter/arm64 blob path applies the header
and the index. (An attempt at that gate did not change the built image, so the
path being exercised on this job is not the model function that was patched —
the fix has to be made at the codegen that actually lowers the `--formal`
subscript, and that site still needs to be pinned.)