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

## 2026-12-02 round: 30 OK -> 40 OK (one row left)

Corpus: **41 programs, 40 OK / 1 WRONG** (was 30 OK / 11 WRONG). containers/ was
unchanged by this round, and funcs/flow/strings/params/min were row-for-row
identical to the round's base commit (measured in a scratch worktree).
`compile_stdlib.py` 610/610 with 0 unexpected and 0 skips; `build_stdlib_dylib.py`
249 modules, 0 skips; generated C unchanged for the untouched rows.

The cluster was **one question asked in five places**: a value whose C type is
the erasure default (`int64_t`) or the usage inference's last guess (`char *`)
needs the *runtime* answer — the object's own class — rather than the static one.

- **Mixed fields** are tagged words whatever their declared C type says, and the
  struct-typed-PARAMETER read arm and the reflective field dump did not consult
  that decision: `def bump(box: Box): box.value += 1` concatenated `"10" + "1"`
  (17) and `repr(Plain(5))` handed a box to `mojo_str_repr`, a live SIGSEGV. One
  loader now serves both read arms (`_lme_mixed_field_value`), and the dump
  renders such a field with `_mojo_generic_elem_repr`.
- **Truthiness/length/identity of an instance**: `if obj:`, `bool(obj)`,
  `not obj`, `len(obj)` and `type(obj).__name__` were pointer/word tests.
  `ginf.struct_instance_truthiness` is `__bool__` then `__len__`; the runtime's
  word entry points ask those dunders through the per-tag tables for a word
  `mojo_is_struct_instance` calls a class instance, and `_mojo_type_name` answers
  "int" for an unknown tag. A `__bool__` that answers a STRUCT (Mojo's
  `Bool.__bool__ -> Bool`) is skipped, as recursing on it is a compile-time
  infinite regress (a real stdlib regression caught by `compile_stdlib.py`).
- **Class instances inside containers**: `[a] == [b]`, `a in [c, b]`,
  `sorted(vs)`, `min`/`max` compared slot ADDRESSES. `_struct_word_eq` /
  `_struct_word_lt` ask the object's `__eq__`/`__lt__` (with CPython's
  reflection, identity as the no-dunder answer), gated on the struct-tag
  registry, hooked in `_slot_eq`'s INT arm, `mojo_list_contains_int` and
  `_mojo_sort_cmp` (22, 34).
- **A method call on a word** is a runtime attribute lookup: the dyn arm no
  longer requires a NAME marked dyn (15's `players["ann"].win()`), a str-only
  method name on a dyn word asks whether the word is an instance before taking
  the string table (20's `e.title()`), and a dict read whose recorded value type
  is a class pointer is typed back to it so the call resolves statically (a
  runtime-dispatched call cannot apply a method's DEFAULT arguments, which is why
  `win(points=10)` returned garbage).
- **Inference repairs the bucket exposed**: an inherited class attribute maps to
  the BASE's `_classattr_` slot instead of minting a second global (36); a
  container literal argument types the field's ELEMENT type too, a `= None`
  default no longer vetoes that container evidence, and a store no longer
  downgrades a struct element type to the `int64_t` default (39); `_join_dict_store`
  treats a previous `int64_t` as the storage default rather than evidence (15).

Still open: `21_str_and_repr`, the default-object-repr gap recorded in
`test_gimple_runner.py` — a no-dunder class must print
`<module.Class object at 0x…>`, not the reflective field dump. The same dump
renders the compiler's own AST nodes in `--dump`/`--dump-full`, so it is a
whole-tree behaviour change that needs its own round and the owner's call on the
`.ast` baselines.

## 2026-12-03: 40 OK / 1 WRONG (18 and 24 closed; 21 remains)

- `18` (`type(zoo[0]).__name__` said "int" for an `Animal` in a mixed list):
  the struct-tag fallback passed the WORD instead of the word's TAG to
  `_mojo_type_name`, so the fallback name was derived from the pointer value
  and `mojo_word_type_name` declined to it only for a struct word. The word
  helper `_mojo_type_name_word` is the single answer now (tag, then the word's
  own kind) and it takes `mojo_read_type_tag_safe(word)`.
- `24` (`"ann" in team` said False): an untyped `__contains__(self, name)`
  parameter holds a str POINTER in an `int64_t`, and the str-list membership
  chose `mojo_list_contains_mixed_int` because the needle's C type is a word.
  `mojo_list_contains_word` classifies the word at run time (str box /
  registered str / None box / double box / int) exactly as
  `mojo_set_contains_word` does, and the word arm uses it.
- `21` (default object repr) remains: it is the owner's call on the `.ast`
  baselines (see the doc's own section).

## 2026-12-03: `21` measured against the runner — the default repr is a real decision, not a row

Attempted the CPython default (`<module.Name object at 0x...>`) for a class with
no `__repr__` and no `@dataclass`, gated on the decorator so the compiler's own
`@dataclass` AST dumps (and the `.ast` baselines) are untouched, in a scratch
worktree:

- the corpus row passes (`str(Plain(5)).startswith("<")`), and the whole corpus
  is 281 OK / 7 WRONG there;
- but `test_gimple_runner.py`'s `gimple_struct_field_dump_is_not_an_address`
  FAILS: it pins `PlainHolder(p=Q(x='b'))` / `DunderHolder(p=R(x='c'))` for
  undundered holder classes, i.e. the reflective field dump, where the change
  prints `<__main__.PlainHolder object at 0x...>`.

That test cannot be updated mechanically: the CPython-correct text contains a
heap ADDRESS, so its exact-output assertion becomes a prefix assertion and the
row loses the exact-value pin it exists for ("not a decimal address"). Changing
it is a deliberate decision about what the compiler's own `--dump` renders for
a non-dataclass struct, so it stays the owner's call. The worktree change was
NOT landed; the corpus row remains open.


## 2026-12-03 (owner-approved): `21` closed — CPython's default object repr

Owner decision: a class with no `__repr__`/`__str__` and no `@dataclass` prints
`<module.Name object at 0x...>` (CPython), not the reflective field dump. The
switch is gated on the `@dataclass` decorator, so the compiler's own `@dataclass`
AST dumps (and the `.ast` baselines) are untouched; a dataclass keeps the field
dump, which IS its repr in this backend. `test_gimple_runner.py`'s
`gimple_struct_field_dump_is_not_an_address` pinned the old dump for undundered
holders; its classes now print an ADDRESS, so the row asserts the documented
property (an angle-bracketed object, not a decimal) plus the field `__repr__`
consulted through a container. Corpus `classes/`: **41 programs, 40 OK / 1 WRONG**
(`str/repr` of `Point`/`Label`/`Plain` are all right; `39`'s row is unrelated).
