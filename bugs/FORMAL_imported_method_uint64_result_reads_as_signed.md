# FORMAL: a `UInt64` returned by an imported method is read as signed

## Status 2026-12-28: open (silent wrong answer)

    from std.hashlib._fnv1a import Fnv1a

    def main():
        var h = Fnv1a()
        print(h.finish())
        print(h.finish() >> 32)

`fire.py build --formal --no-prove` (arm64) prints -3750763034362895579 and
-873292572; the answers are 14695981039346656037 and 3421674724. The same
reads over a function or method of the SAME unit are right, so the declared
return type is not carried across the module boundary.
