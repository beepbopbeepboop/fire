# FORMAL: a struct's `__del__` is never run

On the formal path (`fire.py build --formal`) nothing calls `__del__`, in Mojo
or in Python code, on either architecture. The build says nothing and the
program exits 0 with the destructor's effects missing.

    struct D:
        var a: Int
        def __init__(out self, a: Int):
            self.a = a
        def __del__(deinit self):
            print(9)

    def main():
        var d = D(3)
        print(d.a)

prints `3`; Mojo prints `3` and `9`. The Python form (`class D` with
`def __del__(self): print("del")`) prints `3` where CPython prints `3` and
`del`.

Refusing a struct that declares `__del__` is not the answer: most of std's
owning types declare one, and a program whose destructor only frees memory is
right without it.

## What a fix needs

- Mojo ends a value after its last use, CPython when the last reference goes.
  The call has to be placed by a liveness pass over the function's holders
  (`_frame_receivers` in `formal/build.py` knows which names hold a frame) and
  skipped for a value that was moved (`^`), returned or stored.
- An imported struct's `__del__` can be left out of its library
  (`formal/uncompiled.py`). The implicit call must then be refused like any
  other use, and that would refuse programs that build today, so the lowering
  needs those destructors compiled first.
- Tests: the two programs above, an early `return`, a loop that rebinds the
  name, a moved value.
