# Gate ab-native part 2: an erased absent base-constraint annotation must not become the text `0`

Part 2 of 4 of the split replan of `bugs/hard/gate-ab-native.md` (see its
SPLIT line). Independent of parts 1, 3 and 4; this is the base-constraint /
supertype-annotation half of the same `_ann_absent` contract.

## Goal

`elaborate._base_type_name` is the one reader that turns an annotation into
the bare supertype name used by the conformance/base-constraint checks. It
uses `ann is None`, so the compiled path's erased absent annotation (the word
`0`) is treated as the NAME `'0'`:

    >>> import elaborate
    >>> elaborate._base_type_name(None)
    ''
    >>> elaborate._base_type_name(0)
    '0'                    # must be '' — 0 is an absent annotation, not a type named 0
    >>> elaborate._base_type_name('RegisterPassable')
    'RegisterPassable'

Every base-constraint scan that compares names then sees a type that cannot
exist instead of taking its "no annotation" arm. Make `_base_type_name` apply
the shared absence contract (`_ann_absent`) so `None` and the erased word `0`
answer identically, and a real annotation keeps its current answer.

## Acceptance

- `elaborate._base_type_name(None)`, `_base_type_name(0)` and
  `_base_type_name('')` all return `''`.
- A real annotation is unchanged: `_base_type_name('RegisterPassable')` is
  `'RegisterPassable'`, and a bracketed spelling
  (`'RegisterPassable[SomeOrigin]'`) still returns its base name.
- The base-constraint readers that call it (`_struct_is_conditionally_
  register_passable`, the conformance/base comparisons around
  `_base_type_name`) observe the same answer for both absent spellings; no
  reader needs a second copy of the rule.
- Reference-path behaviour is unchanged: `test_gimple.py` stays green.
- The fix uses the existing `fire_compiler._ann_absent`, not a new copy of the
  "None or falsy word" rule.

## Done when

Test: `test_erased_base_constraint_annotation.py` (new, pure Python, no build).
Command: `python3 test_erased_base_constraint_annotation.py`

The test requires `_base_type_name(None) == _base_type_name(0) == ''` and
`_base_type_name('RegisterPassable') == 'RegisterPassable'`, plus one
`_struct_is_conditionally_register_passable` case where a real
`RegisterPassable[...]` constraint is still detected. It is RED before the fix
(`_base_type_name(0) == '0'`), GREEN after, and needs no `mojoc`.

## Where to start

- `elaborate.py:1738` `_base_type_name` (the `if ann is None: return ''` arm).
- Its callers at `elaborate.py:1832-1833` (`_same_type_name`-shaped comparison)
  and `elaborate.py:2022` (`param_type` from a params tuple — the same tuple
  slot the parent doc's parameter campaign converts; here it only decides
  whether to skip a conformance check, so the visible defect is the name).
- `fire_compiler._ann_absent` is the contract; `elaborate.py` already imports
  from `fire_compiler`/`gimple_ctypes` at the top of the file.

## Status

- Filed 2026-12-09 by the replan of `bugs/hard/gate-ab-native.md`.
- Measured red on this tree: `_base_type_name(0)` returns `'0'` while
  `_base_type_name(None)` returns `''`.
