# A dyn word receiver dispatches a container method by NAME: `.add()` on a class aborts

Found 2026-12-10 while fixing the imported-class constructor abort for
`bugs/mid/GIR_type_solver.md` (S3 erased methods). That fix removed the abort for a
module global bound to a constructor (`q = a.Queue()`, now a typed `Queue *`).
This is the independent, still-open half: a receiver whose type is genuinely
`dyn` -- a join of two different class pointers -- so no constructor types it.

## What I ran

`.tmp/dynadd/main.py` (reproduce: `python3 fire.py build -o prog main.py`, then
`./prog`):

```python
class Box:
    def __init__(self):
        self.v = 1
    def add(self, x):
        print("Box.add")
        print(x)

class Bag:
    def __init__(self):
        self.v = 2

def pick(flag):
    if flag:
        return Box()
    return Bag()

def main():
    x = pick(True)
    x.add("z")

main()
```

`python3 main.py` prints `Box.add` / `z` and exits 0.

## What I saw

The build succeeds; the binary aborts with exit 134 before printing anything:

```
0   libsystem_kernel.dylib              0x... __pthread_kill + 8
...
5   libsystem_malloc.dylib              ___BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED + 76
6   libmojostdlib.arm64.dylib           mojo_set_add_str + 252
7   prog                                _gimple_main + 132
8   prog                                _toplevel + 52
```

`python3 fire.py --dump` is not the form to look at (the single-unit dump leaves
`pick` as a module-marker call). The linked C (`gimple_codegen.compile_linked`,
no gcc needed) shows it at the call site:

```c
_t4 = pick_9f63a2 (_t3);
x = _t4;
_t6 = x;
_t5 = _t6;
_t8 = mojo_box_word (_t5);
_t9 = (int64_t)_t8;
_t7 = (MojoSet *)_t9;
_t10 = _slit_10002;              /* "z" */
mojo_set_add_str (_t7, _t10);
```

## Root cause

`emit_methods._lower_method_call` (the "Opaque int -> coerce to appropriate
container type FIRST" block, the `method in (... 'add', 'discard' ...)` list)
turns an `int64_t` receiver whose method NAME is a container method into that
container: `add`/`discard` -> `MojoSet *`, `append`/`extend` -> `MojoList *`,
`keys`/`get`/... -> `MojoDict *`. That is right for a receiver that is an
untyped builtin container (a boxed list element, a `d[k]` read, a generic
result). It is wrong for a receiver that may be a STRUCT POINTER: `x` here is
`dyn` exactly because `pick` may return either class, and the name `add` is no
evidence that the word is a set. The block runs before
`_lmc_scalar_receiver`'s run-time `.py` dyn-word dispatch
(`_mojo_dispatch_getattr` + `mojo_maybe_bound_call_N`), so that correct path is
never reached.

The same block is what the imported-class abort hit in
`bugs/mid/GIR_type_solver.md`'s round-3 entry: there `q` was wrongly typed
`int64_t`; here `x` is legitimately `int64_t` (`dyn`).

## What I expected

`Box.add` then `z`, exit 0 (the runtime's struct tag is registered and
`_mojo_dispatch_getattr` would find `Box_add`).

## Next step

For an `int64_t` receiver that `dyn`-flow evidence says may hold a struct
pointer (`gen._word_is_dyn(ov)`, `gen._is_dyn_word(node, ov)`, or the
`_word_may_be_box`/`_dyn_word_locals` tables the other dispatch sites already
consult), do not coerce by method name: take the same run-time
`_mojo_dispatch_getattr` + `mojo_maybe_bound_call_N` path
`_lmc_scalar_receiver` already has for `.py` sources, and only answer a
container when the word is known not to be an object (or after the runtime tag
table says so). Unlike the module-marker case, a word that is neither an object
nor a container must then raise exactly what CPython raises
(`AttributeError: 'X' object has no attribute 'add'`), which is the existing
arm's behaviour. The corpus question is which rows rely on the name-based
coercion for a truly untyped builtin; `test_import_class_name_collision.py`'s
`module_attr_global` case and this probe are the two ends to keep green in one
test.

Not measured here: how many corpus/stdlib sites reach the name-based coercion
with a dyn word that is really a container (those would need the runtime kind,
not the name, to keep working).
