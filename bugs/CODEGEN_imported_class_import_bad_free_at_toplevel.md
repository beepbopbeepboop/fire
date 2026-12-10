# Importing a module that defines a class: the program aborts in `_toplevel` (bad free)

Found 2026-12-10 while probing the S3 erased-method work (bugs/GIR_type_solver.md).

## What I ran

`.tmp/xm2/` (reproduce: copy the two files, then `python3 fire.py build -o prog main.py`, run `./prog`):

`a.py`:
```
class Queue:
    def __init__(self):
        self.items = []
    def add(self, x):
        self.items.append(x)
    def dequeue(self):
        if not self.items:
            return "<empty>"
        return self.items.pop(0)
```

`main.py`:
```
import a
q = a.Queue()
q.add("a")
q.add("b")
print(q.dequeue())
print(q.dequeue())
print(q.dequeue())
```

## What I saw

The build succeeds (`export table: 2258 of 2259 ... declared with no definition in this dylib: py_tokenize`
is printed, which is the existing stdlib-dylib notice). The binary aborts with no stdout:

```
BACKTRACE signal=6 ...
5 libsystem_malloc.dylib ___BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED
6 libmojostdlib.arm64.dylib mojo_set_add_str
7 prog _toplevel
exit 134
```

The same program with `Queue` defined in `main.py` itself (no import) builds and prints `a`, `b`, `<empty>`,
which matches `python3 main.py`. So the fault is in the imported-class path, not in the class body.

The `_toplevel` frame is the entry of the program, so a `mojo_set_add_str` call is being emitted there for
something that is not a set in the source. The `a.py` module has no set literal.

## What I expected

Output identical to `python3 main.py`: `a`, `b`, `<empty>`, exit 0.

## Not the cause

Not the erased-return change: this branch had no method adoption in effect (`ledger` summary `adopted=0`),
and the crash is with a `str` item list as well as a mixed one.

## Status (2026-12-10, root cause localized; not yet fixed)

The `mojo_set_add_str` in `_toplevel` is not a set literal being hoisted. It is the method NAME `add`:

- Probe `.tmp/probe2` (same as above with `add` renamed to `push`) builds and prints `a`, `2`, `<empty>`,
  exit 0, which matches `python3 main.py`. So the abort is specific to a method named `add` on an imported
  class instance.
- `fire.py --dump main.py` (single-unit form) shows the cause. `q = a.Queue()` lowers to an `int64_t`
  (`_t5 = _t4`, the module-marker word), and `q.add("a")` then reaches the int-word receiver arm of
  `emit_methods._lmc_scalar_receiver`: `method in ('add', 'discard')` coerces the receiver to `MojoSet *`
  (emit_methods.py ~6745-6748) and emits `mojo_set_add_str` on it. The rename works only because `push` is
  not in that method list and falls through to the dynamic `_mojo_dispatch_getattr` path.
- So the defect is the TYPE of `a.Queue()`: an imported class constructor reached through a module attribute
  is typed as a scalar word, not as `Queue *`. Any name in that int-word method list (`add`, `get`, `append`,
  `pop`, `copy`, `count`, ...) on such a receiver is then misdispatched to a container.

Next step (not started): (1) in the BUILD path (not `--dump`), read the C that `a.Queue()` lowers to and find
where its return ctype is decided (the module-attribute call, `resolve_module_attr_ref` / the marker fallback in
`emit_methods`); the fix is to type a constructor of a compiled local class as its struct pointer, from the
definer's `StructDef`. (2) Quick test: a `test_import_*` case with `class Queue` in `a.py` and `q.add("a")` in
`main.py`, expecting output equal to python's. Before the fix it aborts with exit 134.

Also still to check: whether the int-word dispatch list in `_lmc_scalar_receiver` should coerce a word receiver
to a container at all when the receiver is a known struct pointer's word (a second, independent defect).
