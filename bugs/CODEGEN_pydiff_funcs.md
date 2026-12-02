# CODEGEN: corpus programs in `funcs/` are WRONG or CRASH (lambdas, function values and sort keys)

Split from `bugs/mid/GIR_stage5c_none_representation.md`, section E (triage). Not a None
representation problem: the first differing line does not involve `None`.

Reproduce one program: `python3 tools/pydiff.py tools/pydiff_corpus/funcs/NAME.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `06_lambda_in_variable.py` | 9 | `False` | `True` |
| WRONG | `07_lambda_in_list.py` | 10 | `['xy']` | `[8659385760]` |
| WRONG | `08_lambda_in_dict.py` | 5 | `True` | `1` |
| WRONG | `09_lambda_default_args.py` | 1 | `9` | `5272056951590999169` |
| WRONG | `10_sorted_key_lambda_ints.py` | 9 | `[0, 2, 2, 3, 10, -7, -1]` | `[3, -1, 0, 10, -7, 2, 2]` |
| CRASH | `11_sort_key_strings.py` | 4 | `['', 'fig', 'kiwi', 'pear', 'Apple', 'banana']` | `['pear', 'Apple', 'fig', 'banana', '', 'kiwi']` |
| WRONG | `12_sort_tuples_key.py` | 3 | `[(2, 'b'), (2, 'a'), (1, 'z'), (1, 'a'), (0, '')]` | `[(0, ''), (1, 'a'), (2, 'a'), (1, 'z'), (2, 'b')]` |
| WRONG | `13_sort_objects_key.py` | 3 | `['', 'bag', 'box', 'crate', 'anvil']` | `['crate', 'bag', 'anvil', 'box', '']` |
| CRASH | `15_sort_named_function_key.py` | 1 | `['a', 'dog', 'cat', 'ox']` | `<no line>` |
| WRONG | `16_map_lambda_list.py` | 3 | `[11, 22, 33]` | `[1, 2, 3]` |
| WRONG | `17_filter_lambda_list.py` | 1 | `[1, -2, 'x', 7]` | `[1, -2, '', 'x', 7]` |
| CRASH | `18_min_max_key.py` | 1 | `apple` | `kiwi` |
| WRONG | `23_genexpr_sum_any_all.py` | 11 | `True` | `False` |
| WRONG | `24_genexpr_join_max.py` | 6 | `none` | `0` |
| WRONG | `25_varargs_counts.py` | 5 | `()` | `[]` |
| WRONG | `28_star_double_star_unpack.py` | 3 | `6` | `8614538784` |
| WRONG | `29_keyword_only_params.py` | 5 | `TypeError for positional h` | `a b` |
| WRONG | `30_dispatch_dict_by_string.py` | 7 | `xy` | `8627299520` |
| CRASH | `31_function_passed_applied_twice.py` | 3 | `hi!!` | `!!` |
| WRONG | `34_callback_each_element.py` | 5 | `['int', 'str', 'bool']` | `[4299320920, 4299320920, 4299320920]` |
| WRONG | `35_tuple_of_closures.py` | 10 | `1` | `0` |
| WRONG | `36_memo_recursive_fib.py` | 9 | `[(0, 0), (1, 1), (2, 1), (3, 2)]` | `[('0', 0), ('1', 1), ('10', 55), ('11', 89)]` |
| WRONG | `37_enumerate_zip_unpack.py` | 4 | `1 ann` | `0 ann` |
| WRONG | `40_sort_stable_multikey.py` | 2 | `[('al', 30), ('di', 30), ('bo', 25), ('cy', 25), ('ed', 20)]` | `[('bo', 25), ('al', 30), ('cy', 25), ('di', 30), ('ed', 20)]` |

Status: open. Next step: for each program, find the first differing construct, and
group the programs by that construct before writing a fix (one fix often covers several rows).

## Status 2026-12-02: subpart 1 landed (tuple sort keys and min/max of tuples and strings)

- A tuple- or list-valued `key=` was appended to the key list by address (the int branch of
  `_build_sort_keys`), so the sort kept allocation order. It is now appended as the container
  under the nested kind `'l'` (`mojo_list_append_list_key`), which the comparator orders
  elementwise. Fixes `10_sorted_key_lambda_ints`, `12_sort_tuples_key`, `13_sort_objects_key`,
  `40_sort_stable_multikey`.
- `min`/`max` of one list ordered by raw word: a string or tuple list compared by address. The
  call site now passes the element kind (`mojo_min_kinded` / `mojo_max_kinded`) for tuple and
  string lists, and the runtime uses the same comparator as the sort.
- Corpus OK 204 (from 198) with no regression. `test_gimple_runner` 708/0 (new case
  `gimple_sort_tuple_key_and_max_tuples`), `test_gimple` 481/0, header census 923, lint and
  pydiff ratchet pass, `stdlib-syntax` passes.
- Still open in this class: `06-09` lambdas (a lambda stored in a variable, list, or dict, and a
  lambda default), `11` (`sorted(words, key=lambda w: w[-1:])` and the CRASH), `15`, `16`, `17`,
  `18`, `23`-`37` (generator and closure shapes).

## Open subpart 2: a lambda parameter receiving None through an indirect call

`06_lambda_in_variable.py`: `is_zero = lambda x: x == 0; is_zero(None)` prints `True` (CPython
`False`). The call goes through a function value, so no call site in the module tells the
compiler that `x` can be `None`; the argument reaches the lambda as the word 0. The same
construct is behind `07` (`ops[3](7, 0)` returns `None`) and `08`, `09`, `16`, `17`, `34`, `35`.
Design needed before writing code: a function value's parameters are tagged when any use of
the value passes a `None` or a bool or int literal (evidence over every `apply(...)`-style call
of a lambda), or every indirect call boxes its arguments by kind. Decide which, then implement.

## Subpart 2 attempt (2026-12-02): reverted, with the constraints it hit

Tried: lifted lambda parameters annotated `object` (tagged words, as the `object` parameter
decision does), each argument of a call through a function value boxed by kind, and the
`None` / identity arms made to read dynamic-word parameters. Results before reverting:
`06_lambda_in_variable` OK, `39_pipeline_compose` kept OK only after boxing was limited to
None, bool and double; corpus neutral otherwise.

Why it was reverted (measured, not guessed):
- A lambda parameter annotated `object` receives a double as raw bits in a dynamic word, and
  `sorted(xs, key=lambda x: x)` on doubles then orders the bits as integers
  (`gimple_sorted_nested_and_double_key` fails). A dynamic parameter must keep the double box.
- Boxing None at a call through a function value boxes it for a NAMED function too: a
  `def f(x)` with a reference-typed parameter received the box and printed `0`
  (`gimple_parser_shaped_node_list_none_returns`). A named function used as a value has a
  typed ABI, so the call site cannot know the callee's ABI.

What a correct design needs: a function value's callee must be known to take tagged words.
Options, to decide before coding: (a) an adapter per named function used as a value, which
unboxes its arguments by its declared types, so every function value has the tagged ABI; or
(b) a distinct value kind for lambdas (a different helper for lambda values only), so named
functions keep their ABI. (a) is the general fix; (b) is narrower. Either is a subpart of its
own; the attempt's patch is kept outside the repo.
