# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it with the smallest program, delete the line.
Delete this file when it is empty. Context: `GIR_selfhost_compiled_output_diverges.md`.
Measured with mojoc21 (post-merge binary), 293 corpus programs: 67 SAME, 81 DIFF, 109+36 crash.
Harness: `/tmp/gcdev/prog/cmp_one.sh` (MOJOC=binary), corpus `tools/pydiff_corpus`.

- [fixed in source, unverified] 103 crash `TypeError '<=' int and set`: `_dup_defs.get(name, ())` in `gen_module_impl` (module_gen.py).
- [fixed in source, unverified] 36 segfault in `Solver.cast`: `fs.cast_ty is not None` always true self-hosted, so every 1-arg call became a cast term (summarize.py/summary.py: `is_cast` flag).
- 4 crash `tsolve: no fixpoint`: classes/17, containers/07, containers/15, flow/39.
- 1 crash `d.pop(key, default) ... dict whose values are i...`: containers/21_dict_del_pop.
- 1 crash `object is not subscriptable`: funcs/28_star_double_star_unpack.
- 81 DIFF: not yet classified (classify after the two fixes above are verified; mojoc14-era DIFFs are stale).
