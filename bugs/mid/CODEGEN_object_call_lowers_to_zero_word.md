# `object()` lowers to the word 0 (compiled), a truthy instance (interpreter/CPython)

`object()` — the no-argument builtin — is lowered by the GIMPLE path as the
plain word `(int64_t)0`, so every consumer of the result reads it as the
integer 0 / None-shaped word. CPython (and this tree's own interpreter,
`python3 fire.py run`) make it a fresh instance: truthy, `type(o)` is
`object`, distinct identities.

    o = object()
    print(bool(o))     # CPython/interpreter: True; compiled: False

Measured 2026-12-24 (reference-compiled vs CPython, single file, no imports):

    box = [object(), 3]
    o = box[0]
    print('obj-truthy:', bool(o))

compiled stdout `obj-truthy: False`, CPython `obj-truthy: True`. The
generated C shows the call site itself collapsing: the list literal's first
element is `_t10 = (int64_t)0;` fed to `mojo_list_append_word (_t9, _t10)`
(a standalone `o = object()` emits `_t1 = (int64_t)0;` likewise), so the
loss happens at the CALL lowering, not at the list read.

The C++ generator path already has a dedicated arm
(`cpp_core.py`'s `if fname == 'object' and not e.args:`), so the builtin is
known to the backend; the GIMPLE call path has no arm for it and falls
through to the unknown-call zero.

## Next step

Find where `_lower_call` (mojo/backend_gimple/emit_calls.py) dispatches
builtins by name and add an `object` arm. The C++ path's arm is the model,
including its rationale: a fresh 1-byte heap allocation's address
(`(int64_t)(void *)malloc(1)`, cpp_core.py's `object` arm) -- "unlike a
constant stub -- e.g. always `0` -- which would make every `object()` call
compare equal, silently breaking any identity check". A constant
non-zero stub would fix `bool()` but break `object() is object()`-style
identity; the allocation gives both. The doc's repro above
(`bool(object())` must be True) is the quick test; compare against
`python3 fire.py run` on the same text.

Found while fixing the None-in-word-field truthiness bug
(CODEGEN_none_in_word_field_reads_true, fixed 2026-12-24 -- that doc is
deleted with the fix): its repro stores `object()` into a field; the
truthiness fix is unaffected (the repro's condition reads the field BEFORE
the store), but the store's value is the wrong word.