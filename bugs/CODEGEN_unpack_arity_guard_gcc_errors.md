# Stage-2 gcc: "expected expression before '('" from the unpack arity guard

Status 2026-12-02. HEAD (c03edcc39) cannot build `stage2/mojo`: gcc -fgimple on
`stage1/fire.ci` reports 95 errors, none in the code this doc is about, and the
same 95 appear with the tuple-slot fix reverted, so they are not caused by it.

## Evidence

- `fire.py --dump-full fire.py` (run from `stage1/`) exits 0 with no `# ERROR` lines.
- gcc errors: `fire_compiler.py:4260:28: error: expected expression before '(' token`
  at `is_gen, yield_ids = _detect_generator(body)`, plus `fire_compiler.py:4274:1:
  invalid argument to gimple call`. Similar at `fire_compiler.py` 5319, 5555, 5612, and
  in `mojo/middle/comptime_fn.py`, `myinterpreter.py`, `infra_infer.py`, `elaborate.py`.
- The generated `.ci` for `GenexpDesugarer.desugar` now has a guard that the baseline
  `f602ea9` build did not:

      _t232 = fire_compiler__detect_generator_815e8f (body);
      _t233 = mojo_list_len (_t232);
      _t234 = (int64_t)2;
      _t235 = _t233 == _t234;
      if (_t235) goto bb_80; else goto bb_81;
      bb_81:
      mojo_raise_unpack_error ((int64_t)2, _t233, (int64_t)0);

  GCC prints `<<< error >>>` for the erroneous `_t232` and the call; the `.ci` text has no
  error marker. The guard comes from `_unpack_len_guard` (`emit_stmts.py`), called from the
  single-iterable unpack path. The commit that added it is not yet identified.

## Next step

1. `git log -S_unpack_len_guard` to find the introducing commit; confirm by building its
   parent with `stage1` + gcc, as above.
2. Find why a call result unpacked into two names gets an erroneous callee in gcc. Compare
   the `.ci` text with the `f602ea9` one (`fire_compiler.py` lines 4260, 5319).
3. Test: `bootstrap-stage2-dumps` reaches exit 0 on `myinterpreter.py`.
