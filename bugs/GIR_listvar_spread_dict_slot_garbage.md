# GIR list-variable spread of a dict slot prints garbage (evidence/emission disagree on the unknown-arity arm)

Found while reviewing the landing of `066b97719` ("a * spread's slots feed the
call-site container evidence like written arguments"), the fix for
`bugs/GIR_selfhost_worklist-part2-part3-part2.md` (deleted by that landing;
its tuple shapes are fixed and pinned by `test_gir_tuple_spread_dict_slot.py`).

## Symptom

    def f(a, b):
        print(a, b)

    def h():
        t = [{"k": 1}, 3]
        return f(*t)

    print(h())

CPython prints `{'k': 1} 3`. The compiled (gimple) path does not:

- On the landing branch (HEAD `23890becf`): WRONG -- the callee, now
  specialized to a `MojoDict *` parameter by the new spread evidence, prints
  a garbage dict read out of a non-dict word, twice-measured (values vary
  per run, the shape does not):

      got  (compiled): "{'0,�': 3, '0,�': 3} 0\nNone\n"
      got  (compiled): "{'0�?\\x05\\x01': 3, '0�?\\x05\\x01': 3} 0\nNone\n"
      want (CPython):  "{'k': 1} 3\nNone\n"

- On the pre-fix base (`1d8b7d091`, only `mojo/backend_gimple/module_gen.py`
  swapped back): WRONG differently -- `4307823456 3`, the dict's address in
  the `int64_t` box. So this shape was already broken; the landing changed
  its failure mode from a readable address to garbage output.

Measured with `tools/pydiff.py`'s `run_child` under
`python3 tools/memslot.py --gb 8 --label t --` (2026-12-11, this worktree).

## Root-cause hypothesis (to be measured, not assumed)

`_spread_slot_nodes` (`mojo/backend_gimple/module_gen.py`, landed by
`066b97719`) resolves a spread NAME through its single literal binder and
accepts both `TupleExpr` and `ListExpr` binders, feeding the element nodes
as per-parameter evidence. That matches EMISSION for a tuple variable
(tuple-slot arm) and for a list LITERAL (per-element pairs; both pass --
see `test_gir_spread_dict_midcall_listliteral.py`). But a list VARIABLE is
emitted by the unknown-arity arm of `lower_call_args`
(`mojo/backend_gimple/emit_calls.py`, the pass-through pair
`out.append((_st, _sv))`, consumed by `_expand_sole_spread_into_fixed_slots`),
whose runtime element word is not the typed pointer the evidence now
claims. Evidence and emission therefore disagree for exactly this arm:
the parameter is typed `MojoDict *` while the value handed over is a word
the dict repr walks as a dict header (note the doubled garbage key and the
`0` for the second slot).

This is the unknown-arity arm of the GIR self-host worklist
(`bugs/hard/GIR_selfhost_worklist-part2-part1.md` and its part1-part2/3
children, which measure the `add3(*args)` int shape on the self-hosted
binary). It is not a duplicate of those: this is the reference-path
container-element defect on that arm, measured here for the first time.

## Acceptance / Done when

- The program above is `OK` under `tools/pydiff.py` `run_child` (compiled
  stdout and exit code equal CPython's), and the shape is added to
  `test_gir_spread_dict_midcall_listliteral.py` (it is deliberately absent
  there today) or a sibling test.
- The int shapes of the arm (`add3(*args)`, `args = [1, 2, 3]`) still pass
  `test_gir_selfhost_worklist_part2_part1_part1.py`'s reference oracle and
  `test_gir_spread_fixed_default_star_extra.py`.

## Next step

1. Dump the generated C for the program (`fire.py --dump-full` on this one
   small file) and record, per slot: the caller-side value expression and
   type, and the callee parameter type. That is the measured disagreement.
2. Fix where the unknown-arity pair is built or read
   (`lower_call_args` / `_expand_sole_spread_into_fixed_slots`), reusing
   `_tuple_elem_value`'s accessor choice -- do not special-case dicts and
   do not add a second pair representation. One coherent alternative, if
   the measurement shows the emission cannot carry typed slots for a list
   variable yet: `_spread_slot_nodes` must not resolve a NAME binder to a
   `ListExpr` (evidence claiming fewer slots than emission expands is the
   pre-existing address behaviour; claiming MORE typed evidence than
   emission delivers is the garbage above). Land only the alternative the
   C dump supports.
3. Re-run the Done-when program plus the controls in
   `test_gir_tuple_spread_dict_slot.py` and
   `test_gir_spread_dict_midcall_listliteral.py` (tuple local/literal,
   list literal, mid-call) to prove the arms still agree.
