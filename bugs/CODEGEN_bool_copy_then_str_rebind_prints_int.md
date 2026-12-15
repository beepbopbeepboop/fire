# CODEGEN: a bool copied to a local then rebound to str prints `1` before the rebind

## Symptom

```python
def f():
    b = True
    v = b
    print("cap", v)
    v = "hi"
    print("v", v)
f()
```

- Interpreter (`python3 fire.py run`): `cap True`, then `v hi`.
- Compiled path: `cap 1`, then `v hi` (measured 2026-12-15, reference
  compiler vs the interpreter; the post-rebind line is correct).

The int-literal twin (`v = 7; print(v); v = "hi"; print(v)`) is correct
on both paths, and the match-capture twin (`match b: case v:`) was fixed
with CODEGEN_match_capture_rebind_truncates. Only the plain copy of a
bool local misses.

## Mechanism (hypothesis, from the capture fix's evidence)

`mixed_scalar_locals` (`mojo/backend_gimple/emit_infra.py`) boxes a name
bound to more than one scalar kind, and `_mixed_scalar_binding_kind`
counts a bool/int binding as the `int` kind only for a provable literal
(`_mixed_scalar_int_binding`): `v = b` where `b` is a bool local
contributes no kind, so `v` reads as str-only, is declared from the
joined hint, and the bool store loses its bool evidence at the first
print. The literal `b = True; b = "hi"` spelling boxes correctly
because the bool literal itself counts.

## Exact next step

1. Reproduce with the program above through
   `test_gimple_runner.compile_mojo_to_gimple_exe` and dump the
   generated C to confirm which declaration/store the first print reads.
2. Decide the evidence rule: a binding whose `_quick_type` provably
   answers `_Bool` (never the `int64_t` fallback) should count as the
   int/bool kind in `_mixed_scalar_binding_kind` even when the value is
   a name, or the copy arm should carry the source's bool evidence the
   way `_record_bool_valued` does. Check the other consumers of
   `_mixed_scalar_binding_kind` (mixed-value scalar detection, the
   line-7620 scan) before widening it.
3. Pin the program above next to `test_match_comptime_fastpath.py`
   Test 12 (the rebound-bool subject cases), expecting
   `cap True\nv hi\n`.
