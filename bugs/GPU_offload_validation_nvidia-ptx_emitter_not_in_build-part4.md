# GPU offload validation NVIDIA PTX part 4: make the end-to-end CUDA acceptance runnable, and pin the host side on a machine without a GPU

## Goal

The parent doc's "Done when" is a `--gpu-target nvidia` build of a Float32
kernel with a buffer and a scalar that launches on a CUDA machine and writes
the expected output. Nothing runs that today: there is no end-to-end test, and
"Acceptance has not run" is the doc's own third open item. This part supplies
the test, split so that the part this machine CAN check is not skipped:

1. **Everywhere (this Mac included).** Generate the C for the nvidia target
   in-process and assert the embedded device sidecar is complete and agrees
   with the host launcher: exactly one `.entry <kernel>` for the kernel, its
   `.entry` parameter list is the host marshalling order (buffers first, then
   scalars, declaration order) with the declared PTX types, no index variable
   among the parameters, and the `_mg_run("<kernel>", <n_bufs>, ...,
   <n_scalars>, ...)` call that dispatches it carries the matching counts.
2. **On a CUDA machine only.** Complete the build and run the program, and
   assert the written-back buffer plus `_mojo_gpu_dispatch_count() > 0`, so a
   silent CPU fallback cannot pass. Without a toolkit and a device, skip this
   half with a reason that names what was missing.

## Measured (2026-12-10, this worktree)

* No CUDA toolkit here: `python3 tools/memslot.py --gb 8 --label nvbuild --
  python3 fire.py build --gpu-target nvidia -o out prog.mojo` reaches the C
  compile and stops with `runtime/fire_cuda.c:11:10: fatal error: cuda.h: No
  such file or directory` and the tree's own "install the development package
  (cuda-toolkit)" note, exit 1. The generated C exists before that point, so
  half 1 is available on this machine.
* The C is obtainable in-process the way `test_gpu_offload_validation_nvidia_part5.py`
  already does it: `gimple_codegen.compile_to_gimple(src, do_imports=True,
  filename=..., auto_gpu=False, gpu_target='nvidia')`.
* The PTX is embedded by `device_glue_nvidia.c_string_literal`, which chunks
  the text at 72 characters into ADJACENT C string literals. The `.entry`
  parameter list therefore spans literals in the generated C; concatenate the
  literals (or join the relevant source lines) before matching, or the regex
  stops at a literal boundary. Measured: the joined text for the probe is
  `.entry vec_add(.param .u64 in0, .param .u64 in1, .param .u64 output,
  .param .b32 len)`.

## Acceptance

* Half 1 passes on this machine: one `.entry vec_add(`, the parameter list
  `in0, in1, output, len` in that order with `.param .u64` / `.param .b32`,
  no `__gid`/`__bid`/`__lid`/`__grid`/`__block` parameter, no `.param` state
  space, and `_mg_run("vec_add", 3, ..., 1, ...)`.
* Half 2 is skipped, with the reason printed, only when the nvidia toolkit
  headers or a device are absent; it is not silently passed.
* When half 2 does run, the program's output is exactly the reference result
  (three floats added element-wise), the exit code is 0, and
  `_mojo_gpu_dispatch_count()` is greater than zero.
* The test is cheap on a machine without a GPU (one in-process C generation,
  no compiler binary, no link) and bounded on one with a GPU (one
  `fire.py build` under `tools/memslot.py --gb 8` and one run).

## Done when

A new file `test_gpu_offload_validation_nvidia_ptx_endtoend.py`, run with:

    python3 tools/memslot.py --gb 8 --label nvidia-ptx-e2e -- python3 test_gpu_offload_validation_nvidia_ptx_endtoend.py

It builds the probe above with `compile_to_gimple` (in-process, via a
`tools/memslot.py`-wrapped subprocess like part5's `GENERATE` helper), asserts
the sidecar/launcher agreement described under Acceptance, and gates half 2 on
the toolkit (`cuda.h` on the include path or `nvcc`/`ptxas` present) and a
visible device (`nvidia-smi` succeeds); when either is missing it reports the
skip with both facts named and does not fail. On a CUDA machine the second
half builds and runs the probe and asserts the output and the dispatch count.

Add the file to `tools/suite.py`'s `UNREGISTERED` with
`_STANDALONE_TEST_REASON` (a per-part pin, run directly); do not register a
job.
