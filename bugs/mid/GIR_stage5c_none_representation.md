# GIR stage 5c: `None` is not the integer 0 (the representation decision)

Plan source: the GIR stage-5c decision. Measured 2026-11-21:

    def pick(x): print(x is None)
    pick(0)      # CPython False, compiled True   (WRONG)
    pick(None)   # CPython True,  compiled True
    def pick(x=None): print(x)
    pick()       # CPython None,  compiled 0      (WRONG)

## Why the representation is the blocker

`None` and `0` share the null word. The call site unboxes `None` on purpose
(`emit_infra.py`, `mojo_unbox_plain`): the compiler's own code tests `ptype is None` and
`x or default` by the zero word, and handing a box through once crashed the self-hosted compiler
in `strdup`. So changing the representation touches the self-hosted compiler's own paths.

## Next step (the plan's recommendation)

1. Pass the shared None box (`mojo_box_none()`) for a literal `None` argument to an
   UNANNOTATED parameter, and for a parameter default of `None`.
2. Mark such parameters DynWord (`gen._word_mark_dyn`) in the callee, and make `is None` on them use
   `mojo_word_is_none`.
3. Leave annotated `int` parameters unchanged.

## Acceptance

- The three repros above match CPython under `tools/pydiff.py`.
- `test_gimple_runner.py::test_none_argument_is_none_in_the_callee` still passes.
- The owner runs `make bootstrap` (the self-hosted compiler must still compile itself).

## DECISION (owner-delegated, 2026-11-23): how `None` is represented

The owner delegated the representation decision. This is it, and it replaces "the representation
question is still the owner's to answer" above.

**Rule: a slot's representation of `None` follows the kinds of value the slot can hold.** A slot is any
place a value lives: a local, a parameter, a struct field, a container element, or a return value.

1. **References only, plus `None`.** The slot's non-`None` values are all references (struct pointers,
   `str`, list, dict, set, bytes, generator, ...). `None` is the NULL word, exactly as today. This is
   already exact, because a live reference is never NULL. The compiler's own code (`ptype is None`,
   `x or default` over pointers) lives entirely here, so the self-hosted compiler is unaffected.
   In 5b terms the slot is `Erased(T)`; this is the writer that `Erased` has lacked.
2. **A scalar, plus `None`.** The slot's values include an int, float or bool AND `None`. `None` is the
   shared box `mojo_box_none()` and the slot is a tagged word (5b `DynWord` / `Box`). Every read of the
   slot handles the box:
   - `is None` / `is not None` / `== None` read `mojo_word_is_none`;
   - truthiness reads `mojo_truthy_word`;
   - `print` / `str` / `repr` / f-strings read `mojo_repr_boxed`;
   - a use as a number or reference unwraps with `mojo_box_word` / `mojo_box_int` first.
   A store of a literal `None` writes the box (`box_mixed_store`).
