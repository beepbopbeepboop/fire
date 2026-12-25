# CODEGEN: imported unannotated parameter outside None-test tagging drops a None literal

**Area:** per-file parameter boxing across the module boundary, for parameters
that `infra_infer.param_none_test_names` does not put in the tagged set. Split
out while fixing the imported None-tested function parameter bug (which fixed
the plain `def show_none(v): print(v is None)` case).

## Goal

Two shapes reach a per-file imported function whose unannotated parameter is
not published as a tagged parameter, and lose a literal `None` on the way:

### 1. Parameter used as a reference and tested against None

`helper.py`:

    def index_or_none(v):
        if v is None:
            return -1
        return v[0]

`main.py`:

    from helper import index_or_none
    print(index_or_none(None))
    print(index_or_none([7]))

CPython prints `-1` then `7`. On master and on
`work/bug-codegen-dataclass-defaults-remainder` (after the part6 fix) the
per-file build compiles and the program aborts:

    Unhandled exception: TypeError: object is not subscriptable
    in helper_index_or_none_9f63a2

`param_none_test_names` deliberately excludes `v` from the boxed set because
it is used as a subscript (`_reference_used`), so the importer has no
`_param_box_names` row for `index_or_none` and `_box_param_call_args` returns
the literal `None` lowered as `mojo_box_none()` then `_emit_call` unboxes it
to `0`. In the definer's own per-file compile `_lbt_boxed_none_compare` treats
every unannotated parameter as `_maybe_none`, so the body emits
`mojo_word_is_none(v)` (a registered-box test) rather than a NULL/word-0
compare; `mojo_word_is_none(0)` is false, so the function takes the subscript
branch on the NULL word. Same-file (`compile_to_gimple(do_imports=True)`)
passes because the unannotated parameter is specialized into `as_none` /
`as_list` overloads.

### 2. Parameter that is neither None-tested nor printed by the body

`helper.py`:

    def show_pair(a, b):
        print(a is None)
        print(b)

`main.py`:

    from helper import show_pair
    show_pair(None, 0)
    show_pair(0, None)

CPython prints `True`, `0`, `False`, `None`. Per-file build prints `True`,
`0`, `False`, `0`: `a` is tagged (it is None-tested by part6's fix), but `b`
is not in the imported callee's tagged facts, so the importer unboxes the
literal `None` to the bare 0 and `print(b)` renders `0`. This is the general
form of the part6 symptom for a parameter outside `param_none_test_names`.

## Next step

Publish the imported Python callee's parameter representation facts for the
remaining parameters (or carry the literal-None box across the imported call
when the callee's tag is unknown), so a `None` argument is not flattened to
the bare word 0 before the callee can see it. For shape 1, either keep the
importer from unboxing a boxed `None` for a reference-used parameter while
teaching the definer's body that the parameter uses the NULL/0 convention, or
keep the box on both sides; preserve the reference-word exception (`v[0]`
must still dereference a NULL/0 `None` as before). Add both programs to
`test_codegen_dataclass_defaults_remainder.py` (or a new per-file import test)
and run the one case under
`python3 tools/memslot.py --gb 8 --label <label> --`.

## Status

2026-12-25: filed while verifying the part6 fix; both shapes reproduce on
baseline master and on the part6 branch.
