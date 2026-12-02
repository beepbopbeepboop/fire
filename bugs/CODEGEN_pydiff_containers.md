# CODEGEN: corpus programs in `containers/` are WRONG or CRASH (dict/list/set containers (mixed kinds, views, tuple keys, pop/setdefault))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/containers/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `05_mixed_list.py` | 3 | `int:0` | `other` |
| WRONG | `15_dict_int_keys.py` | 11 | `[-2, -1, 0, 1, 2, 3]` | `['-1', '-2', '0', '1', '2', '3']` |
| WRONG | `16_dict_tuple_keys.py` | 10 | `[(-1, 0), (0, 0), (0, 1), (1, 0)]` | `['T1100032I100030I100030', 'T1100032I100030I100031', 'T1100032I100031I100030', 'T1100032I20002d31I100030']` |
| WRONG | `18_dict_falsy_values.py` | 12 | `5` | `1` |
| ERROR | `21_dict_del_pop.py` | - | `-` | `-` |
| ERROR | `22_dict_setdefault_update.py` | - | `-` | `-` |
| WRONG | `23_tuple_unpack_swap.py` | 2 | `two 1` | `two two` |
| WRONG | `24_tuple_list_sort.py` | 14 | `1` | `-1` |
| WRONG | `25_set_ops_sorted.py` | 11 | `True` | `0` |
| CRASH | `29_sum_min_max.py` | 7 | `1.5` | `0.5` |
| CRASH | `30_sorted_reversed_enumerate.py` | 7 | `1 'c'` | `0 'c'` |
| WRONG | `34_list_copy_independent.py` | 4 | `1` | `100` |
| WRONG | `36_dict_membership_views.py` | 17 | `4` | `3` |
| CRASH | `37_nested_dict_list.py` | 1 | `{'eng': {'ann': 3, 'bo': 2}, 'ops': {'': 0, 'cy': 2}}` | `<no line>` |
| WRONG | `38_tuple_return_multi.py` | 7 | `('a', 'b')` | `(4302876864, 4302876856)` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 15 program(s) in this theme still differ (CRASH 3, ERROR 2, WRONG 10). This round closed `containers/19_dict_iter_views.py` and moved the FIRST difference of `15` and `36` past the constructs it fixed: an integral float now keys as its integer (`mojo_double_key_str`), so `1.0 in squares`, `squares.get(2.0)` and `squares[1.0] = ...` all hit the integer domain; a container needle (`("apple", 3) in d.items()`) now compares by CONTENT (`mojo_list_contains_value` + `mojo_value_eq`) instead of by pointer; and `mojo_list_sorted_str` keeps a list's per-slot kinds row (and obeys it when present) instead of dropping it, so a sorted kinded list still renders a zero slot as `0`. `containers/40_sorted_key_ties.py` was closed earlier the same day (mixed int/float min/max). What `15`/`36` now stop on is the int-key/str-key key-DOMAIN change designed below and, for `36`, the truthiness of a mixed dict value in a generator (`not v` on an int64 word whose runtime kind is a string). Next step: that two-sided key-domain change, or the value-kind read for `d.values()` in a comprehension.


## Design note 2026-12-02: the int-key / str-key domain (rows 15, 16, 19, 36; params/23)

Measured state of this cluster before any code change, so the next round starts from the
facts rather than a guess:

- `mojo_dict_keys` returns the key TEXT of every entry (`_DictSlot.key`, the decimal spelling
  for an integer slot), so `sorted(d.keys())` on an int-keyed dict prints `['1', '2', ...]`
  with quotes (`params/23`), and `sorted(squares.keys())` sorts the spellings (`['-1','-2',
  '0','1']`).
- `_canon_int` (runtime) stores a STRING key that looks like a canonical decimal in the
  INTEGER slot domain, deliberately: `d[5]` and `d["5"]` are one entry and the last key
  spelling written wins. CPython keeps them distinct (`{1: 'one', '1': 1}`), which is the
  `strings/19` row. The redirection exists because the codegen routinely passes an INTEGER
  key to the STR-keyed runtime entry points (`mojo_dict_set_int` / `get_int` / `contains`)
  as its decimal text, so removing it without fixing the call sites would file those lookups
  in the string domain and every `d[i]` would miss.
- `1.0 in d` (a float key) misses an integer entry even though Python treats them as equal
  (`containers/15` line 12): the float's text is `"1.0"`, which is not canonical.

A correct change is therefore two-sided and cannot be half-landed:

1. Codegen: emit the INTEGER-key runtime entry points (`mojo_dict_set_ik` /
   `mojo_dict_get_ik_or` / `mojo_dict_contains_ik` / `mojo_dict_pop_ik`) whenever the KEY
   OPERAND's static type is an integer word, instead of decimalising it and calling the
   string-key API. A float key that is integral (`1.0`) goes through a narrowing test at the
   call site (or a `_num` entry point) for the same reason.
2. Runtime: drop `_canon_int` from `_dict_find_k` / `_dict_lookup` / the store, so a str key
   is always a string slot, and make `mojo_dict_keys` / `mojo_dict_sorted_keys` /
   `mojo_dict_items` build their lists with per-slot kinds from the slot
   (`2` -> integer word + `'i'`, `0/1` -> the key text + `'p'`/`'s'`), so a keyed sort orders
   ints numerically and repr prints them unquoted.

The tests that would prove it: `containers/15`, `16`, `19`, `36`, `strings/19`, `params/23`
via `tools/pydiff.py --show`, plus `gimple_dict_*` in `test_gimple_runner.py`, the full
`compile_stdlib.py`, and — because this is the compiler's own most-used runtime structure —
a bootstrap-level check before landing (the owner's call, not an agent's).