3. **No informative evidence.** Every non-`None` value is of unknown kind, for example an
   unannotated parameter that no call site informs. Nothing changes from today. Boxing unknown slots
   is what crashed the self-hosted compiler before (`emit_infra.py`'s `mojo_unbox_plain` note), so the
   default stays the current word.

**Evidence** is what is stored into or passed to the slot: literals, statically typed expressions, and,
for an unannotated parameter, the kinds of the arguments at every call site, padded defaults included.
An unannotated parameter that only ever receives references or `None` is a references-only slot
(rule 1), so a field stored from it inherits rule 1. One that receives a scalar and `None`
(`pick(0)` / `pick(None)`) is rule 2.

**What this settles in the measured cases:**
- `classes/03_none_field_later_set.py`: `session` gets `None` and an int, so rule 2: box. That is what
  the stashed step 2-3 experiment did, and it is right for this case.
- `classes/12_linked_list_nodes.py` / `13_binary_tree_inorder.py`: `next` gets `None` and
  `next_node`, whose call sites pass only `Node(...)` pointers, `self.head` (a references-only
  field) or the default `None`. That is rule 1, NULL, so no box and no change from today. The
  experiment's mistake was treating an unannotated parameter as "may be scalar"; under this rule it
  is classified by its call sites.
- Never `x == None` as `x == 0` (unchanged).

## Next slice (Sonnet): call-site evidence for the field and parameter classification

1. Find where call-site argument kinds are already collected for unannotated parameters (the
   machinery behind `_box_param_call_args` and the "passed a container at one call site and a str or
   number at another" refusal). Expose one query: `param_value_class(func, param) -> 'refs' |
   'scalar' | 'unknown'`, with `None` arguments ignored. Pin it with a test over the reductions.
2. Make `mixed_field_names(struct)` (`emit_infra.py`) use it. A field whose non-`None` stores are all
   `refs` (constructor calls, references-only fields, `refs` parameters) is NOT mixed. One with a
   scalar literal or a `scalar` parameter is mixed. `unknown` does not make it mixed (rule 3).
3. Re-apply the stashed step 2-3 experiment (store boxing plus the box-aware `is None` read) on top.
   Then add the remaining box-aware reads for a mixed field: the constructor default
   (`self.x = None` in `__init__`), truthiness, and printing.
4. Acceptance: under `tools/pydiff.py`, `classes/03` goes OK and `classes/12` and `classes/13` stay
   OK; `c_oracle check` changes C only for programs that store `None` into a scalar field (list them in
   the status entry); `test_pydiff_ratchet.py` stays green; the closure check shows no new stubs;
   stdlib-syntax shows no new failures.

## Status 2026-11-22: measured; the three repros now pass, the pool does not

Re-measured on master (`9767d4c26`):

- The three repros above match CPython: `pick(0)` prints `False`, `pick(None)` prints `True`, `pick()`
  prints `None`. `tools/pydiff.py` reports the two repro files OK, and
  `test_gimple_runner.py::test_none_argument_is_none_in_the_callee` passes. The 2026-11-21 "WRONG" readings
  are stale.
- The full corpus (`python3 tools/pydiff.py tools/pydiff_corpus -j 6`): 285 programs, OK 135, WRONG 112,
  CRASH 29, GCC 3, REFUSED 3, ERROR 2, TIMEOUT 1. Of the 112 WRONG, 65 contain the substring `None` (a
  crude count; it is not the 32-program pool the workers doc named, and the pool list is not in the tree).
- Not verified here: the mechanism the Next step describes (a literal `None` passed to an unannotated
  parameter as `mojo_box_none()`, and the `mojo_word_is_none` read). The repros pass, so something
  already handles them, but the doc has not confirmed which code path does. Owner's `make bootstrap`
  is still the acceptance check for the self-hosted compiler.

So the three repros are fixed, but the bug is not: the None-related WRONG programs remain, and the
representation question (`doc/GIR_WORKERS.md` §6) is still the owner's to answer. The doc stays open.

**Next step (measurement first):** rebuild the 65 `None`-mentioning WRONG programs' list from a fresh
`pydiff` run (`--out DIR` writes each WRONG program's two outputs), group by the first differing line,
and pick the largest group whose cause is the unannotated-parameter path. That group is the slice.

## Status 2026-11-22 (second round): the largest WRONG group is a field slot, and two pipelines disagree

Grouping the 112 WRONG programs by their first differing line (`pydiff --out`): the largest group is
`None` printed as `0` (about 19 programs, e.g. `classes/03_none_field_later_set`, `flow/13_return_tuple_unpack`).
The 2026-11-21 reading "compiled True" is gone; these are all `None` -> `0`.

**Reduction.** The minimal shape that reproduces through the gimple runner (`compile_mojo_to_gimple_exe`,
the path `pydiff` and the test suite use):

```python
class C:
    def __init__(self):
        self.s = None
    def open(self, x):
        self.s = x          # the field is now an int slot
    def take(self):
        r = self.s
        self.s = None       # a None store into that int slot
        return r
c = C()
c.open(42)
print(c.take())             # CPython: 42
print(c.take())             # CPython: None, runner: 0
```

**Two pipelines disagree.** `python3 fire.py run <file>` prints `None` for the same program, while the
runner prints `0`. So the runner path is the one that is wrong, and `fire.py run` is right for this shape
(the difference is consistent with the link-mode vs inline split in CLAUDE.md's verification notes). The
corpus program `classes/03_none_field_later_set.py` passes under `fire.py run` and is WRONG under `pydiff`.

**Mechanism (measured in code, not yet changed).**
- `emit_infra.py` (`box_mixed_store`, around line 4884) boxes a literal `None` with `mojo_box_none()`,
  but only for a slot that the inference has classified as MIXED (box-holding).
- The field `self.s` is inferred `int64_t` from `self.s = x` (an unannotated parameter receiving an int)
  and is not widened to mixed by the later `self.s = None` store. The `'none'` kind
  (`infra_infer.py` `_param_value_binding_kind`, line ~1862) is accepted for parameters but does not
  widen a struct field slot.
- So the store writes the NULL word, and the word read back prints `0`.

**Next step (one measured change):** find where a struct field's type is joined across its stores
(the field-type inference that fills `struct_field_types` for `self.<name> = <value>` assignments), and
make a `'none'` store join a word-typed field into the mixed (box-holding) kind, the same way a parameter
rebinding to `None` is already accepted. Acceptance: the reduction above prints `42` and `None` under the
runner, `pydiff` on `classes/03_none_field_later_set.py` is OK, and the oracle stays byte-identical
everywhere else (the change alters C only for classes that store `None` into a word field, so it should
change the C of only those programs; confirm the changed set by hash).

## Plan (sixth-round planning output, 2026-11-22): the field-level box

Read in code, not yet changed. The box decision for a name is `ginf.mixed_box_name(gen, name)`
(`mojo/backend_gimple/emit_infra.py`, ~line 4857): a name is box-holding if it is in
`mixed_scalar_locals` (bound to more than one scalar kind), `mixed_value_locals`, `boxed_param_names`,
or `tagged_mixed_name`. Stores go through `box_mixed_store` (emit_infra ~4915) and reads by kind.

The reduction's field `self.s` has NO such classification. Its type comes from
`module_gen.py` (the `struct_field_types` writers around lines 8309, 8553, 8645), where the
`can_override` rule only widens `int`->pointer and self-struct pointers; a `None` store never joins
the field. A store `self.s = None` (MemberExpr target, `emit_stmts.py` ~1536-1560 handles only IdentExpr
targets) therefore writes the NULL word, and a read `r = self.s` gives `r` a single kind, so
`mixed_scalar_locals` never sees a second kind.

Steps, each a separate measured change:

1. **Field join.** In `module_gen.py`, when a class's stores into `self.<f>` include a `None`
   literal and an int/str/float store, record the field as mixed (a new `mixed_field_names(struct)`
   next to `mixed_box_name`, in emit_infra.py). Pin it with a test that asks the predicate for the
   reduction's `C.s`.
2. **Store.** In `emit_stmts.py`'s MemberExpr store path (the attribute arm; find it by the
   `FRAME_SETTABLE_IDS` / `mojo_frame_set_attr` neighbourhood, ~line 1500), call
   `ginf.box_mixed_store` when the field is mixed, exactly as the IdentExpr arm does at ~1742.
3. **Read.** A read of a mixed field (`self.s` as an expression, `_quick_type` / `lower_expr`
   for MemberExpr) returns the box word, and the local it binds to (`r = self.s`) is added to
   `mixed_scalar_locals` by the same per-function walk that already adds names bound to two kinds.
4. **Acceptance.** The reduction prints `42` and `None` under the runner; `pydiff` on
   `tools/pydiff_corpus/classes/03_none_field_later_set.py` is OK; the byte-identical oracle is
   unchanged for every program that stores no `None` into a word field (confirm with
   `c_oracle check`, which will list the changed programs; they should be exactly the
   None-into-word-field ones).

This is a multi-file change to the compiled path. It needs the full stdlib compile and the closure
check after it lands, and it changes C for the programs listed above, so it is not a one-slice
change. The steps above are ordered so step 1 can land alone as measured infrastructure.

**Step 1 landed (2026-11-22):** `mixed_field_names(struct)` in `mojo/backend_gimple/emit_infra.py` (next
to `mixed_box_name`) returns the fields that receive a `None` literal and a scalar literal across a
struct's methods, through nested blocks. `test_gimple_mixed_field_names.py` pins five cases (the
reduction gives `{s}`; None-only, int-only and non-literal stores give none; a store inside `if` counts).
No caller yet, so no C changes: `c_oracle` is identical on 285 C and 13 C++ programs, and
`--closure` reports no new stubs (3 == 3). Steps 2 to 4 (the store, the read, the acceptance) are not
done.

**Step 2 experiment (2026-11-22, measured, stashed, not landed).** Boxing a literal `None` stored into a
word-typed field of the owning struct (owner from the receiver's `var_types` type, the field from
`struct_field_types`), and counting non-literal stores as evidence of a second kind:

- The reduction (`self.s` set to 42 in one method, `None` in another, read back through a local) prints
  `42` and `None` under the runner. The store alone is enough for that shape.
- The corpus program `classes/03_none_field_later_set.py` still differs. The field read sites are not
  box-aware: `c.session is None` and `c.session is not None` answer from the word, not the box, and the
  constructor default `self.session = None` in `__init__` is a struct-initialiser write that the store arm
  does not see (the field starts as 0). Printing a field's box is also not yet a `None`.

So steps 3 and 4 are not optional: every read of a mixed field (`is None`, printing, the constructor
default) has to answer from the box, or the store change makes some programs worse. The experiment is
`git stash` entry "stage 5c step 2 experiment" (diff also saved in the session scratchpad). Next step: the
constructor default and the `is None` read, measured one at a time against the same runner check.

**Steps 2 and 3 measured together (2026-11-22, stashed, not landed).** The store arm (boxes a literal
`None` into a word-typed field of the owning struct) plus a box-aware `is None` read of such a field
(`mixed_field_read` in emit_infra, used by `_lbt_boxed_none_compare` in emit_exprs):

- The reduction prints `42` / `None` (runner SAME). The corpus `classes/03_none_field_later_set.py` goes
  WRONG -> OK.
- Byte-identical oracle: only the four class programs that store `None` into a word field change C
  (03, 12, 13, 32), as intended.
- But `classes/12_linked_list_nodes.py` and `classes/13_binary_tree_inorder.py` go WRONG -> CRASH
  (`AttributeError: value`). Their `next` field is word-typed and receives `None` and a struct POINTER
  (`self.next = next_node`, an unannotated parameter). The box-aware `is None` read then asks the runtime
  for a box kind on a pointer. The "may be scalar" evidence the predicate uses for an unannotated
  parameter cannot tell a scalar from a pointer, so it marks a pointer-linked field mixed.

So this change cannot land as is. It needs a type fact the predicate lacks: whether a non-None store is a
scalar or a struct pointer (the struct field table `struct_field_types` distinguishes only a `Node *`
field, and the `next` field here is word-typed). The experiment is stashed (`stash@{0}`, diff in the
session scratchpad). Next measured step: find where a parameter's scalar-vs-pointer kind is known at the
field store (the constructor's argument binding), and make a pointer-valued store exclude the field from
mixed. Re-measure 12 and 13 against the runner before any landing.

**Second measurement of the step 2-3 experiment (2026-11-22).** `classes/12_linked_list_nodes.py` under
the runner: the first line matches, then `LinkedList.to_list` goes wrong. `LinkedList.head` holds
`None` and the struct pointer from `Node(value, self.head)`; the constructor-call store is a pointer
(syntactically known), so it could be excluded, but `Node.next` is assigned an unannotated parameter
(`next_node`, default `None`) that can hold a pointer. Excluding constructor calls alone does not fix 12.
The runtime `mojo_word_is_none` already answers 0 for a non-box pointer, so the earlier "AttributeError"
is the wrong answer reaching a later dereference, not a runtime fault. The remaining fact needed is what
an unannotated parameter holds at each call site, which is a call-site (interprocedural) question.
The experiment is stashed again (`stash@{0}`).


## Status 2026-11-23 (Sonnet): the call-site classification and the mixed-field box landed

Implements the "Next slice" steps 1-4 of the DECISION. The stash experiment was not visible from the worktree, so
it was re-implemented from the description above.

**Landed.**
- `emit_infra.collect_param_value_obs` (called from `module_gen.gen_module_impl` after the constructor/method
  contract passes) walks every call site of this module (free functions, `recv.method(...)`, `Struct(...)` as
  `Struct___init__`; receivers resolved as the method-observation passes do, plus a syntactic `x = Struct(...)`
  binding, because module-level code is not typed yet at that point) and records, per unannotated parameter, a
  bitmask of the argument classes: refs / scalar / unknown. `None` arguments are skipped; an omitted argument
  contributes its declared default (a `= None` default contributes nothing); a spread makes every parameter unknown.
  Up to three rounds, each into a fresh table, so a forwarded parameter or a field stored from one settles.
  `param_value_class(gen, callee, param)` is the query (`'refs' | 'scalar' | 'unknown'`; callee key is the bare name,
  `Struct_method`, or `Struct___init__`). `value_class_of` is the one classifier for an expression: scalar literals
  and their `-`/`+` forms are scalar; str/list/dict/set/tuple literals, `self`, and `Struct(...)` calls are refs;
  a name is its parameter class, else its inferred type (`double` scalar, any pointer type refs, the `int64_t`
  default unknown); `x.f` is the owning struct's `field_value_class`. Everything else is unknown.
- `mixed_field_names(struct, gen=None)`: mixed iff the field gets a `None` store AND a scalar-class store. A
  str/list literal, a constructor call, a refs-only field or a `refs` parameter is NOT scalar, and `unknown` is
  silence. Without `gen` (the structure-only unit test) parameters are unknown, so only literal stores count.
  `mixed_field_read(gen, struct, member)` is the cached emission-time query; it answers only for structs the module
  itself defines (see the limitation below).
- Store: a literal `None` stored into a mixed word-typed field writes `mojo_box_none()` (`box_word_value`), in the
  MemberExpr arm of `_gen_stmt_AssignStmt`. That arm also covers the constructor default `self.x = None`.
- Read: a field read of a mixed field is marked a Box with the new `FLAG_MIXED_FIELD` (`valueinfo.mark_mixed_field`,
  `GimpleGen._word_is_mixed_field`). The existing box machinery then gives the box-aware truthiness
  (`mojo_truthy_word`) and print/str/repr/f-string (`mojo_repr_boxed`); `_lbt_boxed_none_compare` takes the flag as
  its "box-holding" signal so `is None` / `is not None` / `== None` read `mojo_word_is_none`. Arithmetic on such a
  read is excluded from the kind-select (`_kind_arith_operand`): it holds an int or the None box, never a float
  box, and the select form produced a gcc type mismatch.

**Measured.**
- Reduction (class `C` with `self.s`): prints `42` then `None` under `pydiff`. Saved as
  `tools/pydiff_corpus/classes/41_none_field_reset.py`.
- `pydiff` on 03: WRONG -> OK. 12 and 13: WRONG at the start commit and WRONG now, with identical output apart
  from heap addresses (not worse; their C is byte-identical to the start commit, so the `next` field is correctly
  classified refs-only and left alone). `classes/32_builder_chaining.py` also goes WRONG -> OK.
  `tools/pydiff_ok.txt` gained 03, 32 and 41; `test_pydiff_ratchet.py`: 113 listed programs, 0 failures.
- `c_oracle check --base be9e0b706`: C differs for exactly 03, 32 and 41, each a program that stores `None`
  into a field that also receives a scalar (03: `session` gets `None` and the `open(42)` argument; 32: `limit`
  gets `None` and an int from a call site; 41: the reduction). 283 programs and all 35 coroutine C++ companions are
  byte-identical.
- `c_oracle check --closure`: no new stubs (4, base 4); the corpus C differences are the same three programs.
- `stdlib-syntax` (`compile_stdlib.py`): `FAILED: 0 (0 expected, 0 unexpected)` before and after.
  `test_gimple_lint.py`, `test_type_string_ratchet.py`, `test_gimple_mixed_field_names.py` pass.
  (`test_gimple_mixed_field_names.py` now also runs five end-to-end call-site cases through the real pass.)

**Limitations and what remains.**
- Only a struct defined in the module being compiled is mixed-aware. The decision rests on call sites, and the
  defining module's compile sees only its own; an importer reading the same field with another decision would read
  a box as a bare word. A cross-module scheme needs the decision published by the defining module (a per-struct
  export next to `struct_field_types`); until then a mixed field read from another module keeps the old word read.
- A mixed field stored into a dict/list container: `{"k": c.s}` still prints `0` where CPython prints `None`
  (the container store unwraps the box); `[c.s]` prints correctly.
- The kind of a plain local (`x = 5`) is unknown to `value_class_of` (the `int64_t` default is also the "cannot
  tell" type), so `c.put(x)` with an int local is silence, not scalar evidence. Wiring the `_confident_scalar_locals`
  proof in would widen the scalar side.
- The None-related WRONG programs in the pool other than these (65 at the 2026-11-22 count) are not re-measured
  here, so the doc stays open. Next measurement: rerun the corpus, regroup by first differing line.

## Status 2026-11-27 (local scalar evidence, commit adb949f27)

Wires the `_confident_scalar_locals` proof the 2026-11-23 entry named as the
remaining gap: `value_class_of` now consults a new `gen._pv_local_scalar_kinds`
table (built inside `collect_param_value_obs`, keyed per caller key) so a local
bound once to a provable scalar (`x = 5`) yields `'scalar'` instead of the
`int64_t` "cannot tell" default. A call site `c.put(x)` over such a local is
therefore scalar evidence, so the field joins None+scalar into the boxed
`'mixed'` word slot rather than staying refs-only.

**Measured.** `compile_stdlib.py` 610/610 PASSED, 0 unexpected; `stdlib_dylib_ratchet.py`
clean; `c_oracle check` byte-identical C on 286 programs + 35 C++ companions;
`test_gimple_runner.py` 688 passed / 0 failed (None/mixed/box/tagged/pick/optional/field
selection); `test_pydiff_ratchet.py` 139 listed, 0 failures; `test_gimple_mixed_field_names.py`
0 failures; `test_type_string_ratchet.py` counts 0; `test_type_lattice_predicates.py`
0 failures. `pydiff` still has `classes/03`, `32`, `41` OK.

**Still open.** Cross-module mixed-field export; container store unwrapping
(`{"k": c.s}` prints `0`); the larger None-mentioning WRONG pool is not
re-measured; owner runs `make bootstrap` (self-host) as the acceptance check.

## Status 2026-11-27 (container store + mixed-field parameter tagging)

Closes the "container store unwrapping" limitation this doc's previous entry named, and the
parameter-tagging gap that made the same shape (`c.put(None)`) still print `0`.

**The dict store asks the box.** A mixed-field read (`c.s` beside `None`) is an `int64_t` word whose
kind only the runtime knows, so `{'k': c.s}` and `d['k'] = c.s` went through `mojo_dict_set_int` with
slot kind 0: the box's own address was stored as an integer and every reader said `0` (or the address,
for the scalar half). Four runtime stores now take the kind from the box, the inverse of the existing
`_dict_slot_boxed` read: `mojo_dict_set_word` (`_dict_box_slot_kind`: a box's kind decides the slot —
'd'->1, 'p'->2, 'b'->3, 'n'->4; a non-box registered string pointer keeps kind 2), plus its `_kw`,
bytes-key and `d[None] = ...` twins. `emit_dict_int_value_store` and `emit_dict_none_key_store` emit
them for a box-holding word. `is_box_word_expr` moved from `emit_exprs.py` to `emit_infra.py` so the
dict store and the tuple literal share ONE spelling with the list literal and the arithmetic test.

**A parameter stored into a mixed field is the tagged word.**
`emit_infra.collect_mixed_field_param_names` records the UNANNOTATED scalar parameters stored into a
mixed field of their own struct (`self.<f> = <param>`), and
`module_gen._gmh_record_param_box_names` merges them into `_param_box_names` (call-site half) after the
call-site value table exists. `_reset_func`/`boxed_param_names` take the same set as
`mixed_field_params` (body half), so `c.put(None)` reaches the callee as `mojo_box_none()` instead of
the bare 0 and `self.s = x` stores the box through.

**Measured.**
- `/tmp/matrix.py` (dict literal / subscript store / comprehension / append / set / tuple / f-string /
  str, each for a 42 and a None value), `/tmp/mixed.py`, `/tmp/test_mixed_container.py`,
  `/tmp/boxed.py`: all four `pydiff` OK. `classes/03`, `32`, `41` stay OK; `classes/04` and `38`
  remain WRONG for the separate return-value reason below.
- `compile_stdlib.py`: 610 PASSED, 0 FAILED (0 unexpected). The first run of this change had 2
  unexpected philox failures: the new tuple-literal arm fired on a merely-DYNAMIC word
  (`hi, lo = (hilo[1], hilo[0])`), boxing a `uint32` element and making `_counter[1] += hi` add a box
  address (GIMPLE type mismatch). The arm now passes `include_dyn=False`; a real box / tagged word /
  mixed-field read still counts, and `(c.s,)` over `None` still prints `(None,)`.
- `tools/stdlib_dylib_ratchet.py`: 0 modules fell back to source, 0 symbol-collision exclusions,
  every `_std_` symbol defined and the dylib loads.
- `c_oracle check`: 7 of 286 programs differ (03, 32, 38 and 41 None-related; `containers/23`,
  `flow/29`, `params/13` were already different at HEAD — each has the same pydiff verdict as at HEAD,
  so none is a regression from this change). All 35 coroutine C++ companions identical.
- `test_pydiff_ratchet.py`: 139 listed, 0 failures. `test_runtime_header_scan.py`: 84/84 (the four new
  declarations + `fire_runtime_c_kb` are synced in FORMAL.md/build_stdlib_dylib.py/formal). Header
  census total 1006, box 547, word 459.
- `test_gimple_runner.py`: 688 passed, 0 failed.

**Still open.**
- **Return-value slots** (the DECISION's fifth slot): CLOSED 2026-11-27 — the arm evidence is
  `value_class_of` plus `mixed_field_read`, and a method whose body falls off its end is the same
  rule-2 slot (`_gmp_collect_boxed_return_names`; `classes/04`, `38` and a returned mixed field are
  OK). The text below describes the state that round found: a function/method whose arms are `None` and a
  scalar reached through a FIELD or SUBSCRIPT (`return self.x`, `return self.entries[-1]`), or a
  method with only an implicit `return` (`Inventory.add`), still spells `None` as the bare 0, and the
  caller prints `0`. `_return_arms_are_int_or_none` accepts only a literal/comparison/IdentExpr scalar
  arm. Minimal repro `/tmp/retnone.py`: `C.get` prints `0` where CPython prints `None`; the free
  function `pick` (literal arm) is already right. This is what keeps `classes/04` and `38` WRONG.
  Next step: extend the arm evidence with `value_class_of` (a `MemberExpr` via `field_value_class`, a
  `SubscriptExpr` via the container's element kind), and mark the call result a box word so
  `print(x)`/`x is None` dispatch by kind; plus a method whose body has no `return <value>` but whose
  callers print the result.
- Cross-module mixed-field export (unchanged): `mixed_field_read` answers only for the module's own
  structs.
- The rest of the None-mentioning WRONG pool is not re-measured (a full-corpus run was not part of
  this round's verification).
- Owner runs `make bootstrap` (the self-hosted compiler must still compile itself) as the acceptance
  check.

## Status 2026-11-27 (return slots, method-literal params, list-slot reads)

Closes the three gaps the previous entries named, and is the 5c base Stage 4
builds on.

**Return-value slots.** New pass `module_gen._gmp_collect_boxed_return_names`
runs after the call-site value table and records, per body, a function/method
whose return slot holds a proven scalar AND `None`. The scalar arm is read
through the ONE classifier `value_class_of`; the arms it could not see before
now count too: a field (`return self.x`), a container element (`return
self.items[-1]`, `items.pop()`), `min`/`max`, a comparison, `not`, `/`, a
scalar binary expression, a scalar ternary, and the scalar builtins
(`len`/`int`/`float`/`bool`/`abs`/`ord`/`hash`/`id`/`round`/`sum`).
`body_may_fall_off` makes Python's fall-off-the-end a `None` arm, and
`gen_func` / `_gen_struct_method` emit the `return mojo_box_none()` epilogue
for it (not for `main`: its return value is the process exit code). A call
whose result is a tagged word is marked in `_lower_struct_method_call` and
kept by the bind (`_call_tagged` now keys on the value's bind tag, so a METHOD
call is covered like a free function).

**A void call used as a value is `None`.** `emit_infra.call_is_void` asks the
registered return type of the callee (free function or method) without
re-lowering; `lower_expr`'s CallExpr arm replaces the placeholder `int` 0 with
`mojo_box_none()`. A bare statement call does not pass through there, so no
box is allocated for a value-discarding call.

**A method parameter receiving a `None`/bool literal is tagged.**
`_pv_collect_tagged` walks the same method call sites `_pv_resolve_callee`
already resolves and records `{callee/param}` for a `None`/`True`/`False`
argument; `collect_mixed_field_param_names` merges it into the tagged set.
`_gmh_record_param_box_names` writes the name into `_inferred_param_types`
under BOTH the `<Struct>_<method>` key and the bare method name
(`_param_ctype` reads the latter), and `_gen_struct_method` overrides the
frozen `hardcoded_params` slot, so `def push(self, item)` is declared
`int64_t` and the call site boxes each argument by its kind.

**List slots read back as their value.** A struct field whose list carries a
per-slot kinds row is recorded in `_field_slot_kinds`
(`note_field_slot_kinds` at the append sites) and every later read of it is
marked slot-kinded in `_lower_MemberExpr`, so `self.items[-1]` takes the
`mojo_list_get_boxed` arm. `mojo_list_pop_at_boxed` + `_kinds_remove_byte` do
the same for `lst.pop(i)`: the popped value carries its kind and the kinds row
shifts with the data (it previously indexed the removed slot's neighbours by
their predecessor's kind).

**Stage-4 front load.** Every new read of a type table passes the RAW value
(`var_types` / `struct_field_types` / `func_return_types`) to a `TypeLattice`
predicate, with no `_as_str` in between. So when Stage 4's
`mojo/ir/types.py::spelled`/`type_named` accept a `Type` and the tables start
holding one, the 5c code needs no edit; and no raw string comparison was
added (the `test_type_string_ratchet.py` counts are unchanged).

**Measured.**
- `/tmp/ret2.py` (free function and two structs, int and str fields, binds and
  direct prints), `/tmp/ret3.py` (`len`, a field arithmetic arm, a comparison
  arm), `/tmp/matrix.py`, `/tmp/boxed.py`, `classes/10_stack_class.py`,
  `classes/38_method_returns_none_and_list.py`, `classes/03`, `32`, `41`:
  all `pydiff` OK.
- `params/32_implicit_none_return.py` now differs only in
  `type(...).__name__` (`<type>` where CPython says `int`/`NoneType`), which
  is the `type()` builtin's own limitation, not a `None` value.
- `params/09_empty_vs_full_list.py` (`return best`, a local bound from
  `items[0]`) and `flow/12_early_return_loop.py` (`return w`, a for-loop
  target; `contains_zero([None, 1])` / `[1, 0.0, 2]`): OK. The latter needed
  `mojo_box_eq` (`None == 0` is False, `0.0 == 0` is True, a str box by
  content) because the generic operand conversion flattened the None box to 0
  and kept a double box as its address.
- `params/12_return_str_or_none.py` (`return parts[0]` / `text[-1]` beside
  `None`): OK — a subscript of a LOCAL container is now scalar evidence for
  the return slot.
- `strings/13_str_format_positional.py` OK, `strings/17_str_repr_bool_none.py`
  OK: `"{}".format(None)` / `format(True)`, `bool(None)`, `repr(None)` /
  `'%r' % None`, and `None` selected by `and`/`or` are the shared box / the
  right bool spelling. A local `x = None` followed by `not x`, `bool(x)`,
  `x and 3`, `x or 7`, `True and x` is OK; the same at MODULE level is not
  (module globals are excluded by the decision rule).
- `classes/04_list_field_append.py`: its `None` lines are now correct; the
  remaining diff is the mixed int/str LIST repr (`['1', 'two', ...]`) and the
  `count_strings` that follows from it — a mixed-parameter value-kind gap
  (rule 3 / the 5b mixed-container refusal), not `None`.
- `test_pydiff_ratchet.py`: 139 listed, 0 failures.
  `test_runtime_header_scan.py`: 84/84 (header 898, box 549, total 1008).
  `test_type_string_ratchet.py` / `test_type_lattice_predicates.py`: 0.
- `compile_stdlib.py`, `test_gimple_runner.py`, `c_oracle check` and a full
  corpus run: on the committed tree, reported with the commit.

**Still open.**
- ~~`dict.get(k)` on a DOUBLE value domain keeps its `double` miss (0.0): the
  local bound to it is inferred `double`, and boxing the miss without migrating
  those readers handed them the box address, so that arm was reverted and the
  item stays open. The container value domain's `.get` miss is likewise
  open.~~ CLOSED: double domain in `febff74f9`, container domain in
  `be9844ab3`/`ca4591884` (the last Status entries).
- A nested function / lambda whose arms are `None` and a scalar
  (`funcs/05_two_stacks_no_sharing.py`, `funcs/07_lambda_in_list.py`): the
  return pass walks the module's top-level functions and struct methods, not
  lifted closures.
- Cross-module per-file (`do_imports=False`) mixed fields: the inline
  (`fire.py run`) path handles a literal and a parameter store in two modules
  correctly (measured with `/tmp/xmod`), but the per-file path cannot link the
  sibling in the test harness, so the limitation is unmeasured there.
  MEASURED 2026-11-27 with a two-unit link+run fixture; see the last Status
  entry for the three findings and the implementation guide.
- Owner runs `make bootstrap` as the acceptance check.

## Status 2026-11-27 (pool re-measurement: the None group is down to four)

Grouping the corpus by the first differing line (the doc's own measurement
recipe, `pydiff --out` + first-difference), the `want=None / got=0` group went
from **13 programs to 4** across this round:

- fixed by the return-slot pass and its evidence widening:
  `classes/03`, `10`, `32`, `38`, `41`, `params/09`,
  `12_return_str_or_none`, `32_implicit_none_return` (only
  `type(...).__name__` remains), `flow/12_early_return_loop`;
- fixed by the bool/and-or/format/ternary reads: `strings/13`, `17`,
  `funcs/30`'s `op_div` line;
- fixed by the lifted-closure tagged-return channel (next section):
  `funcs/05_two_stacks_no_sharing` (nested `pop` through
  `make_stack` -> tuple -> unpack -> call).

The three remaining `None -> 0` programs, each a distinct architectural gap
rather than the field/parameter/local slot this doc settled:

1. `funcs/07_lambda_in_list.py` — the None line is now right; the remaining
   diff is that the untyped callable parameters are inferred `char *` from one
   string call site (`apply_all(ops[:1], "x", "y")`), so `a + b` at the int
   call site concatenates NULL pointers. The mixed-parameter value-kind gap
   (rule 3 / the 5b mixed-container refusal), not a `None` representation.
2. `classes/12_linked_list_nodes.py` — `Node.value` is an untyped constructor
   parameter chain (`push_front(value)` -> `Node(value, ...)`), the same
   mixed-parameter gap, not a `None` representation.
3. `params/31_varargs_sum.py` — a `None` in a `*args` pack: the pack coerces
   every extra argument to `int64_t` and appends it as an int slot, so the
   callee reads `args[0]` as 0.

A second rendering gap, `None -> []` (3 programs: `flow/02_and_or_operands`,
`flow/16_bool_and_or_chain`, `flow/34_none_then_list`): a `None` selected by
`and`/`or` into a CONTAINER-typed slot is the NULL pointer (rule 1, correct),
but the list repr helpers render a NULL list as `[]`, not `None`.

None of these is the field/parameter/local slot representation this document
is about; each is its own modelling project. The owner's `make bootstrap` is
still the acceptance check for the self-hosted compiler.

## Status 2026-11-27 (the lifted-closure tagged-return channel)

A nested `def`/lambda now gets the same return-slot decision as a module
function: `_gmp_collect_boxed_return_names` runs over `_all_closures` (after
`_gmp_discover_closures`) and records the lifted name in `_ret_boxed_names`.
The callable VALUE created from such a body records the fact
(`_bound_method_tagged` / `_callable_tagged`); the fact then travels

- through a factory's return (`_return_bound_method_tagged` /
  `_return_callable_tagged` / `_return_slot_tagged`),
- through a name binding (`carry_value_info`,
  `carry_callable_ret_from_call`),
- through a tuple literal's per-slot flag (`_tuple_slot_tagged`) and the
  unpack that binds the names,
- through a container store (`_container_callable_tagged`, recorded by
  `note_container_callable_ret`) for `ops[3](...)`,

and the three call-through-a-value paths mark the result a tagged word.
`funcs/05_two_stacks_no_sharing.py` (the nested `pop` returning None or an
element) goes WRONG -> OK. the list `.append` now asks the ONE box-word
predicate (`is_box_word_expr`, which includes a dyn word) instead of
`_word_may_be_box`, so an appended callable result keeps its kind.

Measured: `classes/03`, `10`, `38`, `/tmp/ret2`, `/tmp/ternnone`,
`/tmp/matrix` stay OK; `test_pydiff_ratchet.py` 139/0. The corpus and
`test_gimple_runner.py`/`compile_stdlib.py` re-runs are reported with the
commit.

## Status 2026-11-27 (mixed-kind parameters; None as a NULL container)

**The mixed-kind unannotated parameter is the tagged word.** `value_class_of`
returns `'mixed'` for a parameter whose call sites pass BOTH a scalar and a
reference (and `field_value_class` for a field stored from one, or from both
kinds). This is evidence of more than one kind, not rule 3's silence (that is
`'unknown'`, no evidence). `_pv_bits('mixed') = REPS|SCALAR` so a forwarded
parameter carries the answer; `_pv_collect_round` records no call-site kinds
for ANNOTATED parameters (the annotation is the decision).
`collect_mixed_field_param_names` merges every observed mixed key, so the call
site boxes each argument by kind and the body gets the name from
`mixed_field_params` (`gen_func` now passes it too, as `_gen_struct_method`
already did). `mixed_field_names` treats a `'mixed'` store — including a store
of a tagged parameter — as mixed even without a `None` store, so the field's
reads (list append, print, repr) dispatch by kind. A mixed field whose
DECLARED C type is a pointer (usage inference from one call site) is read as
`int64_t` and marked, and the store is coerced through `_to_int64`.

Also in this round:

- `value_class_of`'s local-scalar table: a `'str'` binding is a REFERENCE, not
  'scalar' (the table stores 'int'/'double'/'str'); calling it scalar made
  `rename(s)`/`rename("")` look mixed and boxed a string parameter.
- `_pv_bind_local_structs` follows `cur = self.head; cur = cur.next` to the
  struct a constructor store created, so `cur.value` resolves its owner.
- a `*args` parameter is slot-kinded (`_reset_func`); a `None` argument in the
  pack is appended as the shared None box, and a function returning `args[0]`
  counts that element as possible None.
- a struct constructor boxes a tagged `__init__` parameter (`Point(x, None)`).

**`None` as a NULL container prints `None`.** A NULL list/tuple repr renders
`"None"` (a refs-only slot's None is NULL; an empty list is never NULL), and
an `and`/`or` None short-circuit only stores the box when the joined result is
a WORD. A container/str pointer beside a different pointer kind is a word of
unknown kind. `lst.append(None)` stores the None box under its slot kind.

**Measured.** `classes/12_linked_list_nodes` WRONG -> OK,
`params/31_varargs_sum` WRONG -> OK, `flow/02_and_or_operands` OK,
`flow/34_none_then_list` OK, `classes/21_str_and_repr`'s SIGSEGV gone (its
remaining diff is the default-object repr for a methodless class, not None);
`params/37_immutable_arg_rebind`, `classes/03`, `10`, `38`, `funcs/05` and
`/tmp/ret2`, `/tmp/matrix` OK; `test_pydiff_ratchet.py` 139/0; runtime header
scan 84/84; the mixed-field test's "both kinds" case now expects `'mixed'` and
the field (the old rule-3 expectation). The full corpus/runner/stdlib re-runs
are reported with the commit.

## Status 2026-11-27 (double-domain `.get`; corpus 157 OK)

**The double-domain `dict.get` miss is the None box, with its readers.**
`_ldm_get`'s no-default boxed read now covers a DOUBLE value domain (the box
carries `'d'`), `dict_get_call_is_tagged` no longer excludes it, a local bound
to such a `.get` is declared `int64_t` (the assignment hint override) and
`tagged_next_bind_name`'s `.get` arm keeps the box, and a boxed word handed to
a `double` parameter is unboxed with `mojo_box_double` — both in `_emit_call`'s
coercion and in the libm module-member path (`math.sqrt(d.get(k))`).

Measured: a focused program (local `x = d.get(k)`: hit, miss, `x is None`,
`print(x)`, `x + 1`, `math.sqrt(d.get(k))`, `math.sqrt(x)`, `float(d.get(k))`,
`d.get(k, 0.0)`) is OK. `test_pydiff_ratchet.py` 139/0; type/runtime ratchets 0.

**Corpus on the previous commit (`4cbcce216`):** 286 programs — OK **157**,
WRONG 107, CRASH 15, ERROR 2, GCC 2, REFUSED 3 (the run before the mixed-kind
parameter work was OK 150/WRONG 114/CRASH 16). The None-as-`0` group is down
to two (`funcs/07_lambda_in_list` — its None line is right, the remaining diff
is the untyped callable parameters inferred `char *` from one string call
site; `classes/12_linked_list_nodes` — now OK; `params/31_varargs_sum` — now
OK). `flow/02` and `flow/34` (`None -> []`) are OK.

**Still open.**
- ~~A CONTAINER value domain's `.get` (`dd.get("a")["n"]`) returns the
  container type but its readers lose the inner value metadata (`object is
  not subscriptable`), and the hit prints as its address. A separate slice.~~
  CLOSED 2026-11-27 (commit `be9844ab3`; see the last Status entry).
- Cross-module per-file (`do_imports=False`) mixed fields: unmeasured (the
  inline `fire.py run` path handles a literal and a parameter store in two
  modules correctly); the test harness cannot link a sibling import in the
  per-file path.
- `test_gimple_runner.py` / `compile_stdlib.py` / the corpus re-runs on the
  final commit are the closing evidence.

## Status 2026-11-27 (a None in a returned tuple survives; double-domain `.get`)

**A `None` in a returned tuple.** `_list_literal_slot_kinds` keeps a `None`
element's kind as `'none'` (it folded to `'int'`), `_returns_kinds_valued`
records the kinds even when every slot is None (`return None, None`), and
`_tuple_elem_value` reads a `'none'` slot boxed. The unpack marks such a
target (`_tuple_none_targets`), so the bind keeps the box instead of
`mojo_unbox_plain`-ing it to 0. `params/35_tuple_with_none_items.py` is OK;
`params/13_return_tuple_unpack.py`'s None lines are OK (its last line is a
tuple slot-kind corner on `swap(None, 0)[0] is None`).

**The double-domain `.get`** (previous entry) is verified with its readers.

Also fixed, both found as runner regressions from the mixed-kind/`*args`
work: `_float_param_arith` materialises a non-word operand as an `int64_t`
temp before the integer answer (`a[0] * 2` beside a tagged word emitted
`int64_t * int`, a GIMPLE type mismatch), and `mojo_list_get_boxed` raises
IndexError for an out-of-range index like the checked accessors (`lambda *a:
a[0]` on an empty pack).

## Status 2026-11-27 (container value-domain `.get` closed; cross-module per-file measured)

### Container value domain (commits `be9844ab3`, `ca4591884`) — closed

`dict_value_kind` (`mojo/middle/exprtypes.py`) answers a container-valued
expression (`{'a': {'n': 1}}`, `{'a': [1, 2]}`, `{'a': {3}}`) with its own
pointer type instead of `None`, so `_dict_val_of` reports the domain and
`_ldm_get`'s container arm returns the container ctype with the dict's
`_dict_val_types` / `_dict_nested_val_types` carried onto the result temp.
`dd.get("a")["n"]` is a dict subscript again (it raised `object is not
subscriptable` as an int word) and the hit prints the container, not its
address. The generated `_mojo_repr_dict` / `_mojo_repr_set` /
`_mojo_repr_list` render a **NULL** container as `None` (a real empty
container is non-NULL and still prints `{}` / `set()` / `[]`), which is what
makes `.get(k)`'s miss print `None`.

Pinned as `tools/pydiff_corpus/containers/41_dict_get_container_values.py`
(OK under `pydiff`): dict/list/set value domains × hit / miss / `is None` /
`print` / `len` / subscript. `test_pydiff_ratchet.py` 139/0, the type and
runtime ratchets 0, runtime header scan 84/84.

~~Residual, measured and NOT a regression: a BYTES value domain is still
unreadable through `.get` (`d = {"a": b"xy"}; print(d.get("a"))` spells the
pointer, and `len(d.get("a"))` is its address length). It did so before this
change too (its old domain was the `int64_t` default); `_ldm_get`'s container
arm has no bytes reader, so `dict_value_kind` deliberately does not claim
bytes as a container and the `exprtypes` comment says what to implement
first.~~ CLOSED 2026-11-28 — see the last Status entry (bytes `.get` and
bytes subscript).

### Cross-module per-file (`do_imports=False`) mixed fields — measured

The inline path (`fire.py run`, one TU) is fully correct on the same fixture
(`None / True / True / 1 / 2 / 9 / None`, exactly CPython). The per-file path
(both modules through `build_stdlib_dylib.compile_module_to_c`, `gcc
-fgimple`, linked with `runtime/fire_runtime.c`, run) was measured with a
`helper.py` defining `class Box` (`self.v` set to `None` and to a scalar) and
a `main.py` importing and using it. Three independent findings:

**(a) Scalar evidence that lives only in the importer is invisible to the
definer.** With `__init__: self.v = None` and `set(self, x): self.v = x`, and
the only scalar argument at `b.set(5)` inside `main`, the defining unit emits
`self->v = 0LL` (not `mojo_box_none()`) — `mixed_field_names` sees no scalar
store, because `collect_param_value_obs` collects call sites from its own
module only. Run: `print(b.get())` → `0` (CPython `None`). This is the
doc's known limitation, now measured end-to-end: the missing piece is
**call-site evidence across modules**, not the per-struct decision alone.

**(b) When the definer's mixed decision holds, the box crosses correctly.**
With the scalar store also inside `helper` (`bump()` stores `1`), the definer
emits `mojo_box_none()` and the per-file run prints `None`, `1`, and
computes `y + 1 == 2` exactly as CPython. What is still wrong is only the
call-site fact about the returned word: `x is None` and `x == None` print
`False` (CPython `True`), because the import call result is an untagged
`int64_t` and the identity/equality arm falls back to the word compare
(`_t11 == 0`). A box-holding word is printed correctly because the print
helper (`mojo_cstr_or_int_str` → `_box_spelled_by_kind`) already asks the
runtime.

**(c) Direct field access on an imported class is unsupported in general.**
`b.v` (and `b.n` on a plain `self.n = 0` class) raises the runtime
`AttributeError: v` — the importer's stub is `typedef struct Box { int64_t
__mojo_type_id; int _dummy; }`. That is a per-file class-shape limitation,
not a mixed-field or `None` one, and it is why the reachable cross-module
`None` case is a method return, not a field read.

### Design and implementation guide for the remaining cross-module scheme

Two halves, independent; (b) is reachable now, (a) needs a build-order
decision.

**H1 — an imported method's returned word is "nothing says what the callee
returns" (fixes (b)).** IMPLEMENTED 2026-11-28, narrowed to the defining
unit's own decision; see the last Status entry. The steps below are the
original guide.

1. Mark the symbol. The imported-method extern loop
   (`mojo/backend_gimple/module_gen.py`, the `for s in
   self._imported_typedef_structs:` block, ~17436, which already computes
   `ret_type` and emits the `#ifndef _MOJO_STUB_…` extern) records
   `ret_type`/`param_ctypes`. When `ret_type` is a word (`int64_t`/`int`),
   add the bare and qualified symbols to a new set, e.g.
   `self._unknown_ret_word_syms` (initialize beside
   `self._struct_method_signatures` in `gen_module_impl`).
2. Mark the call result. `mojo/backend_gimple/emit_infra.py::_emit_call`
   (the emitter the imported call really goes through — measured; `fname` is
   the qualified `helper_Box_get` and it is NOT in `imported_symbols`) marks
   `result_var` `_word_mark_dyn` when `fname` is in that set and `ret_type`
   is a word. Precedent and wording: the indirect-call arm in
   `mojo/backend_gimple/emit_calls.py` (~10885) already does exactly
   `gen._word_mark_dyn(raw_t)  # nothing says what the callee returns`.
3. Read it. `mojo/backend_gimple/emit_exprs.py::_lbt_boxed_none_compare`
   (~5064) must accept a **dyn** word in both conjuncts (today it requires
   `_word_may_be_box` plus, for `is`, `_word_is_tagged`/`_for_tagged`/
   `_mixed_none`). The read stays `mojo_word_is_none(v)`, which is a
   registered-pointer test (`_pr_has`, `fire_runtime.c` ~1911) and answers 0
   for any non-box, so it never dereferences an arbitrary word and a bare
   int 0 answers `False` — the DECISION's "Never `x == None` as `x == 0`".
   `_lbt_proven_int_is_none` still runs first, so a proven int keeps the
   constant fold.
4. Soundness boundary. Do NOT mark with `_word_mark_mixed_field`: that flag
   asserts "int or None, never a float box" and is read by
   `_kind_arith_operand` (~4651), so an imported method that returns a
   float box would lose its arithmetic kind-select. `dyn` is the honest
   marker for a word whose contents the TU cannot see.
5. Tests: a per-file linked+run fixture built the
   `test_codegen_imported_global_unannotated_scalar.py` way (two
   `compile_module_to_c` units, `gcc -fgimple`, link `runtime/fire_runtime.c`,
   run, compare CPython) for the (b) fixture; `test_gimple_runner.py`'s
   `gimple_none_*` and `test_gimple_generator_runner.py`'s
   `run_tagged_none_identity_tests`; the corpus.

**H2 — publish the field decision and the call-site evidence (fixes (a)).**

1. Record: per class, `field -> (ctype, value_class)`; per method,
   `ret_value_class` ('refs' | 'scalar' | 'mixed' | 'unknown'). The
   `module_loader.py` export dict already carries `c_return_type` /
   `c_parameters` / `signature` per function; a `fields` entry belongs beside
   them, and the importer's stub (`typedef struct Box { int64_t
   __mojo_type_id; int _dummy; }`) is where (c) would be fixed at the same
   time.
2. Evidence direction: the definer needs the importers' call-site kinds.
   Options, in order of preference:
   (i) a per-module summary artifact published next to the object — the
   channel exists (`build_stdlib_dylib.compile_module_to_c_cached` publishes
   a JSON sidecar via `cas`; `_read_csyms` already reads one), so the
   definer's compile can read importers' summaries when they exist and stay
   rule 3 when they do not;
   (ii) a whole-closure pre-pass (what the inline path gets for free);
   (iii) broaden the definer's rule so "None + unannotated parameter store"
   is mixed without evidence — REJECTED: that is precisely the
   `classes/12`/`13` regression the DECISION's rule 1 exists to prevent.
3. Ordering: H2 changes per-file build order (definer before importer for
   evidence, or a summary pass). Land H1 first; it needs no ordering and
   closes the reachable (b) symptom.

Not reachable from the corpus: every corpus program is single-file with
inline imports, so the per-file scheme is a documented limitation, not a
5c corpus item. The 5c acceptance remains the in-module corpus parity plus
the owner's `make bootstrap`.

## Status 2026-11-27 (the last `None -> 0` corpus row: stores, defaults, returns, list concat)

The corpus first-difference group `want=None / got=0` is now **empty**
(measured over `pydiff --out`'s per-program reports). Four code fixes, each
one a slot whose `None` was flattened back to the null word:

**1. A BOX-HOLDING PARAMETER stored into a mixed field keeps the box.**
`classes/02_mixed_field_types`' `__init__` receives `None`, and
`self.extra = extra` stored the *unboxed* word: the body-side read of a
mixed-field parameter is `mojo_box_word(param)` (the body's ordinary uses
want the plain word), and `_safe_coerce_emit`'s "boxed word into a pointer
slot" arm unwrapped it again. The store now takes the raw parameter word
(`build.copy`, deliberately not `gen._copy`, whose `carry_value_info` would
copy the box fact onto the temp and re-trigger the unwrap) when the target
field is mixed and the value is in `boxed_param_names`.

**2. A `= None` parameter default is None evidence for the field decision.**
`mixed_field_names` counted only a literal `None` store, so
`def __init__(self, s=None): self.s = s` beside `def set(self, s): self.s = s`
with `set(5)` at a call site stayed non-mixed (bit `2` only) and the boxed
`None` printed `0`. `collect_param_value_obs` now builds
`_pv_param_default_none` (`<callee>\x1f<param>` for an UNANNOTATED parameter
whose default is None, from `param_default_is_none`), and the store loop ORs
the None bit for it — the DECISION's "padded defaults included".

**3. A return arm that is a MIXED field read makes the return slot tagged.**
`_gmp_collect_boxed_return_names` required an explicit `None` arm, so
`def get(self): return self.v` was an untagged word: `x = c.get(); x is None`
/ `x == None` compared `x == 0` at the caller (`print` was already right
because the word printer asks the runtime). An arm whose `value_class_of` is
`'mixed'` — or, when that answers `'unknown'` (a field whose only non-None
store is an unobserved parameter), whose field `mixed_field_read` says mixed
— now supplies both the None and the scalar evidence.

**4. `mojo_list_concat` keeps the per-slot kinds row.** A kinds row is one
byte per slot (`mojo_list_slot_kind` reads `k[i]`), so the result's row is
the two rows laid end to end; the old rule only propagated for equal-length,
equal-row operands plus `kinds + []`. `walk(left) + [node.key]` over a
multi-node subtree therefore recorded nothing, and the generic walker
answered `None` for the integer `0` (`classes/13_binary_tree_inorder` printed
`[-2, None, ...]`). The row is built with `'i'` (the reader's own default)
in any position the source row does not cover. `_provably_int_word` also
accepts a non-mixed integer FIELD read, so `[node.key]` records an `'i'`
row at all.

**Measured.** The three reduced fixtures (`__init__(self, s=None)` + a
scalar setter; the same with a string; the direct-field-read variant) are OK
under `pydiff`. `classes/02`'s remaining diff is `type(r.tags).__name__` →
`<type>` (a `type().__name__` gap, not `None`); `classes/13` is OK;
`classes/21`'s remaining diff is the default object repr. `classes/03`,
`04`, `38`, `41`, `12`, `funcs/05`, `params/31`, `35`, `flow/02`, `34` and
the container `.get` program stay OK. `test_pydiff_ratchet.py` 139/0; the
type, mixed-field and runtime-header ratchets 0/0 (84/84).

**Final tree tallies.** `compile_stdlib.py -j4`: 610 passed, 0 failed (0
expected, 0 unexpected). Corpus (287 programs): OK **160**, WRONG 105,
CRASH 15, ERROR 2, GCC 2, REFUSED 3 — versus OK 159/WRONG 106 before these
four fixes, and only `classes/13` flipped (no WRONG/CRASH moved the other
way). `test_gimple_runner.py`: 688 passed, 0 failed.

## Status 2026-11-28 (H1: an imported mixed-field return is a box)

Implements H1 of the guide above, narrowed to the decision the defining unit
actually made:

- **What is recorded.** `module_gen`'s imported-struct-method loop now asks,
  for each imported method whose body lives in another TU, whether a return
  arm is `self.<field>` where `mixed_field_names` over the DEFINING
  `StructDef` (the imported node carries its methods) says the field is
  mixed. Those symbols go into `_imported_mixed_ret_syms`, both spellings
  (`helper_Box_get` and `Box_get`). The importer's own parameter tables do
  not cover the defining module's call sites, so this is the literals-only
  subset of the definer's decision — a false negative keeps today's word
  read, never an over-mark.
- **What the call result carries.** `_emit_call` marks that result with
  `_word_mark_mixed_field` — the fact the callee established (a box-holding
  word that is an int/str/bool or None, never a float box) — so the existing
  in-module machinery applies unchanged: `x is None` / `x == None` read
  `mojo_word_is_none`, `print` renders by kind, `== "hi"` goes through
  `mojo_box_eq`, and arithmetic stays a word add (no float kind-select).
- **Why not every word-returning import, and why not a generic `dyn`.** A
  refs-only slot (`self.s` receiving strings and None) is rule 3 in the
  defining unit when its scalar evidence lives in a third module; its bare 0
  IS None's spelling there, and the kind read would answer "not None". A
  broad `dyn` gate was measured to do exactly that: `classes/12_linked_list_nodes`
  CRASHed because a NULL `Node *` erased to an int word is dyn, `cur is not
  None` went true, and `cur.next` dereferenced 0. The final rule marks only
  the fact the callee decided, so an unknown word keeps its word compare
  (`x == 0`, the same answer it had) and a container/field read whose None
  is a box is marked by the reader that knows it.
- **Runtime.** `mojo_word_is_none` is unchanged: a registered-pointer test
  that answers 0 for a non-box, so a plain integer can never be mistaken for
  None by it.

**Pinned** as `test_codegen_imported_method_none_return.py` (registered
`reg-codegen-imported-method-none-return`, regressions bucket, `tiny`): two
per-file two-module fixtures built with `compile_module_to_c`, gcc
`-fgimple`, linked with `runtime/fire_runtime.c`, run, and compared with
CPython. The mixed case covers `None/True/True/1/2/hi/True/True/None/True`
(print, `is None`, `== None`, `+ 1`, `== "hi"`, `!=`, reset); the refs-only
case pins the boundary (`is None` / `== "x"` correct, with its unset print
left to H2). Both pass.

**Tallies on the final tree.** Corpus (287 programs): OK **160**, WRONG 105,
CRASH 15, ERROR 2, GCC 2, REFUSED 3 — byte-for-byte the same WRONG/CRASH
lists as before H1 (no corpus program is multi-module, so the fix is not
exercised there and nothing moved). `compile_stdlib.py -j4`: 610 passed, 0
failed (0 expected, 0 unexpected). `test_gimple_runner.py`: 688 passed, 0
failed. `test_pydiff_ratchet.py` 139/0; the mixed-field, type and
runtime-header ratchets 0/0 (84/84).

## Status 2026-11-28 (port: body-keyed `_nid`, declared `_mixed_return_bodies`)

The sibling worktree `../mojo-reference` carried an uncommitted batch of
compiled-path (`do_imports=False`, self-hosted binary) identity/`None` fixes.
Ported here because 5c's return-slot mechanism is one of the tables it
repairs:

- **`_nid(body)` as every body key.** A body is a LIST, and on the self-hosted
  path a raw integer dict/set key is looked up among live containers
  (`exprtypes._nid`), so `id(body)` can raise `unhashable type: 'list'` or be
  classified as that list. `infra_infer._infer_return_type_core`,
  `emit_stmts._is_mixed_return`, `emit_resolve._proven_local_types`,
  `itcursor.escaping_iter_names`, `lambdareduce.reducible_lambdas`,
  `module_gen._mk` / `_note_mixed_return` / `_gmp_collect_boxed_return_names`,
  and `emit_funcs`'s two implicit-return epilogues now all use the same
  `_nid` key (the last three were not in the sibling diff: the collector's
  old `id(body)` would have stopped matching the declared set, and the two
  epilogues would have stopped returning the None box).
- **`GimpleGen.__init__` declares `_mixed_return_bodies`**, so the compiled
  reader and writer share a real field instead of a lazy `getattr` (whose
  `None` on the self-hosted path is a boxed word).
- **Presence tests instead of `.get(...)+is not None`** where a miss is the
  boxed None on the self-hosted path (`resolve_shared._quick_type`'s two
  imported-global tables), **content comparison** in
  `_gmh_record_param_elem` (a string `==` compares pointers there, and a
  tuple `!=` compares identities, so every second call looked like a
  conflict and erased the element type), the `_drop_unreferenced_unimpl_stubs`
  dict-of-sets rewrite, and `imports.Resolver.__init__`'s `if path` (the
  compiled call pads the `None` default with the NULL word).
- Deletes the accidentally committed `tmpe7tqx39y.mojo` (a scratch script).

Measured on the ported tree: corpus 287 programs unchanged (OK 160 / WRONG
105 / CRASH 15 / ERROR 2 / GCC 2 / REFUSED 3; identical WRONG and CRASH
lists), `compile_stdlib.py -j4` 610 passed / 0 failed.

**Closing checks on the committed ported tree** (`95ff443c8` + the
census refresh `f88dc70a0`): `test_gimple_runner.py` **688 passed, 0 failed**;
`test_pydiff_ratchet.py` 139/0; mixed-field 0; type ratchets 0; runtime
header scan 84/84 (its FORMAL.md quote was refreshed 868 -> 869 after the
other lane's runtime change). The owner's `make bootstrap` remains the
acceptance check for the compiled path this port touches.

## Status 2026-11-28 (H2: cross-module call-site evidence + the refs-only None spelling)

Implements H2 of the guide above. The per-file refs-only case — a field whose
only `None` is written in the defining unit and whose non-`None` values are a
string an IMPORTER passes — now prints `None` and the string, exactly as
CPython.

**The channel.** New `mojo/middle/cross_module.py`: a serializable registry of
(a) call-site argument kinds keyed `<module>.<Class>.<method>` (or
`<module>.<func>`), parameter keyed `#<position>` or the keyword name, in
`coro`'s kind alphabet; and (b) per-module signatures (`ret` C type, `params`,
and a `ret_class` of `'refs'` / `'mixed'`). `scan_module_calls(src, module)`
is the whole-closure pre-pass; `snapshot()`/`seed()` carry it across
`ProcessPoolExecutor` workers. `build_stdlib_dylib.build` scans every module's
source in the parent before dispatching jobs and hands the snapshot to each
job (seeded at job start); `compile_module_to_c` publishes the unit's
signatures — including `ret_class`, read off `_mixed_return_bodies` and
`field_value_class` — after a successful compile.

