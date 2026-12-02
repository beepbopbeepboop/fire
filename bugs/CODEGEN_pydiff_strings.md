# CODEGEN: corpus programs in `strings/` are WRONG or CRASH (str formatting and repr (percent, named format, quotes, containers))

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/strings/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `12_percent_repr_float.py` | 15 | `Hi` | `H�` |
| CRASH | `14_str_format_named.py` | 8 | `zero one` | `<no line>` |
| WRONG | `15_str_repr_ints.py` | 11 | `100000000000000000000` | `7766279631452241920` |
| WRONG | `18_repr_string_quotes.py` | 11 | `'\x00'` | `''` |
| WRONG | `19_repr_containers.py` | 9 | `{1: 'one', '1': 1}` | `{'1': 1}` |
| WRONG | `20_tuple_repr.py` | 10 | `tuple` | `list` |
| WRONG | `33_int_from_str.py` | 16 | `99999999999999999999` | `7766279631452241919` |

Status: open, re-measured 2026-12-02 (`python3 tools/pydiff.py tools/pydiff_corpus`): 7 program(s) in this theme still differ (CRASH 1, WRONG 6). `strings/30_string_compare_sort.py` was closed this round: `sorted(words, key=str.lower)` built an all-zero key list because an unbound builtin-type call (`str.lower(x)`) had no lowering; it now delegates to the same `_lower_str_method` the bound spelling uses. The `min/` theme is now empty and its doc was deleted; `pow(int, int)` (an integer in Python, a double through libc `pow`) and scalar `min`/`max` with a float argument were fixed in the same round. Next step: group the remaining programs by their first differing construct and fix one group per round, as before.
