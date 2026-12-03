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

## 2026-12-02 round: 21 OK -> 32 OK

Corpus `funcs/`: **40 programs, 32 OK / 7 WRONG / 1 CRASH** (from 21 OK). No
program regressed; containers/ unchanged; whole-corpus pydiff kept every other
row. `compile_stdlib.py` 610/610, `build_stdlib_dylib.py` 0 skips.

The round's one idea: this tree already answers "what kind is this word?" at run
time, and already had the right input set — `_cur_untyped_params`, whose comment
says an unannotated parameter "holds a word of unknown kind — a container, a
string, None or an int" — but only the TRUTHINESS test asked it. Everything else
read the C type (`int64_t`) as an opinion. `_reset_func` now seeds
`_dyn_word_locals` from that set, and the remaining consumers ask the runtime:
`+`/`*` (`mojo_add_words`/`mojo_mul_word`), subscripting (`mojo_word_subscript`),
slicing (`mojo_word_slice`) and the per-element callbacks `map`/`filter`/`min`/
`max` build.

- `07`, `16`, `30`: `a + b` on two untyped parameters is `mojo_add_words`, and a
  per-element result records the kind its append arm stored, so
  `list(map(lambda s: s.upper(), xs))` no longer prints addresses.
- `11`, `15`: a subscript of such a word goes to `mojo_word_subscript`, and an
  untyped parameter whose ONLY container evidence is a subscript stays the kind-
  neutral word instead of a guessed `MojoList *` (the guess read a lambda's
  `char *` key as a list header: SIGSEGV in `by_last`).
- `09`: a lambda's LITERAL default is padded at each call that omits it; the
  env-capture rule now applies only to an identifier default. (The padding needed
  a further fix: an env-captured parameter that PRECEDES a padded one needs a
  placeholder, or the later value lands in the wrong C slot — 2026-12-02, the
  `gimple_lambda_declared_defaults_reach_the_call` regression.)
- `16`: `map` takes Python's multi-iterable form (one argument per iterable,
  stop at the shortest) instead of the identity `mojo_map` stub.
- `18`: `min(a, b, key=f)` packs its arguments and answers the extreme ARGUMENT
  with its own runtime kind.
- `25`: `*args` is a TUPLE (marked at the callee entry; every call shape packs a
  fresh list), and `type(<void call>).__name__` is `NoneType`.
- `28`: `f(*a, *b)` packs every argument in source order first; and a LITERAL
  `*` spread beside a `**` spread now binds by name
  (`add3(*[], **kwargs)`; 2026-12-02).
- `29`: CPython's argument-binding errors at a direct call (too many
  positionals past the keyword-only ones; an unknown keyword), through
  `mojo_raise_type_error` so `except TypeError` catches it. New table
  `gimple_codegen._func_kwonly`.
- `35`: `ops[1](-1)` on a local tuple of nested defs is a first-class callee
  read, not the "indirect call via SubscriptExpr" 0 stub.
- `27`: a read-side box operand decides arithmetic's answer kind like a
  float-possible parameter (`total(0, 1, 2, 3)`'s `s += n` added the box's
  address; 2026-12-02).

Still open (8), with what each needs:

- `06`, `08`, `17`, `23`, `25` (its last diff), `34`, `37` — ONE representation
  gap: a bare `int64_t` cannot say "None" (06), "a bool" (08, 25) or "the
  integer 0 rather than nothing" (17, 23); a value handed to a function VALUE
  still travels as a raw word (the call site cannot see the callee's ABI, so the
  callee's `x == 0` answers True for None and a returned `_Bool` comes back as
  int 1). This is the dynamic scalar kind's decision; the cheapest sound half is
  a distinct value kind for LAMBDAS, and `_dyn_word_locals`' seeding is its
  body-side prerequisite.
- `31` (CRASH): builtins as first-class values — `twice(abs, -4)` calls address
  0 (no `_funcptr_abs`) and `twice(str, 5)` prints a pointer; `twice(lambda s:
  s + "!", "hi")` prints `!!` because the call site boxes "hi" for the untyped
  parameter and the lambda's `char *` ABI receives the box. Same gap as above.

## 2026-12-03: 32 OK -> 34 OK (builtin values, zip pair kinds, type names)

Corpus `funcs/`: **40 programs, 34 OK / 6 WRONG** (the one CRASH became WRONG).