**Definer side.** `emit_infra.collect_param_value_obs` ORs the published kinds
into `_param_value_obs`, so `field_value_class`/`mixed_field_names` see an
importer's `put("x")` as `'refs'`; no C type changes (the field is still the
`int64_t` word). The read of a refs-only field is then marked
`FLAG_REFS_NONE` (`valueinfo`, `emit_exprs._lower_MemberExpr`, memoized per
struct/field) and every string spelling — `print`, `str()`, f-strings,
`'%s' %` (`emit_infra._gen_print` and `_stringify_value`) — routes it through
`mojo_word_str_or_none`: a new runtime helper (`0` → `"None"`, otherwise
`mojo_str_word_fresh`). Rule 1 already stored the None as the bare 0; only
the spelling was wrong. A METHOD whose return arm is a refs-only field is
recorded in `_ret_refs_names` (`_gmp_collect_boxed_return_names`) and its
call result marked at the method-call site, so the in-module
`c.get()` gets the same spelling as the field read itself.

**Importer side.** The imported-struct-method extern loop reads the
definition's published signature (overriding `ret`/`params` when the arity
lines up) and records word-returning `ret_class == 'refs'` symbols in
`_imported_refs_ret_syms`; the method-call site marks the result
`_word_mark_refs_none`, so the importing unit's spellings say `None` and a
stored string prints as itself. Signature publication by a compiled unit is **opt-in**
(`compile_module_to_c(..., publish_signatures=True)`), because a process that
compiles many INDEPENDENT modules (the stdlib sweep) must not leak one unit's
signatures into the next one's import scan — two files sharing a basename
(`utils`, `__init__`) would otherwise collide. The parallel build's importer
half is closed by the PARENT pre-pass instead: `publish_source_signatures`
computes each method/function's `ret_class` from the module's own stores and
the published call kinds, and the snapshot carries it into every worker (the
C `ret`/`params` are deliberately not published there — the importer's text
scan already has them, and a provisional C type would be an ABI claim). The
fresh-process importer test below is the proof.

