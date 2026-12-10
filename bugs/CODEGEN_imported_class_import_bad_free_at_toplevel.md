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

## Next step

Read the generated C for `a.py`'s module-level code when the class is imported (`fire.py build` with the
dump flag for the `.ci`/`.c` of `a`), find which emitter produces `mojo_set_add_str` in `_toplevel` (likely a
class-body or default-argument set/dict literal being hoisted into the importer's `_toplevel`), and fix the
emitter so the import's module initialisation is emitted in the definer's unit. Quick test: a `test_import_*`
case with this two-file shape added next to the existing import tests.
