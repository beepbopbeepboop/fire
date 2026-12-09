# CODEGEN: a STARRED tuple target over a tuple-keyed dict splits the key TEXT

Status: open, measured 2026-12-08 while fixing the starless arm
(`CODEGEN_dict_tuple_key_as_a_loop_target_does_not_unpack`, since fixed and
deleted). PRE-EXISTING, and outside that doc's scope: its Next step named the
starless tuple arm only.

Measured (`tools/pydiff.py`):

    def main():
        grid = {(0, 1, 2): "x"}
        for a, *rest in grid:
            print(a, rest)
    main()

    CPython  : 0 [1, 2]
    compiled : T ['1', '1', '0', '0', '0', '3', '3', 'I', ...]
               (the characters of the tuple key's `T1...` content spelling)

`_gen_for_dict`'s starred arm unpacks the key string's characters at
positions measured from the key TEXT's runtime length. It never asks for the
slot's key object (`mojo_dict_iter_key_obj`, added by the starless fix), so a
container key is split as text. The `.keys()` shape
(`for a, *rest in d.keys()`) already unpacks correctly — `_gen_for_list`'s
kind dispatch routes a registered tuple element to the pair reads.

Next step:

1. In the starred arm, when the domain is a runtime fact (`mixed_keys`), ask
   for the key OBJECT first, as the starless arm now does: a container key
   binds its front slots from the tuple, the starred slot from the tuple's
   middle slice (`_emit_starred_slot_list`), and its end slots from the
   tuple's end; no object falls through to the character split with the kind
   refusal first (an int key is CPython's TypeError).
2. The starred slot's recorded element type is the obstacle: the text branch
   records `char *` (`_emit_starred_slot_from_cstr`) while tuple elements are
   boxed words. Both branches share one body, so the list must be built from
   boxed words in both (or the element record made a dispatched word) before
   `print(rest)`/`rest[0]` can read either shape correctly.
3. Regression beside `gimple_dict_tuple_key_unpacks_as_loop_target`: the
   program above, plus a starred str key in a mixed dict and an int key
   (TypeError).

## Done when

`test_gimple_matches_cpython` on the program above (and its str/int variants)
passes.