- `37`: `list(zip("ab", [None, False]))` printed `[('a', 0), ('b', 0)]`. The
  kind-less `mojo_zip` appended both pair slots as ints, and the codegen's
  static kind for a mixed literal was its promoted `int64_t`. `mojo_zip` now
  appends each element from its SOURCE's per-slot kinds row (`mojo_list_get_boxed`
  + `mojo_list_append_word`), and a zip input that carries its own row counts as
  "kind unknown" on the static path, so the pair is built per slot.
- `31` (was the bucket's only CRASH): `twice(abs, -4)` called address 0 and
  `twice(lambda s: s + "!", "hi")` printed `!!`. `abs` as a VALUE has an int64
  signature (`mojo_abs_int`, mapped in `BUILTIN_VALUE_MAP`); a call through a
  function VALUE hands over the PAYLOAD of a `'v'/'b'/'p'/'s'/'l'` box
  (`mojo_fnptr_unbox_arg` — `'n'/'i'/'d'` keep theirs for kind tests, token
  identity and double bits), because the call site cannot see the callee's typed
  C ABI; `mojo_str`'s two static buffers are REGISTERED (a `__DATA` static is not
  "a string" to the provenance predicate, so `str(5)`'s answer printed as its
  address through a function value); and the variadic "renamed builtin" stub is
  not emitted for a name `rt_sigs.RT_SIGS` declares (it conflicted with
  `mojo_abs_int`'s real signature and broke 10 corpus programs to GCC errors).
  The row's LAST line still differs on the SPELLING of a bool (`False` vs `0`):
  the dynamic-scalar project.
- `34` (partial): `type(x).__name__` on a word of unknown kind read the box's
  MAGIC field as a type tag, so `type(False)` said "int". `mojo_box_kind_name`
  answers NoneType/bool/float/str/bytes/dict/set/tuple/list/int, and the
  generated `_mojo_type_name_word` asks it after the struct-tag path declines.
  The row's own last step still differs: a `seen = []` list's element record is
  the EMPTY-LITERAL `int64_t` default, so the appended type names are stored and
  printed as addresses. That is the list-element-evidence question (the same
  "int64_t from `[]` is not evidence" rule the container docs record), not the
  type-name question.

## 2026-12-03 (later): 34 OK -> 35 OK (spread literal kinds, generator list kinds)

Corpus `funcs/`: **40 programs, 35 OK / 5 WRONG** (`06`, `08`, `17`, `31`, `34`).

- `27` (a regression from the params lane's `*args` binding): `tagged("",
  *[None, False])` packed two INT slots, so the comprehension's `str(i)` printed
  `['0', '0']`. `lower_call_args` expands a literal spread into one argument
  pair per element, and the pairs carried no kind: `None` is the word 0 and
  `False` the word 0 too. `_append_vararg_element` now owns BOTH the stored
  value and the slot's kind byte (`None` -> the None box under 'n', a bool
  literal -> a bool box under 'b'), every packing site uses its return instead
  of recomputing the kind from the C type, and `lower_call_args` records the
  node of such an argument on a TEMP (literal pairs all spell `"0"`, so a value
  key collided: `None` answered with `False`'s node). `25`'s False/None line
  was the same shape and closed with it.
- `23`: `sum(0.5 for _ in range(4))` printed `1.84e19`. `_generator_to_list`
  appended the yields with `mojo_list_append_double` (bits, NO kinds row) and
  `mojo_sum_double` with no row converts each slot's IEEE bits numerically. The
  double and str arms now use the kinded accessors, so the row exists.

Remaining five are the documented live boundaries: arbitrary precision is not
involved; `06`/`08`/`17` are the dynamic-scalar/`isinstance`-on-a-word family
(they need the callee to see the tagged word, not only the call site), `31` is
the function-value ABI for builtins, and `34` is the list-element-evidence
question (a closure-captured `seen = []` keeps the empty literal's `int64_t`
record, so its appended strings render through `mojo_repr_list_ints`).

## 2026-12-03 (later still): 35 OK -> 37 OK of 40 (kind-tested parameters, captured appends, per-key callables)

Corpus `funcs/`: **40 programs, 38 OK / 2 WRONG** (`08`, `31`; `34` closed below).

- `17` and `06` closed by one rule plus its call-site half.
  `infra_infer.param_kind_test_names` names an UNANNOTATED parameter whose
  body only ever asks the value's KIND (`isinstance(x, T)`, `type(x)`) and
  never uses it as a value; `param_boxed_names` then boxes it at the call site,
  and `box_word_value(kind_word=True)` (a new `mojo_box_int_value`, interned
  for small ints) gives an INT the kind-'v' box even when it is 0 — on a bare
  word `isinstance(0, int)` and `isinstance(False, int)` are both False, since
  0 is also the NULL/None word (`mojo_isinstance_p` now also answers bool(1)
  and int(2) for a kind-'b' box). The call through a function VALUE
  (`_lower_fnptr_call_value`) no longer unboxes a kind-tested slot, boxes a
  None/bool LITERAL argument (its bare word is the integer 0: `is_zero(None)`
  answered True) and boxes a double (`mojo_unbox_plain((int64_t)0.5)` truncated
  it, `concat(0, 0.5)` answered 0).
- `34` (partial): a lambda's `capture.append(<str>)` now records the element
  kind on the ENCLOSING function's list record at LIFT time
  (`_seed_captured_append_kinds`) — the lifted body is emitted after the
  enclosing function, so the append's own record landed too late and
  `print(seen)` used `mojo_repr_list_ints` (the appended type names printed as
  addresses). Only a list whose record is still the empty-literal default is
  updated. Its remaining line: `False` crosses `for_each` -> `callback` ->
  `type(x)`, and `callback` is a runtime function VALUE whose parameter's kind
  no call site can see, so the box is unboxed at that boundary.
- `08` (closed later by the fnptr return kind, below): a dict literal keeps each LITERAL key's callable return type
  (`_dict_key_callable_ret`, read by the subscript-callee gate), so
  `table["is_empty"]("")` prints `True`; the container-wide table is
  unanimous-or-nothing and this table holds five kinds. The remaining line
  reads the callee through a LOOP variable (a run-time key), which needs the
  entry's return kind in the value itself.

### 2026-12-03 (last): `34` closed — the callback's box survives the forwarding call

`for_each([0, "", False], lambda x: seen.append(type(x).__name__))` forwards
`x` through `mojo_fnptr_call_1`, whose call site cannot see the callee's C ABI
and therefore UNBOXED the tagged word, so `False` reached the lambda as the
bare 0 and `type(x).__name__` said "int". The lambda is VISIBLE at the
`for_each(...)` call site, so `infra_infer.callback_kind_param_names` records
which of the callee's parameters receive a lambda whose own parameter only
asks a value's kind (`param_kind_test_names`), and the forwarding call inside
the callee keeps the word as-is (`_kind_fwd` in `_lower_fnptr_call_value`).
Only a literal lambda argument is read; a name bound to one is not chased.

The two remaining rows (`08`, `31`) are the RETURN half of the same gap: a
first-class callable's result kind does not cross `mojo_fnptr_call_N`, so a
`_Bool`-returning callee's 0/1 word prints as `0`/`1` (`31`'s
`twice(lambda b: not b, False)`), and a call site whose key is a run-time
value has no entry to read (`08`'s loop-variable line). Landing it means
registering each callable's return kind and having the helpers box the result,
with every consumer of an indirect call's result taught to read a box.

## 2026-12-03 (final): `31` and `08` closed — a callable's RETURN kind crosses the fnptr ABI

Corpus `funcs/`: **40 programs, 40 OK**.

`twice(lambda b: not b, False)` printed `0` and `table[key](...)` for a
run-time key printed `1`: a fnptr call's C ABI is one int64_t in and out, so a
callee returning a Python bool handed back the plain 0/1 word, and a call site
that is a FORWARDING call (`f(f(x))` inside `twice`) cannot see the callee at
all. The kind is now recorded where the callable VALUE is built and read where
it is called:

- `runtime`: `mojo_fnptr_retkind_set/of` (keyed by the function pointer, a
  bound method's inner function included) and `mojo_fpret(fp, r)`, which boxes
  a result whose registered kind is `'b'` (`mojo_box_from_bool`). All 35 return
  paths of the `mojo_fnptr_call_0..8` family go through it. An UNREGISTERED
  callable keeps the old plain-word behaviour, so nothing changes for a call
  the compile knows nothing about.
- `module_gen`: the `_funcptr_` statics' own pass emits a module constructor
  that registers every callable whose compiled return type is `_Bool`
  (`mojo_fnptr_retkind_set`), which is the only point by which every lifted
  body's return type is known.
- `emit_calls`: a call whose call site KNOWS the callee returns a bool unboxes
  the result back to 0/1 (`mojo_box_int`) and keeps returning `_Bool`, so
  every existing bool consumer — print's cast, `map`/`filter`'s verdict, a
  list's `_Bool` element repr — sees exactly what it saw before; only the
  unknown-kinded forwarding call keeps the box. That unbox is what kept
  funcs/06, 16 and 17 green when the runtime started boxing.
