# FORMAL ELF: an executable's dependency list is dropped when it has no externs

Found 2026-12-11 while writing `test_formal_elf_needed_roundtrip.py` (the ELF
`DT_NEEDED` round-trip, FORMAL ELF part 1).

## What I ran

    python3 -c "from formal import elf; \
      img = elf.build_elf(b'\xc3', deps=['libmojostdlib.so']); \
      print(elf.elf_needed(['libmojostdlib.so'], False), elf.dt_needed_names(img))"

## What I saw

    ['libmojostdlib.so'] []

`elf_needed(deps, False)` says the image needs `libmojostdlib.so`, and the file
carries no `DT_NEEDED` for it.

## Why

`formal/elf.py::build_elf` computes `needed` from `deps` and sizes the layout
from it, but writes `.dynamic` only when there are externs:

    dynamic_data = (_dynamic_for(...) if external_syms else b"")

So an executable with a dependency and no extern to bind through it carries
its link-line library nowhere in the file. The writer and `elf_needed` disagree.

## Expected

Either the dependency is written as a `DT_NEEDED` (the image's `.dynamic` must
then exist with no externs, which needs `PT_DYNAMIC` plus the tables it
points at), or `build_elf` refuses `deps` without externs and `formal/build.py`
stops passing them. Pick the one that matches the loader's view of a
dependency that binds nothing; decide before changing the code.

## Next step

Decide the policy above, then make `dt_needed_names(build_elf(code, deps=D))`
equal `elf_needed(D, False)` in `test_formal_elf_needed_roundtrip.py`
(`test_no_externs_...` is the case to add for `build_elf`; the dylib path already
passes). Callers: `formal/build.py` ~L1667 (`elf.elf_needed(elf_deps, bool(external_syms))`).
