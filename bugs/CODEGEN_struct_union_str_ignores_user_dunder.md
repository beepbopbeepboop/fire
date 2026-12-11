# CODEGEN: `str()`/`print()` of a struct-union word ignores the arm's `__str__`

Found 2026-12-10 while fixing the struct-union + `None` local bind (the doc for
that fix is deleted; the code is `emit_infra._struct_union_str` and
`emit_calls`' `_ret_boxed_word_funcs` guard). This is the remaining gap in the
same area: the word is rendered, but with REPR semantics where CPython's `str()`
consults the receiver's own `__str__`.

## Repro

```python
from dataclasses import dataclass

@dataclass
class A:
    n: int
    def __str__(self):
        return 'A-str:' + str(self.n)

@dataclass
class B:
    m: int
    def __str__(self):
        return 'B-str:' + str(self.m)

def pick(kind):
    if kind == 0:
        return A(1)
    return B(2)

def main():
    r = pick(0)
    print(str(r))
    print(r)
    print(repr(r))

main()
```

CPython:

```
A-str:1
A-str:1
A(n=1)
```

Compiled (this tree + the local-bind fix):

```
A(n=1)
A(n=1)
A(n=1)
```

`repr(r)` is right; `str(r)` and `print(r)` print the reflected field dump
instead of `__str__`. Before the bind fix they printed the struct pointer's
ADDRESS (worse, and obviously wrong), so this is not a regression -- it is a
wrong-but-plausible answer that the fix exposed.

## Cause (measured from the generated C)

`emit_infra._struct_union_str` decides at run time between
`mojo_repr_boxed` (a box, str semantics) and `_mojo_dispatch_repr_owned` (a raw
pointer, this compile's type-tag dispatch). The tag dispatch is REPR-only: its
cases call `_mojo_repr_<S>`, and the generated `__mojo_register_struct_repr`
hook (`_mojo_try_repr_struct` -> `_mojo_dispatch_repr`) exists for repr. There is
no str-semantics twin, so nothing can consult `__str__` for a type the compile
only knows at run time. The STATIC struct route does not have this gap: it runs
`struct_repr_owned_call(gen, S, ..., ('__str__', '__repr__'))`, which is why
`str(A(1))` on a typed local is right.

## Next step

Give the runtime dispatch a str() twin, in the same place and by the same
mechanism as the repr hook, and have `_struct_union_str` use it:

1. `module_gen`: emit `_mojo_dispatch_str(void *obj)` next to
   `_mojo_dispatch_repr` (same cluster part, added to `REPR_CLUSTER_NAMES` /
   `REPR_CLUSTER_DECLS` so the reachability gate and the forward declarations
   stay in step), with the same box prologue (`mojo_repr_boxed`) and tag cases
   that call a per-struct `_mojo_str_<S>` shim: the `__str__` method when the
   struct defines one (`_struct_method_csym(S, '__str__', '')`, checked with
   `gimple_ctypes.TypeLattice.is_cstr(func_return_types[...])`), else the
   existing repr dump. Register it with a second hook table in the runtime
   (`mojo_register_struct_str`, mirroring `mojo_register_struct_repr`) so a
   word can be answered by the module that OWNS the type.
2. `emit_infra._struct_union_str`: the non-box arm calls
   `_mojo_dispatch_str` instead of `_mojo_dispatch_repr_owned`.
3. Pin it with a compiled-vs-CPython case: the repro above in both the plain-
   function and the method form (`self.pick(k)`), next to
   `test_struct_union_with_a_none_arm_bound_locally_matches_cpython`.

Alternative (smaller, if the hook table is judged too much surface): leave
`str()` on the repr dump and say so in `_struct_union_str`'s docstring as a
known limitation -- but then a struct-union word's `str` is a plausible wrong
answer with nothing marking it, which is the shape this project's bug policy
exists to avoid.

`## Done when`: the repro prints `A-str:1` / `A-str:1` / `A(n=1)` for both the
function and the method form, and the pinning case runs in
`test_gimple_runner.py`.
