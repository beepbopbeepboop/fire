# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it, delete the line. Delete this file when empty.
Context: `GIR_selfhost_compiled_output_diverges.md`. Harness: `/tmp/gcdev/prog/cmp_one.sh`
(MOJOC=binary), corpus `tools/pydiff_corpus`, 293 programs.
Measured with mojoc24: 170 SAME, 110 DIFF, 13 crash (mojoc21 was 67/81/145).

Fixed in source, awaiting a rebuild to confirm (mojoc25):
- 110 DIFF, mostly module-level `NAME = <literal>` lowered as `TODO unknown expr NoneType`: ast_rewriter.try_rewrite now returns the term itself (`is None` never matched the erased None).
- 3 segfault in typed `except` (`sorted(set)` of an empty set): emit_stmts descendant list.
- 7 `tsolve: no fixpoint` (list-typed vars in a cycle): `sty.same_key` text compare instead of pointer compare.
- `d.pop(k)` RuntimeError (containers/21): `_dflt_given` flag in emit_methods.
- `object is not subscriptable` (funcs/28): `arg_pairs: list` annotation in emit_calls.

Open, untraced (agent notes in /tmp/gcdev/patches/*.md):
- repr of containers holding None/bool use the generic `_mojo_repr_list` instead of `mojo_repr_list_kinds` (`_RuntimeKinded` list-subclass tag lost compiled): strings/17, strings/19, strings/20.
- `repr("\x00")` prints `''` (a `'\x00'` literal compiles to an empty C string): strings/18.
- `!a` conversion dropped on a literal f-string: strings/10.
- keyword-argument packing for bare-statement calls: funcs/26; `*extra` slot padded with 0: params/30.
- untyped `acc` parameter gets int64_t: funcs/32, params/21.
- mojoc intermittently segfaults in gen_module_impl on trivial programs, and always when the program sits in the binary's cwd.
