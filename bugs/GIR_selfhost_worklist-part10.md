# GIR self-host worklist part 10: mojoc segfaults in gen_module_impl, depending on cwd

Split from `GIR_selfhost_worklist` (hard). The self-hosted `mojoc` intermittently segfaults inside
`gen_module_impl` on trivial programs, and always when the program sits in the binary's working
directory. Nothing in the worklist says which path is cwd-sensitive.

## Goal

Turn the cwd-dependent crash into a deterministic reproduction and fix the cause it names.

## Acceptance

- A trivial program run with the binary's cwd set to the program's own directory exits 0 every time
  (ten consecutive runs), the same as from any other directory.
- The doc records the lldb backtrace of one crashing run (ASLR left on, per the probe recipe), with
  the frame in `gen_module_impl` that reads the cwd-relative path or the uninitialised value.

## Done when

New test `test_gir_selfhost_worklist_part10.py` (added by this part). It writes a one-line program
into a directory under `.tmp/`, runs the binary in `SELFHOST_OUT` from inside that directory ten
times, and asserts every run exits 0 with the same output. It fails when `SELFHOST_OUT` is unset.
Run under `tools/memcap.py --limit-gb 8`.

## Notes

- Measure first: does the crash need the cwd to contain the program, or only a file named like a
  module? A cwd-relative module lookup that finds a file in cwd is the likeliest cause; check it.
- The intermittent part is the hard half. If ten runs cannot be made to fail deterministically,
  make the reproduction deterministic first (fixed input, fixed cwd) and record the rate.
