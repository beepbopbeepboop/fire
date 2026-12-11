SPLIT: GIR_selfhost_worklist-part1, GIR_selfhost_worklist-part2, GIR_selfhost_worklist-part3, GIR_selfhost_worklist-part4, GIR_selfhost_worklist-part5, GIR_selfhost_worklist-part6, GIR_selfhost_worklist-part7, GIR_selfhost_worklist-part8, GIR_selfhost_worklist-part9, GIR_selfhost_worklist-part10

# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it, delete the line. Delete this file when empty.
Context: `GIR_selfhost_compiled_output_diverges.md`. Harness: `/tmp/gcdev/prog/cmp_one.sh`
(MOJOC=binary), corpus `tools/pydiff_corpus`, 293 programs.
Measured with mojoc31: 184 SAME, 106 DIFF, 3 crash (mojoc21 was 67/81/145).

Open crashes:
- containers/34 segfault (`mojo_set_sorted(NULL)` in typed except; descendant-list fix landed in source, still crashes: re-trace on mojoc31).
- funcs/28 `object is not subscriptable`: `arg_pairs: list` annotation landed, still crashes; next suspect the one-pair path in `lower_call_args`.
- params/41: refused by the Python reference too (mutable kw-only default on a generator); not a self-host bug, needs the `_mojo_dflt_` cell design in /tmp/gcdev/patches/c4.md.

Open, untraced (agent notes in /tmp/gcdev/patches/*.md):
- repr of containers holding None/bool use the generic `_mojo_repr_list` instead of `mojo_repr_list_kinds` (`_RuntimeKinded` list-subclass tag lost compiled): strings/17, strings/19, strings/20.
- `repr("\x00")` prints `''` (a `'\x00'` literal compiles to an empty C string): strings/18.
- `!a` conversion dropped on a literal f-string: strings/10.
- keyword-argument packing for bare-statement calls: funcs/26; `*extra` slot padded with 0: params/30.
- untyped `acc` parameter gets int64_t: funcs/32, params/21.
- mojoc intermittently segfaults in gen_module_impl on trivial programs, and always when the program sits in the binary's cwd.
