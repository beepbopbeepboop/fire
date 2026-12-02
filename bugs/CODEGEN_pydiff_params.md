# CODEGEN: corpus programs in `params/` are WRONG or CRASH (parameter passing (defaults, kwargs, mutable defaults, return shapes))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/params/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `05_empty_list_made_inside.py` | 4 | `['x', 'y', 'b']` | `[4309069184, 4309069192, 'b']` |
| CRASH | `06_mutable_default_shared.py` | 1 | `1` | `<no line>` |
| WRONG | `08_keyword_only_args.py` | 6 | `abab` | `8663881808` |
| CRASH | `19_recursion_nested_sum.py` | 2 | `6` | `<no line>` |
| WRONG | `20_passthrough_helper.py` | 3 | `abab` | `8623872112` |
| WRONG | `23_return_dict_built.py` | 7 | `[1, 2]` | `['1', '2']` |
| WRONG | `27_function_as_argument.py` | 3 | `!` | `!` |
| WRONG | `29_return_type_by_path.py` | 3 | `'abc' str` | `'abc' int` |
| CRASH | `30_kwargs_dict_collect.py` | 2 | `extra 0 ()` | `extra 0 []` |
| WRONG | `32_implicit_none_return.py` | 12 | `NoneType` | `int` |
| WRONG | `33_falsy_returns_default.py` | 10 | `0` | `never` |
| WRONG | `34_default_from_constant.py` | 1 | `12` | `0` |
| WRONG | `36_mutate_list_arg.py` | 6 | `['x', 1, 0, 'copy']` | `['x', 1, 0, 4296799992]` |
| WRONG | `40_dispatch_table_of_defs.py` | 6 | `ab` | `8677218432` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 14 program(s) in this theme still differ (CRASH 3, WRONG 11). The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
