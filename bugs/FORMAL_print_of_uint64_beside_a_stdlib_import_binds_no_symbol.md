# FORMAL: `print` of a `UInt64` beside a stdlib import binds a symbol nothing provides

## Status 2026-12-28: open

    from std.hashlib._fnv1a import Fnv1a

    def show(w: UInt64):
        print(w >> 32)

    def main():
        var h = Fnv1a()
        show(h.finish())

`fire.py build --formal --no-prove` refuses: the image would bind
`print_2_Ts_24__x0028UInt64_x002C_x0029`, which nothing provides. Without the
import (`show(5)`) it builds. The call to the builtin `print` is being
rewritten to an instantiation of an imported `print` template.

## Next step

Find which module of the closure declares the `print[*Ts]` that
`formal/imports.py` demands, and either publish the instantiation or keep the
builtin's lowering for a call the builtin already handles.
