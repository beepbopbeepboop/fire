SPLIT: FORMAL_elf_runtime_not_built-part1, FORMAL_elf_runtime_not_built-part2, FORMAL_elf_runtime_not_built-part3, FORMAL_elf_runtime_not_built-part4
# FORMAL: no ELF build of `runtime/`, so every `mojo_*` word-shaped call is unprovided on ELF

## Goal

`fmt="elf"` formal builds cannot link: `formal/build.py::runtime_library`
returns `None` for any `fmt != "macho"`, so no runtime object is ever produced
for ELF, and the bind audit refuses the image.

## Symptom (measured 2026-12-09, PEP 750 t-string work)

`fmt="elf"` builds of a program that calls any runtime helper refuse at the bind
audit with the runtime symbols dangling. The t-string constructors
`mojo_template_new` / `mojo_interpolation_new` are one instance; the printf
helpers are another. The refusal is the honest direction, but it means every ELF
build with a runtime call is unbuildable, not only t-strings.

## Expected

An ELF build of `runtime/` (the same `fire_runtime_*.c` sources the Mach-O path
compiles) producing objects for the ELF link line, so the bind audit can bind the
runtime symbols.

## Why this is hard-class

This is a container program, not a patch: a cross-compiling ELF toolchain for the
runtime, its own link line, and its own audit. It needs a decision on how the
ELF runtime is built (container image versus host cross toolchain) before the
work can be split into easy parts.

## Next step

Decide the toolchain (container image or host cross compiler for the runtime
sources), then split into parts that each add one runtime object to the ELF link
line, with a bind-audit test per part.

Named by: `bugs/hard/FORMAL_PEP750_tstring_proof_model.md` (round five, item 3).