**Acceptance.** `test_codegen_imported_method_none_return.py`'s refs-only
fixture now runs the pre-pass over BOTH sources before either compiles and
asserts the full CPython output (`None/True/x/True/True/None`); it passes.
The in-module reduction (`class Label` + `put("x")`, no second module) is OK
under `pydiff` too. Runtime census: +1 declaration (`mojo_word_str_or_none`:
header 898 → 899, word 460 → 461, total 1008 → 1009); `test_runtime_header_scan --fix`
refreshed the quoted figures in `FORMAL.md`, `formal/build.py` and
`formal/model/builtins.py`, and the scan is 84/84 again.

**Tallies on the shared working tree** (the other lane's corpus work is present
too, so the deltas from the last committed baseline are not all H2's):
corpus 287 programs — OK **162**, WRONG 107, CRASH 14, ERROR 2, GCC 2,
REFUSED 0 (last committed baseline: OK 160 / WRONG 105 / CRASH 15 / REFUSED 3;
the WRONG and CRASH lists are byte-identical across the two H2 runs, so the
H2 edits themselves moved no corpus program). `compile_stdlib.py -j 8`:
610 passed, 0 failed (0 expected, 0 unexpected). `test_gimple_runner.py`:
**688 passed, 0 failed**. `test_pydiff_ratchet.py`: the list is now 162 programs
(the other lane's `--update`), 0 failures; `test_runtime_header_scan.py`
84/84. The owner's `make bootstrap` is still the acceptance for the runtime
and compiled-path changes.

## Status 2026-11-28 (bytes value-domain `.get` and bytes subscript)

The last residual this doc carried is closed: a bytes-valued dict now reads
through `.get`/`d[k]` with the bytes readers, and a miss spells `None`.

- `dict_value_kind` names a BYTES literal as `MojoBytes *` (a bytes literal
  is the same AST node class as a string with `is_bytes`; it was answering
  `char *`), and claims `is_bytes` as a container-shaped domain.
- `_ldm_get`'s container arm covers bytes: no-default gets return the
  `MojoBytes *` pointer (the slot's own word), and the defaulted get uses the
  same result type with the container branch's default coercion. A miss is
  NULL, which `mojo_bytes_repr` already renders as `"None"` (no runtime
  change needed).
- `_ls_dict` (the SUBSCRIPT reader) gains the same bytes arms for both key
  domains: a str key reads the slot's int view and casts to
  `MojoBytes *`; a bytes key goes through the boxed bytes-key reader and
  casts. Before this, `print(d["a"])` emitted the *set* repr for a bytes
  value (`_mojo_repr_set(MojoBytes *)` — a hard gcc error).
- Pinned as
  `tools/pydiff_corpus/containers/42_dict_get_bytes_values.py`: hit/miss/
  empty bytes/`None` value, `is None`, `len`, `==`, a NUL-free slice of a
  hit, `.get(k, default)`, a bytes-KEY dict's `.get` and `d[b"k"]`, and a
  mixed bytes+None domain. OK under `pydiff`.

Measured on the shared tree: corpus 288 programs (the new pin included) —
OK **163**, WRONG 107, CRASH 14, ERROR 2, GCC 2, REFUSED 0; the WRONG and
CRASH lists are identical to the pre-bytes run, so only the new pin moved.
`compile_stdlib.py -j 8`: 610 passed, 0 failed (0 expected, 0 unexpected).
`test_gimple_runner.py`: **688 passed, 0 failed**. `test_pydiff_ratchet.py`:
163 listed, 0 failures. The owner's `make bootstrap` remains the acceptance.

## Status 2026-11-28 (H2 parallel importer half closed)

`build_stdlib_dylib.build` compiles modules in worker PROCESSES, so a worker
cannot see a sibling's compiled signatures and its importers kept the text
scan (`ret_class` absent → a refs-only None printed `0`). The parent pre-pass
now publishes the one fact the text scan cannot re-derive:

- `cross_module.publish_source_signatures(sources)` parses each module and
  computes, per method/function, `ret_class = 'refs'` when a return arm reads
  a field whose stores are `None` plus references and no scalar (the rule-1
  shape), using the parent's already-published call-kind evidence for a
  parameter stored into the field; `'mixed'` is recorded the same way. The
  C `ret`/`params` are NOT published there: the importer's scan already has
  them, and a provisional C type would be an ABI claim while `ret_class` only
  changes a spelling.
- `snapshot()` now carries `ret_class` (it previously serialized only
  `ret`/`params`), so every worker seeds it.
- `build` runs the pass over all module sources before dispatching jobs and
  hands the snapshot to each worker.

**Proof of the multi-process shape:** `test_codegen_imported_method_none_return.py`
now compiles the IMPORTER in a fresh subprocess seeded only from the parent's
snapshot (the definer's in-process signatures are invisible there, exactly as
in a worker). The refs-only case matches CPython (`None/True/x/True/True/None`)
**and** its generated C is asserted to use `mojo_word_str_or_none` — the
fact can only have arrived through the snapshot.

Measured on the shared tree: corpus 288 programs — OK **163**, WRONG 107,
CRASH 14, ERROR 2, GCC 2, REFUSED 0 (identical WRONG/CRASH lists to the
pre-pass run). `compile_stdlib.py -j 8`: 610 passed, 0 failed (0 expected, 0
unexpected). `test_gimple_runner.py`: **688 passed, 0 failed**. The owner's
`make bootstrap` remains the acceptance.

## Status 2026-11-28 (the container-slot None group: corpus OK 163 -> 172)

The `--out` first-difference scan over the 288-program corpus still had nine
programs whose first differing line mentioned `None`. Seven are fixed here
(plus `containers/02_list_index_neg`, which the same changes fixed), with no
program moving the other way:

- **An INT `.append(x)` records its slot kind.** The append lowering's plain
  int arm now calls `mojo_list_append_kinded(..., 'i', prior)` (the runtime's
  amortised private kinds buffer). Without a row the generic walker renders a
  zero word as `None`, so a nested `row = []; row.append(r * 10 + c)` printed
  `[[None, 1, ...]]` (`containers/06_nested_lists`, `funcs/32`).
- **A container/string append extends an EXISTING runtime row and makes the
  list `_RuntimeKinded`**, even when no static row was recorded (`nums = [1,
  2]; nums += [3]; nums.append([])` printed the nested list's ADDRESS —
  `containers/07_list_append_extend`). The list `+`/concat arms mark their
  result the same way (the runtime concat lays the two rows end to end).
- **`extend("ab")`** lowers through `mojo_str_chars` instead of handing a
  `char *` to `mojo_list_extend` (a SIGSEGV), and `x.extend(x)` appends a copy
  in the runtime instead of walking the growing list (`containers/07`).
- **A local bound to a STRING and a SCALAR is rule 2** (the boxed word):
  `_infer_local_var_types`' conflict rule now treats a cstring beside any
  int/float word as "no single C type", and both scalar-binding classifiers
  (`_mixed_scalar_binding_kind`, `_param_value_binding_kind`) classify an
  arithmetic `BinaryOp` of integer words as `int`. `attempt("-0")` returned a
  `char *` slot and the int 0 store became NULL (`flow/14`).
- **`and`/`or` with an `int` beside a `str`**: a C `int` counts as a WORD in
  `_mixed_word` (the join used to pick `char *` and coerce the falsy left to
  `(char *)0` → `0 and "never"` printed None), and a selected Python-bool
  operand is boxed (`None or False` printed 0, not False) (`params/16`).
- **zip pairs carry their inputs' kinds.** New `mojo_zip2_kinds` (two-input)
  and `mojo_zip1_kinds` (the one-input `zip(a)` the old 2-arg chain made
  EMPTY) build each pair/tuple under the element kinds; `('b', 0)` renders 0
  (`containers/31_zip_range_negstep`).
- **A comprehension target over a kinded list is TAGGED as well as boxed**,
  so `is None` asks the box (`mojo_word_is_none`): `[m for m in mixed if m is
  None]` kept the 0 and False slots too (`flow/27`).
- The shared runtime also carries the other lane's committed `all`/`any`
  truthiness fix (`containers/35_any_all_lists`).

**Measured** on the shared tree: corpus 288 programs — OK **172**, WRONG 99,
CRASH 13, ERROR 2, GCC 2 (was OK 163 / WRONG 107 / CRASH 14 at this round's
start; no new WRONG or CRASH). `compile_stdlib.py -j 8`: 610 passed, 0
failed. `test_gimple_runner.py`: **688 passed, 0 failed**. Runtime census +2
(`mojo_zip1_kinds`, `mojo_zip2_kinds`); header 899 → 901, box 550 → 552,
total 1009 → 1011, `--fix` refreshed the quoted figures.

**Still open, measured** (the remaining first-diff `None` programs):
- `containers/20_dict_of_lists`: a `for k, v in <list of tuples>` target
  reads the pair's slots through `mojo_list_get_int` from a static first-tuple
  sample, so a `None` slot (`("b", None)`) arrives as the raw 0; the pair's
  own runtime kinds row is not consulted. Also the dict-of-lists repr of the
  `['']` group spells the empty string's address.
- `params/26_kwargs_sorted_items`: `sorted(kwargs.items())` pairs lose the
  VALUE's kind (`x None`/`y False` print 0), and `describe(**extra, o=[])`
  merges only the `**` dict (len 2, not 3).
- `containers/26_set_add_discard`: `sorted(s, key=str)` over a set holding
  `0` and `None` gets duplicate keys — the set's element read hands both as
  the raw 0.
- `classes/21_str_and_repr` is a repr-QUOTING diff (`Point('a', None)`), not
  the None representation.
The owner's `make bootstrap` remains the acceptance.

## Status 2026-11-28 (the last container/set/kwargs None rows, and set.remove)

The three first-diff `None` programs the previous entry left open are fixed,
plus the `params/13` tuple-subscript corner; `classes/21`'s remaining diff is
no longer None-related (see below).

- **A tuple-target over an iterable whose item slots are only a RUNTIME fact
  reads them BOXED.** `for k, v in pairs` with `pairs` a parameter (or any
  value nothing has recorded slot types for) read both slots with
  `mojo_list_get_int`; the item tuple's own kinds row — which travels with
  the value — was never asked. The `_gen_for_list` tuple arm and the
  comprehension twin now include "no slot record at all" in the condition
  that selects the boxed reader (`mojo_list_get_boxed`, the identity for an
  int slot), so `[("a", 1), ("b", None), ("c", "")]` unpacks `None` and `""`
  as themselves and the dict-of-lists value list keeps their kinds
  (`containers/20_dict_of_lists`; its `['']` group printed the empty string's
  address for the same reason).
- **A nested container slot read from such a tuple is marked
  `boxed_container`**, the registry-dispatching renderer: `print(v)` of a dict
  value from `sorted(kwargs.items())` went through
  `mojo_cstr_or_int_str`, whose only container arm is a LIST, and printed the
  dict's address (`nested 4310705712`).
- **The `**kwargs` dict stores by EXPRESSION kind.** `_pack_kwargs_dict` had
  only the lowered C type, and `None`, `False`, the integer 0 and a nested
  container all lower to words that type cannot distinguish. It now takes the
  original keyword-expression nodes and routes each value through the ONE
  shared dict store (`emit_dict_int_value_store`), whose None/bool/word/
  struct arms decide from the shape — `describe(x=None, y=False)` prints
  `x None` / `y False`, `nested={"k": 0}` prints the dict
  (`funcs/26_kwargs_sorted_items`). Both call paths (value and bare
  statement) pass the node map.
- **`f(**d, k=v)` merges instead of dropping the literal keywords.**
  `_pack_kwargs_slot_call` treated any spread as "no packing"; with the
  forwarded dict already at the callee's `**kwargs` slot, the literal
  keywords were silently lost (`describe(**extra, o=[])` reported 2 entries
  where CPython reports 3). The forwarded dict is now copied and the literal
  keywords merged into it (`mojo_dict_copy` + `mojo_dict_update`), guarded on
  the dict being exactly at that slot so a keyword naming a fixed parameter
  still binds there.
- **A set's elements keep their slot domains when materialized.** The
  runtime `mojo_set_to_list` read tag 0 as int and EVERY other tag as a
  string, so `None` became `""` and a bytes element a str; it now pushes each
  element under its own kind through `_list_word_push`. A set whose `.add`
  sites disagree in kind is marked per-slot (`ginf.note_set_elem_kind`, the
  same "mixed literal" concept the list literal uses), and the key builder of
  `sorted(x, key=f)` reads a per-slot-kinded list BOXED: `sorted({0, "",
  None}, key=str)` now orders `['', 0, None]` instead of three empty keys
  (`containers/26_set_add_discard`).
- **`set.remove(x)` is implemented.** It had NO lowering at all and fell to
  the dummy `0` stub — the argument was evaluated and the element stayed, so
  `s.remove(None)` left `len(s)` at 3. Four runtime helpers
  (`mojo_set_remove_{int,str,none,word}`) are discard + CPython's
  `KeyError` when absent, and the method arm dispatches like `discard` with
  the None domain explicit (`None` lowers to the bare 0, a different slot).
- **A tuple word slot with a runtime kinds row is read boxed and marked
  maybe-None.** `_ls_list`'s static per-slot-type arm (`_tuple_slot_types`,
  which a returned tuple carries) shadowed the runtime-kinds arm and read
  slot 0 with the plain accessor; `swap(None, 0)[0] is None` compared
  `word == 0` and answered True. The read is `mojo_list_get_boxed` when the
  list is kinded, and the static-kind int arm marks the result maybe-None, so
  the identity test asks `mojo_word_is_none` (`params/13_return_tuple_unpack`).
- **`repr()` of a kind-'p' BOX quotes it.** `mojo_repr_word` delegated every
  box to `mojo_repr_boxed`, which is str() semantics by contract, so
  `repr(self.x)` of a str field stored from an unannotated parameter printed
  `Point(a, None)` where CPython prints `Point('a', None)`
  (`classes/21_str_and_repr`). The `'p'` arm is `mojo_repr_str`; the `'s'`
  arm keeps the already-quoted bytes repr.

**Measured** on the shared tree (`61acd3130` plus the regenerated runtime
signature table): corpus 288 programs - **OK 180** / WRONG 91 / CRASH 13 /
ERROR 2 / GCC 2; `compile_stdlib.py -j 8` 610 passed / 0 failed;
`test_gimple_runner.py` 688 passed / 0 failed; `test_pydiff_ratchet.py` 175
listed / 0 failures (180 after the follow-up ratchet update);
`test_runtime_header_scan.py` 84/84. Re-running `tools/gen_rt_sigs.py` for the
four new entry points also refreshed unrelated stale rows, which is why the
corpus is two above the 178 the branch reached before the regeneration
(`classes/02_mixed_field_types` and `params/25_int_float_division` pass
consistently, three runs each). `classes/21`'s remaining diff is
the compiler's deliberate reflective FIELD dump for a struct with no
`__repr__` (`Plain(5)`) where CPython prints `<... object at 0x...>`; that is
a documented deviation of this backend (the same dump is what makes
`repr(ast)` readable in the compiler's own tools), not a None-representation
bug, and is left as-is.

## Status 2026-11-28 (a None in a dict slot; `index`/`count`/`remove(None)`; the kinds-row rule)

The dict-value and list-search halves of `None` beside the integer 0. No program moved the other
way; the two corpus programs this closes (`containers/12_in_tuple_str_dict`, `09_list_remove_index_count`)
and two more (`containers/39_list_of_dicts`, `flow/40_bool_ops_in_loop`) were WRONG at HEAD.

**`d[k] is None` on a dict whose value slot holds a `None`.** The read is
`mojo_dict_subscript_boxed`, which answers a kind-4 slot (a stored `None`) with the shared None
box, but the identity test compared the WORD with 0 — the box's address is non-zero, so
`{"tags": None}["tags"] is None` was False. The read is now marked "may be the None box"
(`FLAG_MAYBE_NONE`, the flag a kinded list's slot read already takes) — but only when the dict's
domain says its `None` is a BOX: a new domain marker **`'mixedbox'`**, written by exactly the two
places that know a `None` was stored as the box (a literal with a `None` value,
`exprtypes.dict_literal_val_ctype`; a store whose kind is `'none'`, `_join_dict_store`).
`_dict_val_mixed` accepts `'mixed'` and `'mixedbox'` (readers take the boxed accessor),
`_dict_val_of` maps both to the word, and `resolve_shared`'s "names no C type" test and the
`.items()` element type accept both. `_dict_slot_none_is_box` is the one rule for the read mark.

Why not mark every boxed read (the first attempt, measured): a REFERENCES-only slot spells None as
NULL, and a NULL word is not a box, so `word_is_none` said False for a live None —
`pick(d, "b")` over a dict of erased struct pointers then dereferenced the NULL (`d[k].v`,
AttributeError). A merely-recorded scalar domain is not evidence either (rule 3): a `dict`
PARAMETER is seeded `'int64_t'` whatever it holds. Only the box-store evidence marks.

A dict-literal VALUE now records its own domain in `_dict_nested_val_types`, so
`{"inner": {"k": None}}["inner"]["k"] is None` is True (nothing recorded the inner literal's
domain before).

**A `None` ARGUMENT stored into a field is evidence for that field.** `Cell(None)` beside `Cell(1)`
over `self.value = value`: the parameter's own non-None class is `'scalar'` (`param_value_class`
deliberately ignores `None` arguments — that contract is tested), and the field had no `None` STORE,
so it stayed an int word and `empty.value is None` was False (corpus
`classes/37_identity_vs_equality`). `_pv_collect_tagged` now also records the `None`-literal
argument keys apart from its bool half (`gen._pv_param_none_literal`), and `mixed_field_names` gives
a `scalar` store of such a parameter the box bit (`param_none_literal_names`); a `refs` store is
excluded — its None is the NULL word (rule 1).

**`l.index(None)` / `l.count(None)` / `l.remove(None)`** lowered to the int siblings with the None
literal's 0 word, so an int 0 AHEAD of the None matched first: `(0, "", None, "abc").index(None)`
answered 0 (corpus `containers/12`). Three runtime helpers (`mojo_list_index_none`,
`mojo_list_count_none`, `mojo_list_remove_none`) scan the kinds row — the same test
`mojo_list_contains_none` already uses for `None in l`.

**One int-slot equality for all four search methods.** `count`/`index`/`remove` compared raw words,
so an int needle also matched a `None` slot whose word is 0: `count(0)` over
`[3, 0, "x", 0, "", 3, None, False]` answered 4 where CPython answers 3
(`containers/09_list_remove_index_count`). `_list_slot_equals_int` is now the ONE slot test
('i'/'b' by word — Python's `0 == False`; 'd' by exact numeric equality; anything else never
equal to an int), used by membership, count, index and remove so the four cannot disagree, and
`remove_int`/`remove_str`/`remove_none` shift the kinds row with the data
(`_kinds_remove_byte`) — without it `[None, 0, None].remove(None)` printed `[None, 0]`.

**Measured.** Corpus (288 programs): OK **191**, WRONG 80, CRASH 13, ERROR 2, GCC 2 (was OK 186 /
WRONG 85 at this round's start; the five that moved WRONG -> OK are 09, 12, 37, 39 and 40; 36's
first diff moves past its `inventory["kiwi"] is None` line but the program is still WRONG on an
empty-string membership). No corpus program's first differing line mentions `None` any more.
`test_gimple_runner.py`: **690 passed, 0 failed** (the two new cases
`gimple_none_dict_slot_read_is_none` and `gimple_none_list_search_sees_kinds`).
`compile_stdlib.py -j 4`: **610 passed, 0 failed**. `c_oracle check --base db04119a8`: C differs
for exactly 09, 12, 21, 36, 37, 39 and 40 — the programs that store a `None` into a dict or a
field, or remove/search a mixed list (21's first diff is unchanged: its C changes, its verdict does
not) — and all 35 coroutine C++ companions are identical. Runtime census: +3 declarations (the
three `*_none` helpers; the equality helper is static); `test_runtime_header_scan.py --fix`
refreshed the quoted figures. `test_gimple_lint.py`, `test_gimple_mixed_field_names.py`, the two
type ratchets and `dangling_doc_refs --ratchet` all pass.

**Still open (measured, not `None`):**
- `d["b"] == 1.5` on a MIXED dict domain compares the boxed word with the double (a pre-existing
  gap, wrong at HEAD too): `{"a": 0, "b": 1.5}["b"] == 1.5` is False. The mixed-parameter /
  value-kind class, not the `None` representation.
- `l.remove(x)` with `x` absent is a silent no-op (its int/str/None siblings alike) where CPython
  raises ValueError — a pre-existing error-semantics gap.
- The owner's `make bootstrap` remains the acceptance for the runtime and compiled-path changes.

## Status 2026-12-01 (plan decomposed; subparts A-C landed)

Measured at the start of this round: `tools/pydiff.py tools/pydiff_corpus` 288 programs,
OK 193, WRONG 79, CRASH 14, ERROR 2. The first differing line of only one of the 95 non-OK
programs mentions `None` (`params/03_default_none_check.py`), so the work that is left is
the subparts below, each a concrete probe, not the whole doc.

**Plan (each subpart: probe, fix, corpus with no new non-OK, the probe as a runner case):**

- **A. `object`-annotated parameters are tagged words (DONE).** `value: object = None` was
  lowered to `int64_t`, so `value is None` was `value == 0`, and `label(0)` said "missing".
  `object` is "any value", so its call sites decide (decision rule 2), not the annotation:
  `_pv_collect_round` no longer treats it as annotated, and `param_default_none_names`
  puts it in the tagged-default set, so an omitted argument pads the None box.
- **B. An untyped list element equal to a None box (DONE).** `items[i] == target` read the
  element through `mojo_list_get_untyped`, which unwraps None to the word 0, so
  `mojo_box_eq(0, box)` said "not equal". The subscript arm now also emits
  `mojo_list_get_untyped_keep_none` (the same read, a None kept as its box) and records it;
  the box-equality arm uses it. The unwrapped word stays for every other reader.
- **C. `d[k] is None` for a dict entry whose kind is an int (DONE).** `mojo_dict_subscript_boxed`
  unwraps an int to its bare word, so `d["a"] is None` was True for `{"a": 0, "b": 1.5}`.
  The dict read is recorded (`_record_dict_read_src`), and an `is None` / `== None` test on it
  re-reads the entry through `mojo_dict_subscript_tagged`, which boxes every kind. Only a
  None LITERAL comparison re-reads, so the dict cannot change in between.
- **D. Out of the None representation (not started, named in the doc's own open list).**
  `l.remove(x)` with `x` absent must raise ValueError (`containers`, `c4` in the battery); the
  mixed dict domain `d["b"] == 1.5` compares a box with a double (a value-kind gap).
- **E. The remaining 77 WRONG programs** are not None-first. Triage them by cause before
  calling the None work finished.
- **F. The owner's `make bootstrap`** (the acceptance in this doc) is not an agent's to run.

**Measured after A-C:** corpus OK 195, WRONG 77, CRASH 14, ERROR 2; no program that was OK
is non-OK (`cmp` against the baseline list: the newly OK are `params/03` and `flow/09`).
`test_gimple_runner.py` 699/0 (three new cases: `gimple_none_object_default_is_none`,
`gimple_none_element_equals_none_box`, `gimple_none_dict_int_entry_is_not_none`).
`test_gimple.py` 481/0, `test_gimple_lint.py` passes, `test_pydiff_ratchet.py` 187/0,
`test_runtime_header_scan.py` 84/84 (fire_runtime.h 915, two new runtime names:
`mojo_list_get_untyped_keep_none`, `mojo_dict_subscript_tagged`), `stdlib-syntax` passes.

**D (landed after the entry above).** `list.remove(x)` with `x` absent raises ValueError for a
str, an int and a None needle (`mojo_list_remove_*` in `runtime/fire_runtime.c`), as CPython
does; it was a silent no-op. Corpus: no program that was OK is non-OK. `test_gimple_runner.py`
702/0 (three new cases `gimple_list_remove_absent_*_raises`); `test_gimple.py` 481/0.
Still open from D: the mixed dict domain `d["b"] == 1.5` (a box against a double). It is a
value-kind gap, not a None one, and stays here as the doc recorded it.

**E. Triage of the 93 non-OK programs (corpus at 195 OK).** Read from each program's first
differing line (`tools/pydiff.py tools/pydiff_corpus --out DIR`). The None representation is
no longer the cause of any first difference, except through the two classes below, which
use the same tagged-word machinery and are the next subparts:

- **E1. Bool identity on an untyped parameter.** `item is False` is `item == 0` for a plain
  word, so `describe(0)` answers "false-object" (`params/10_none_or_value_arg.py`). Needs
  the call sites to box a bool argument (rule 2) and the identity test to read the box, as
  `is None` now does.
- **E2. Mixed dict value kinds.** Truthiness of a value read from a dict whose values are
  int, str, list and None (`containers/18_dict_falsy_values.py`: `d["b"]` = `""` reads as
  truthy, since its word is a non-null pointer), and the `d["b"] == 1.5` gap above. The
  value-kind class of the doc's "still open" list, not a None question.

The other classes are not representation questions and belong in their own docs: lambdas
and sort keys (`funcs/06-13`, `params/08`), repr formats (`strings/12, 15, 18, 19`,
`containers/19`), exception control flow (`flow/15, 16, 17`), big-int overflow
(`flow/20`, `strings/15`), boxed values printed as addresses (`params/05`, `classes/15, 18, 20`,
`params/20`), and the CRASH group (`params/06`, `strings/14`, `funcs/11, 15, 18`, `params/19`,
`classes/19`). The two ERRORs are `containers/21, 22`.

So the stage-5c plan is complete for the None representation (A-D landed, F is the owner's).
E1 and E2 are the open subparts of this document; the rest is outside it.

**E1 needs a representation decision (measured 2026-12-01, not started).** A plain word cannot
tell the integer 1 from `True`: CPython `1 is True` is False and `True is True` is True, but a
bool stored as a plain word and an int 1 are the same word. A box-kind test (`mojo_word_is_bool`)
fixes only the values that were boxed and gives `False` for every stored bool that stayed a
plain word, so it is wrong in the other direction. The fix is to box bools wherever they can
mix with ints (the rule-2 decision applied to bool), which changes stores and reads across
the backend. That is the owner's call before E1 is implemented.

**E1 landed (2026-12-01), under the delegated rule 2.** An unannotated parameter that the call
sites pass a scalar AND a reference to (`pick(1, "")`, `pick(1, 0)`) is the tagged word whatever
usage inference typed it (`_plain_word_slot` accepts `mixed` first). A `= None` default that is
omitted pads the None box (`_box_param_call_args` consults the default table as well as the
call-site box set; before, `pick(1)` returned 0, the doc's third repro). `x is True` /
`x is False` on a TAGGED word is `mojo_word_is_bool` (only a bool box with that payload), gated on
the same tagged marks as `is None`; a plain bool local keeps the word compare, which is exact.
This does not box stored bools that stay plain words, so `1 is True` is only wrong where the
int was not boxed by a tagged parameter. The probe battery's `describe` is OK and
`params/10_none_or_value_arg.py` is OK. Corpus OK 196 (from 195), no regressions.
Tests: `test_gimple_runner.py` 704/0 (`gimple_stage5c_none_default_pad`,
`gimple_stage5c_bool_identity_tagged`), `test_gimple.py` 481/0, lint, `test_pydiff_ratchet`
187/0, header census 916, `stdlib-syntax` passes.

**E2 landed (2026-12-02).** A MIXED dict's entry is read by its kind. `d[k]` truthiness of a
str or a 0 goes through the tagged twin (`mojo_dict_subscript_tagged`, every kind boxed; a str
slot boxed as a str box) with `mojo_truthy_word`. `d[k] == 1.5` compares the entry's double box
with the literal's (`mojo_box_eq`), not the address the untagged read gives. `d.get(k, default)`
is one lookup: `mojo_dict_get_or_tagged` on a mixed dict (default boxed by its own kind),
`mojo_dict_get_int_or` on a known integer dict; both have `_kw` twins for integer keys, so the
int-key form stays word-keyed. A stored 0 or "" is a hit. Corpus OK 198 (from 196), none that
was OK is non-OK; `containers/15`, `containers/17` are now OK. Tests: `test_gimple_runner.py`
707/0 (`gimple_stage5c_mixed_dict_*`), `test_gimple.py` 481/0 (one expectation moved to
`mojo_dict_get_int_or_kw`, the defaulted getter), header census 920, lint and pydiff ratchet
pass, `stdlib-syntax` passed on the previous tree.

**Plan status.** A, B, C, D, E1, E2 are landed. F (the owner's `make bootstrap`) is not an
agent's to run. The triage in E lists the other 74 WRONG programs, which are outside the None
representation and belong to their own docs.

`stdlib-syntax` re-run on the committed tree (after the `_kw` twins, 2026-12-02): passes.

**Corpus work: closed (2026-12-03).** `tools/pydiff_corpus/` is 288/288 OK — every
per-class doc this paragraph used to enumerate (funcs/containers/params/classes/flow/strings,
then min) has been deleted with its fix: the last rows were the arbitrary-precision
producers and checked arithmetic, the dynamic LOCAL, the fnptr result/parameter kinds, and
the dict int/str key domain (see `CODEGEN_arbitrary_precision.md` for the one recorded
residual: a box-aware `<`/`>`/`max` consumer sweep). Subpart F, the owner's `make
bootstrap`, is still to be run by the owner — and the dict key-domain split in particular
wants it, since `d[5]` and `d["5"]` are now distinct keys for the compiler's own dicts.
