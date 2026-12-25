# CODEGEN: subscripting a dict subclass behind an opaque word crashes

Found 2026-12-24 while fixing the dict-subclass bool-key subscript read (landed
2026-12-24). That fix is about key SPELLING when the receiver's static type is
known; this is the receiver's kind being unknown. Not bool-specific.

```python
class D(dict):
    def __missing__(self, k):
        return "miss"

def f(d, k):
    return d[k]

def main():
    d = D()
    d[7] = "seven"
    print(f(d, 7))
```

- CPython: prints `seven`.
- Compiled: exit 1, empty stdout, a native stack trace in stderr (frame in
  `f`, called from `_gimple_main`) — a wild access, not a clean error. The
  same shape with a plain dict (`d = {}`) works, so this is the subclass
  instance behind an untyped parameter.

Cause (the static half is confirmed; the runtime half is the next step's
question): `_lower_subscript`'s dict-subclass arm keys off the receiver's
STATIC type — `gen._dict_subclass_of(ot)` (emit_calls.py, the `_dsub_r` arm).
Inside `f`, `d` is a parameter with no static container type, so the read
lowers as an opaque `int64_t` word and takes the dynamic-container dispatch,
which asks the runtime registries (`mojo_is_registered_dict` and siblings). A
`class D(dict)` INSTANCE is not in those registries — it is a struct with a
hidden `_data: MojoDict *` field — so the word is not a registered dict, falls
to the list/pointer fallback, and the subscript reads through a wrong layout.

Next step: decide where subclass-ness survives an opaque word. Options: (a) a
runtime registry/tag for dict-subclass instances so `mojo_is_registered_dict`
(or a sibling the dispatch asks) answers for them, and the dispatch arm reads
`-> _data` as the static arm does; (b) compile-time tracking of the subclass
through the parameter (the `_actual_types`/`_dict_subclass_of` machinery would
have to record it at the call site). Measure first: what the fallback actually
emits for this program (compile with the gimple harness and read the generated
C for `f`) to confirm the wild-access site before choosing. Quick test: the
program above expecting `seven\n`, next to the existing dict-subclass cases in
test_gimple_runner.py (case 21 family).