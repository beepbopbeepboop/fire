# CODEGEN: corpus programs in `containers/` are WRONG or CRASH (dict/list/set containers (mixed kinds, views, tuple keys, pop/setdefault))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/containers/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `04_str_vs_int_lists.py` | 7 | `carol ''` | `carol 'bob'` |
| WRONG | `05_mixed_list.py` | 3 | `int:0` | `other` |
| WRONG | `15_dict_int_keys.py` | 8 | `True` | `False` |
| WRONG | `16_dict_tuple_keys.py` | 10 | `[(-1, 0), (0, 0), (0, 1), (1, 0)]` | `['T1100032I100030I100030', 'T1100032I100030I100031', 'T11000` |
| WRONG | `18_dict_falsy_values.py` | 12 | `5` | `1` |
| WRONG | `19_dict_iter_views.py` | 12 | `True` | `False` |
| ERROR | `21_dict_del_pop.py` | - | `` | `` |
| ERROR | `22_dict_setdefault_update.py` | - | `` | `` |
| WRONG | `23_tuple_unpack_swap.py` | 2 | `two 1` | `two two` |
| WRONG | `24_tuple_list_sort.py` | 3 | `[('al', 3), ('bob', 3), ('cy', 1), ('al', 0)]` | `[('bob', 3), ('al', 3), ('cy', 1), ('al', 0)]` |
| WRONG | `25_set_ops_sorted.py` | 11 | `True` | `0` |
| CRASH | `29_sum_min_max.py` | 7 | `1.5` | `0.5` |
| CRASH | `30_sorted_reversed_enumerate.py` | 7 | `1 'c'` | `0 'c'` |
| WRONG | `34_list_copy_independent.py` | 4 | `1` | `100` |
| WRONG | `36_dict_membership_views.py` | 8 | `True` | `False` |
| CRASH | `37_nested_dict_list.py` | 1 | `{'eng': {'ann': 3, 'bo': 2}, 'ops': {'': 0, 'cy': 2}}` | `<no line>` |
| WRONG | `38_tuple_return_multi.py` | 7 | `('a', 'b')` | `(4303908104, 4303908112)` |
| WRONG | `40_sorted_key_ties.py` | 5 | `['', 'a', 'd', 'bb', 'cc']` | `['bb', 'a', 'cc', '', 'd']` |

Status: open. Next step: for each program, find the first differing construct, and
group the programs by that construct before writing a fix (one fix often covers several rows).
