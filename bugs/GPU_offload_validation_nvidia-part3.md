# GPU offload validation NVIDIA part 3: `--target-accelerator` / `--emit` Modular CLI spellings

## Goal

`fire.py build --target-accelerator nvidia:sm_90a [--emit asm] <file>.mojo`
(and the `--target-accelerator=<value>` form) is recognised and routed to
the existing NVIDIA codegen path (`--gpu-target nvidia`), instead of being
treated as an input filename or silently swallowed. Unknown accelerator
or emit values are diagnosed by name with exit 2.

Parent: `bugs/hard/GPU_offload_validation_nvidia.md`. The NVIDIA/PTX
backend itself already exists behind `--gpu-target nvidia`
(`fire.py:299` `_extract_gpu_target`; `module_gen.py:16576` selects
`device_glue_nvidia` when the target is `nvidia`) — this part is only the
Modular flag spellings on top of it. Parts 4 and 5 test through the
existing `--gpu-target nvidia` spelling and do not depend on this part.

## Measured today (2026-12-09, this tree)

- Flag before the input file:
  `python3 tools/memslot.py --gb 8 --label probe-target-accel -- python3 fire.py build --target-accelerator nvidia:sm_90a -o <out> hello.mojo`
  -> `Error reading --target-accelerator: [Errno 2] No such file or
  directory`, exit 1, no binary. (`--sanitize address` and `--emit asm`
  fail identically — first unknown flag is taken as the input file.)
- Flag after the input file is worse: `fire.py build hello.mojo
  --target-accelerator nvidia:sm_90a -o <out>` builds and exits 0, and
  `fire.py run hello.mojo --target-accelerator nvidia:sm_90a` prints the
  program's output and exits 0 — the flag is silently consumed as program
  argv, so a cross-compile request quietly produces a host run.
- `doc/mojo-tools-and-faq.md:174-176` documents the Modular spellings
  this tree does not accept: `--target-accelerator=sm_90`,
  `--target-accelerator=nvidia:sm_90`,
  `--target-accelerator=amdgpu:gfx942`.

## Scope

- `fire.py` main flag extraction (around lines 1479–1489, where
  `_extract_codegen_flags`, `_extract_gpu_flags`, `_extract_gpu_target`
  already run in sequence): teach `_extract_gpu_target` (line 299) or a
  sibling extractor to also consume `--target-accelerator <v>` /
  `--target-accelerator=<v>`, mapping `nvidia:sm_<n>[a-z]*` (and bare
  `sm_<n>` forms if accepted) onto `gpu_target="nvidia"`, wherever the
  flag appears relative to the input file. `gfx*`/`amdgpu:` values and
  malformed values exit 2 naming the value — never silently metal.
- `--emit <kind>` / `--emit=<kind>`: accept `asm` and route it with the
  NVIDIA target (PTX text from the existing device sidecar emitted to
  stdout, e.g. reusing the `--dump` output path at `fire.py:1715`);
  any other kind exits 2 naming it. `--emit asm` must not run the
  program or pretend a host binary was the requested output.
- Keep `--gpu-target` behaviour unchanged (last occurrence wins across
  both spellings), and keep program argv after `--` untouched.

## Out of scope

- AMDGPU codegen, `--target-triple`, PTX correctness of any particular
  kernel (parts 4–5), and writing asm to a file instead of stdout.

## Acceptance

- `fire.py build --target-accelerator nvidia:sm_90a hello.mojo` (hello
  prints `hi`) builds and the binary prints `hi`; the flag is not treated
  as a filename in either position relative to the input.
- `fire.py build --target-accelerator nvidia:sm_90a --emit asm kern.mojo`
  for a kernel program exits 0 with PTX containing `.entry` for the
  kernel on stdout, and does not execute the program.
- `--target-accelerator amdgpu:gfx942` and `--emit llvm` each exit 2
  with a diagnostic naming the offending value; no binary is produced.
- `fire.py run hello.mojo --target-accelerator nvidia:sm_90a` no longer
  silently succeeds as a plain host run (it is either diagnosed or routed
  as the build form is — pin whichever behaviour is chosen in the test).

## Done when

`python3 test_gpu_offload_validation_nvidia_part3.py` exits 0. The test
(new, next to `test_gpu_offload_validation_part3c.py`) wraps builds in
`tools/memslot.py --gb 8`, pins the four acceptance bullets, and cleans
up its binaries.
