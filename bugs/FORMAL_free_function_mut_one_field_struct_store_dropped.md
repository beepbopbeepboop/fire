# FORMAL: a free function's `mut` parameter of a one-field struct drops the store

## Status 2026-12-28: open (silent wrong answer)

    struct H:
        var _value: UInt64
        def __init__(out self):
            self._value = 1
        def m(mut self, v: Int):
            self._value += 100

    def bump(mut self: H, v: Int):
        self._value += 40

    def bump2(mut h: H):
        h._value += 7

    def main():
        var h = H()
        h.m(0)
        print(h._value)
        bump(h, 0)
        print(h._value)
        bump2(h)
        print(h._value)

`fire.py build --formal --no-prove` (arm64) builds and prints 101, 101, 101;
the answer is 101, 141, 148. The write-back for a one-field receiver
(`formal/model/structs.py::one_field_mutating_methods`) is keyed on
`method_owners`, so only a METHOD gets it.

## Next step

Key the write-back on "a `mut` parameter whose declared type is a one-field
struct" rather than on method ownership, or refuse such a parameter until it is.
The existential-method clones (`formal/monomorph.py::
instantiate_existential_method`) are free functions and have the same exposure.
