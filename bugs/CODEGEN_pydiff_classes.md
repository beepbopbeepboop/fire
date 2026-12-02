# CODEGEN: corpus programs in `classes/` are WRONG or CRASH (classes (super init, repr/str, eq/lt, class-level state, recursion))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/classes/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `15_objects_in_dict.py` | 5 | `15` | `4341561072` |
| WRONG | `17_mutate_via_function.py` | 1 | `11` | `1` |
| WRONG | `18_inheritance_mixed_list.py` | 7 | `woof` | `4367260240` |
| CRASH | `19_super_init.py` | 4 | `square/4/side=3` | `<no line>` |
| WRONG | `20_override_return_str.py` | 1 | `staff` | `4341914176` |
| WRONG | `21_str_and_repr.py` | 12 | `True` | `False` |
| WRONG | `22_eq_comparison.py` | 13 | `True` | `False` |
| WRONG | `23_len_method.py` | 5 | `False` | `1` |
| WRONG | `33_bool_truthiness.py` | 1 | `False` | `1` |
| WRONG | `34_lt_sorting_objects.py` | 1 | `-1.0neg` | `1.10` |
| WRONG | `36_class_level_counter.py` | 9 | `3` | `0` |
| WRONG | `39_recursive_tree_methods.py` | 4 | `6` | `1` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 12 program(s) in this theme still differ (CRASH 1, WRONG 11). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
