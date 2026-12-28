# FORMAL: a bare builtin call beside a star import is not narrowed to the file's imports

## Status 2026-12-28: open

The explicit-import form of this bug is fixed: a bare `print(x)` no longer
demands a template of a module the file never imports
(`test_formal_imports.py`, "a bare builtin print beside a stdlib import is the
builtin"; mechanism in `formal/monomorph.py::_ConsumerFacts.imported_bare_names`).

That accessor returns `None` for any file with a wildcard import
(`from m import *`), and `formal/imports.py::_instantiation_demands_with_provenance`
then leaves every bare-call reader unrestricted for that file. So the star
form of the same program is still exposed to the original shape, and it is
not known whether it still refuses.

## What was run

    from std.hashlib._fnv1a import *

    def show(w: UInt64):
        print(w >> 32)

    def main():
        var h = Fnv1a()
        show(h.finish())

`python3 fire.py build --formal --no-prove` under `tools/memslot.py --gb 8`:
the child was killed by the CPU limit (exit -24, SIGXCPU) after about ten
minutes, with no verdict printed. So this probe measured the star-import build
cost, not the `print` question, and the star form is UNVERIFIED either way.

## Expected

Builds, and the image prints `3421674724` (the same output as the explicit
form, `0xCBF29CE484222325 >> 32`).

## Next step

1. Measure the star-form build alone to see whether the `print` refusal
   reproduces, or whether it is only slow. Separate the two: a build that hits
   the CPU budget says nothing about the bare-call question.
2. If the refusal reproduces, replace the `None` in `imported_bare_names` with
   the wildcard's visible names: resolve the star-imported module to its path
   with the resolver `imported_modules` uses, and take the names that module's
   re-export closure declares (`template_closure`'s templates plus its
   top-level definitions) as the visible set. Do not keep `None`; it is the
   unrestricted fallback this doc is about.
3. Add the star form as a second case beside
   `test_a_bare_builtin_print_beside_a_stdlib_import_is_the_builtin` in
   `test_formal_imports.py`, with the same CPython oracle.

## Done when

`test_formal_imports.py`'s bare-builtin-print test, extended with the star
form, passes, and this doc is deleted in that commit.
