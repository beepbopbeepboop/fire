# CODEGEN: corpus programs in `containers/` are WRONG or CRASH (dict/list/set containers (mixed kinds, views, tuple keys, pop/setdefault))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/containers/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `05_mixed_list.py` | 3 | `int:0` | `other` |
| WRONG | `15_dict_int_keys.py` | 8 | `True` | `False` |
| WRONG | `16_dict_tuple_keys.py` | 10 | `[(-1, 0), (0, 0), (0, 1), (1, 0)]` | `['T1100032I100030I100030', 'T1100032I100030I100031', 'T1100032I100031I100030', 'T1100032I20002d31I100030']` |
| WRONG | `18_dict_falsy_values.py` | 12 | `5` | `1` |
| WRONG | `19_dict_iter_views.py` | 12 | `True` | `False` |
| ERROR | `21_dict_del_pop.py` | - | `-` | `-` |
| ERROR | `22_dict_setdefault_update.py` | - | `-` | `-` |
| WRONG | `23_tuple_unpack_swap.py` | 2 | `two 1` | `two two` |
| WRONG | `24_tuple_list_sort.py` | 14 | `1` | `-1` |
| WRONG | `25_set_ops_sorted.py` | 11 | `True` | `0` |
| CRASH | `29_sum_min_max.py` | 7 | `1.5` | `0.5` |
| CRASH | `30_sorted_reversed_enumerate.py` | 7 | `1 'c'` | `0 'c'` |
| WRONG | `34_list_copy_independent.py` | 4 | `1` | `100` |
| WRONG | `36_dict_membership_views.py` | 8 | `True` | `False` |
| CRASH | `37_nested_dict_list.py` | 1 | `{'eng': {'ann': 3, 'bo': 2}, 'ops': {'': 0, 'cy': 2}}` | `<no line>` |
| WRONG | `38_tuple_return_multi.py` | 7 | `('a', 'b')` | `(4302876864, 4302876856)` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 16 program(s) in this theme still differ (CRASH 3, ERROR 2, WRONG 11). `containers/40_sorted_key_ties.py` was closed this round: `max([2, 2.0])` compared the float slot's IEEE bits as an int64_t; mixed int/bool/double lists now compare per slot (`_mojo_extreme_k`). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
