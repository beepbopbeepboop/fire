# Gate ab-native part 1: an erased absent struct-field annotation must not become `int64_t` in the reflected layout

Part 1 of 4 of the split replan of `bugs/hard/gate-ab-native.md` (see its
SPLIT line). Independent of parts 2-4; this is the struct-FIELD half of the
same `_ann_absent` contract the parent doc's parameter-annotation campaign
already applies (`fire_compiler._ann_absent`).

## Goal

On the self-hosted compiled path an absent annotation is the word `0`, not
Python's `None` (see `_ann_absent`'s docstring and GIR stage 5c). The reflected
struct-layout emitter in `reflect.py` still gates on `ann is None`, so an
unannotated field is treated as ANNOTATED and advertised with the generic
`int64_t` C type:

    >>> from fire_compiler import VarDecl
    >>> import reflect
    >>> class S: name='S'; fields=[VarDecl(name='x', type_ann=0, value=None)]
    >>> reflect._struct_layout_sig(S(), set())
    'struct S { int64_t x; }'          # reference spelling (type_ann=None): 'struct S {  }'

That is a wrong field declaration in the reflection table for a field the
defining module does not declare, which is exactly the class the emitter's own
docstring says must be left OUT. Make the emitter apply the shared absence
contract (`_ann_absent`) so the reference spelling (`None`) and the erased word
(`0`) answer identically, and a real annotation (`Int`) keeps today's answer.

## Acceptance

- `reflect._struct_layout_sig` omits a field whose `type_ann` is `None` OR the
  erased word `0`; it still emits the field for a real annotation such as
  `Int`.
- The reflected export list built by `reflect.collect_exports` for a struct
  with an unannotated field carries no field declaration that the defining
  module does not have (checked through `_struct_layout_sig`; no new export
  kind or table format).
- Reference-path behaviour is unchanged: the reference answer for a real
  annotation is byte-identical, and `test_gimple.py` stays green.
- The fix uses the existing shared helper `fire_compiler._ann_absent` (or the
  module's `_as_str`-based equivalent where the value may be a non-string),
  not a second copy of the "None or falsy word" rule.

## Done when

Test: `test_erased_field_annotation_gates.py` (new, pure Python, no build).
Command: `python3 test_erased_field_annotation_gates.py`

The test calls `reflect._struct_layout_sig` twice for the same struct — once
with `type_ann=None` and once with `type_ann=0` — and requires identical
output, with the field absent from both; a third case with `type_ann='Int'`
must still emit `int64_t x;`. It is RED before the fix (the erased case emits
`int64_t x;`), GREEN after. It needs no `mojoc` and belongs in the fast tier.

## Where to start

- `reflect.py:161` `_struct_layout_sig`, and its line
  `if ann is None or not name: continue`.
- `fire_compiler._ann_absent` is the contract; `reflect.py` already imports
  from the parser/AST modules at the top of the file (check the existing
  imports before adding one).

## Status

- Filed 2026-12-09 by the replan of `bugs/hard/gate-ab-native.md`.
- Measured red on this tree: the erased case emits `'struct S { int64_t x; }'`
  while the reference emits `'struct S {  }'`.
