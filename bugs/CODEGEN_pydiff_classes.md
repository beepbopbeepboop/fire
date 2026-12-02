# CODEGEN: corpus programs in `classes/` are WRONG or CRASH (classes (super init, repr/str, eq/lt, class-level state, recursion))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/classes/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `15_objects_in_dict.py` | 5 | `15` | `4310497008` |
| WRONG | `17_mutate_via_function.py` | 1 | `11` | `1` |
| WRONG | `18_inheritance_mixed_list.py` | 7 | `woof` | `4388231760` |
| CRASH | `19_super_init.py` | 4 | `square/4/side=3` | `<no line>` |
| WRONG | `20_override_return_str.py` | 1 | `staff` | `4318730816` |
| WRONG | `21_str_and_repr.py` | 12 | `True` | `False` |
| WRONG | `22_eq_comparison.py` | 13 | `True` | `False` |
| WRONG | `23_len_method.py` | 5 | `False` | `1` |
| WRONG | `33_bool_truthiness.py` | 1 | `False` | `1` |
| WRONG | `34_lt_sorting_objects.py` | 1 | `-1.0neg` | `1.10` |
| WRONG | `36_class_level_counter.py` | 9 | `3` | `0` |
| WRONG | `39_recursive_tree_methods.py` | 4 | `6` | `1` |

Status: open. Next step: for each program, find the first differing construct, and
group the programs by that construct before writing a fix (one fix often covers several rows).
