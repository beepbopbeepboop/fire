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
| WRONG | `30_string_compare_sort.py` | 2 | `['', '10', '9', 'Apple', 'apple', 'banana', 'pear', 'Zebra']` | `['pear', 'Apple', 'banana', 'apple', '', 'Zebra', '10', '9']` |
| WRONG | `33_int_from_str.py` | 16 | `99999999999999999999` | `7766279631452241919` |

Status: open. Next step: for each program, find the first differing construct, and
group the programs by that construct before writing a fix (one fix often covers several rows).
