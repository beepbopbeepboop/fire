# CODEGEN: corpus programs in `funcs/` are WRONG or CRASH (lambdas, function values and sort keys)

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/funcs/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `06_lambda_in_variable.py` | 9 | `False` | `True` |
| WRONG | `07_lambda_in_list.py` | 10 | `['xy']` | `[8774139328]` |
| WRONG | `08_lambda_in_dict.py` | 5 | `True` | `1` |
| WRONG | `09_lambda_default_args.py` | 1 | `9` | `-1717324218032401279` |
| CRASH | `11_sort_key_strings.py` | 5 | `['', 'banana', 'Apple', 'fig', 'kiwi', 'pear']` | `<no line>` |
| CRASH | `15_sort_named_function_key.py` | 1 | `['a', 'dog', 'cat', 'ox']` | `<no line>` |
| WRONG | `16_map_lambda_list.py` | 3 | `[11, 22, 33]` | `[1, 2, 3]` |
| WRONG | `17_filter_lambda_list.py` | 1 | `[1, -2, 'x', 7]` | `[1, -2, '', 'x', 7]` |
| CRASH | `18_min_max_key.py` | 6 | `banana` | `<no line>` |
| WRONG | `23_genexpr_sum_any_all.py` | 11 | `True` | `False` |
| WRONG | `24_genexpr_join_max.py` | 6 | `none` | `0` |
| WRONG | `25_varargs_counts.py` | 5 | `()` | `[]` |
| WRONG | `28_star_double_star_unpack.py` | 3 | `6` | `8699604528` |
| WRONG | `29_keyword_only_params.py` | 5 | `TypeError for positional h` | `a b` |
| WRONG | `30_dispatch_dict_by_string.py` | 7 | `xy` | `8742315232` |
| CRASH | `31_function_passed_applied_twice.py` | 3 | `hi!!` | `!!` |
| WRONG | `34_callback_each_element.py` | 5 | `['int', 'str', 'bool']` | `[4373410312, 4373410312, 4373410312]` |
| WRONG | `35_tuple_of_closures.py` | 10 | `1` | `0` |
| WRONG | `36_memo_recursive_fib.py` | 9 | `[(0, 0), (1, 1), (2, 1), (3, 2)]` | `[('0', 0), ('1', 1), ('10', 55), ('11', 89)]` |
| WRONG | `37_enumerate_zip_unpack.py` | 4 | `1 ann` | `0 ann` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 20 program(s) in this theme still differ (CRASH 4, WRONG 16). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
