# CODEGEN: corpus programs in `flow/` are WRONG or CRASH (control flow, exceptions, numeric edge cases (big ints, floor mod, augmented assign))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/flow/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `15_try_finally_order.py` | 18 | `outer finally` | `-1` |
| WRONG | `16_nested_try.py` | 6 | `bad pair shape 10` | `zero divisor in 10` |
| WRONG | `17_custom_exception.py` | 4 | `limit: value 101 exceeds 100 101 100` | `limit: 51640312 858595386 0` |
| WRONG | `19_int_floor_mod_negative.py` | 13 | `1024 0.5 -8 -4` | `1024 0 -8 4` |
| WRONG | `20_big_ints.py` | 11 | `12157665459056928801` | `-6289078614652622815` |
| WRONG | `23_mixed_int_float.py` | 7 | `True` | `False` |
| WRONG | `24_builtin_numeric.py` | 1 | `3 3.5 0.0 0` | `3 3.5 -0.0 0` |
| WRONG | `25_augmented_assign.py` | 1 | `15` | `15.0` |
| CRASH | `29_dict_comprehension.py` | 3 | `{1: 1, 3: 9}` | `{'1': 1, '3': 9}` |
| CRASH | `31_ternary_in_comprehension.py` | 5 | `[2, 'A', 6]` | `<no line>` |
| WRONG | `33_mixed_type_variable.py` | 3 | `True True` | `False False` |
| WRONG | `36_bool_function_combine.py` | 16 | `True False False` | `1 0 0` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 12 program(s) in this theme still differ (CRASH 2, WRONG 10). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
