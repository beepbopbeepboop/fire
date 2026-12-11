# A dict subscript with a fresh slice key miscompiles (and leaks the key)

Part 12 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc, plus the
correctness defect it exposes: a fresh key temp consumed by a subscript must both be USED correctly and freed
afterwards.

## Goal

Measured on the current tree with `d: dict[str, int]`, `d = {"bcd": 42}`, `s = "abcdef"`:

- `d[s[1:4]]` miscompiles. `compile_to_gimple` shows no dict lookup at all: the slice bounds are added to the
  dict pointer (`_t3 = (MojoDict *)(_t4 + _t5)`) and the result is that pointer read back as an `int64_t`.
  A linked run prints `4382091681` where CPython prints `42`.
- The neighbouring shapes are correct but leak: `d[k]` (named) and `d["bcd"]` (literal) lower through
  `mojo_dict_subscript_boxed` / `mojo_dict_slot_boxed`, and `d[s.upper()]` also looks up correctly — but the
  `string_upper` temp is never freed.

So the dict arm of `emit_calls._lower_subscript` routes a slice-key expression down the integer-index path
(pointer arithmetic on the dict) instead of the boxed string-key path the literal/named/`upper()` keys take.
Find why the slice node's type/shape misses the string-key dispatch, route it to the same boxed lookup, and
free a fresh `char *` key temp (slice, `upper()`, concat — measure each shape) after the lookup through
`emit_infra.free_fresh_read_operand`, so a named key variable keeps its owner.

Measure first with `compile_to_gimple` on `d["bcd"]`, `d[k]`, `d[s.upper()]`, `d[s[1:4]]` and a linked run of
the slice-key shape before changing anything.

## Acceptance

- `d[s[1:4]]` with the inputs above returns `42` in a linked run (CPython's answer), and the generated C
  contains the boxed dict lookup, not pointer arithmetic on the dict.
- The fresh slice/`upper()` key temp is freed after the lookup; a named key is not freed.
- `d["bcd"]` and `d[k]` keep their current correct lowering and results.
- A 1000-iteration linked run over slice keys prints the CPython sum with no crash.

## Done when

Test: `test_dict_subscript_slice_key_regress.py` (new; `compile_to_gimple` shape assertions plus linked
`program_stdout_linked` runs asserting `42` and the loop sum).
Command: `python3 test_dict_subscript_slice_key_regress.py`
Red before the change (wrong linked answer `4382091681`, no free), green after.

Pins that must stay green: `test_dict_slot_read_regression.py`, `test_dict_none_key.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).

## Status (2026-12-11)

**Landed (routing fix, the miscompile):** `emit_calls._lower_subscript`'s regular-slice arm
overwrote `node.index.obj` with the outer receiver unconditionally. For `d[s[1:4]]` the parser
gives `SubscriptExpr(obj=d, index=SliceExpr(obj=s, ...))` (the nested-slice shape its `x[y[1:]]`
comment describes), so the key's object became the dict and the bounds became pointer arithmetic on
it. The arm now attaches the object only when `node.index.obj is None`; a slice that already has its
object lowers as the key expression, and reaches `_ls_dict`'s boxed string-key lookup.
Measured before the fix: the linked `print(d[s[1:4]])` exited 139 (segfault), and the generated C
had `_t9 = (MojoDict *)_t12` (dict + offset). After: the linked run prints `42` and the 1000-iteration
sum matches. `test_dict_subscript_slice_key_regress.py` covers both, plus `d["bcd"]`, `d[k]`,
`d[s.upper()]` keeping the boxed lookup. Pins `test_dict_slot_read_regression.py`,
`test_dict_none_key.py` and `test_subscript_of_slice_frees_fresh_receiver.py` are green.

**Not landed: freeing the fresh key temp.** The key cannot be freed right after
`mojo_dict_subscript_boxed`. `_ls_dict` records the key (`_record_dict_read_src`,
`_mark_unknown_dict_value` with key kind `str`), and consumers re-read the slot later by the key's
C name: `mojo_dict_slot_boxed(d, _tN)` (`emit_infra` escape boxing), `mojo_dict_str_slot` (print/str),
and the `x = d[k]` alias that copies the record onto `x` (`emit_stmts`). A free at the lookup would
make `x = d[s[1:4]]; print(x)` read freed memory. This is reasoned from the code; I did not
reproduce the use-after-free. The free needs the key to outlive its last recorded reader. The
options are: (a) a scope-exit free registered with the enclosing block's cleanup stack, the way
`mojo_cleanup_push_*` handles named locals (`emit_infra` ~14800-15470); or (b) the record owns a copy of
the key. Next step: choose one, then measure `x = d[s[1:4]]; print(x)` and a loop body with the key
read after its block, then free the fresh `char *` key (slice, `upper()`, concat) through
`free_fresh_read_operand` once the lifetime is covered. A named key must stay unfreed.

**Still open:** the Acceptance bullet "fresh key temp freed after the lookup" (the leak remains for
slice, `upper()` and concat keys). The doc stays open for that free.

### 2026-12-11 (round 2): lifetime measured, free design decided as a guide

**Measured (`compile_to_gimple`, no build):**

- `x = d[s[1:4]]` then `print(x)` in one function. The lowering is
  `_t8 = mojo_cstr_slice_cp(s, ...)`, `_t9 = mojo_dict_subscript_boxed(d, _t8)`,
  then `_t10 = mojo_dict_slot_boxed(d, _t8)`. The key `_t8` is NAMED AFTER the lookup,
  so a free placed at the lookup gives a use-after-free at `_t10`. Confirmed in the
  generated C, not by running it.
- The same key inside a `for` body (`t = t + d[s[1:4]]`) emits
  `_t17 = mojo_cstr_slice_cp(...)`, `_t18 = mojo_dict_subscript_boxed(d, _t17)` inside
  the loop. There is no re-read here, but the lowering does not know that when it
  records the key.

**Why the obvious free sites are wrong:**

- Statement-end free (`claim_fresh_temp`, `emit_statement_temp_frees`): the record
  outlives the statement (`x = d[...]` read by a later `print(x)`), so it frees too early.
- Block-end free (`_open_block_scope` / `_close_block_scope`): those close only
  `var` shadows. They are not a free lifetime, and a key recorded in an `if` body can
  still be re-read after it.
- Function-exit free through `_scope_live` (`_emit_scope_frees` at each return and
  fallthrough): a key temp inside a loop is overwritten on each iteration, so only the
  last key is freed and the rest leak. A return before the lookup frees an unassigned
  `_tN`. Neither is safe without a definite-assignment proof for temps, and no such
  proof exists here.

**Decision needed (the doc's options (a) and (b)):**

- **(b) the record owns its key.** Recommended. Replace the record's key with a
  runtime-owned copy whose lifetime is the dict's, so a free is never needed at the
  lowering site. Costs one allocation per read, which is the leak-free trade. The
  runtime gains `mojo_dict_subscript_boxed_owned` (or the record holds the key in a
  per-dict string table freed by `mojo_dict_destroy`). Reads then never free the key
  themselves, and the leak is closed by the dict's own teardown.
- **(a) scope-exit free.** Rejected for now. It needs a definite-assignment analysis
  of temps that `_scope_live` does not have.

**Plan for the next round (option b):**

1. Runtime: add the owned-key path to `runtime/fire_runtime.c` and its header. A key
   copy is held by the dict and freed in `mojo_dict_destroy`. Lands with a C-level
   unit check if one exists for the dict runtime.
2. Lowering: in `emit_calls._ls_dict` (line ~18184) and `_ls_dict_subclass`
   (~18453), route a FRESH `char *` key (slice, `upper()`, concat: the
   `is_fresh_container_operand` predicate) to the owned variant. A named key keeps the
   borrowed path, so `d[k]` output is unchanged.
3. Tests, in `test_dict_subscript_slice_key_regress.py`: a shape assertion that the
   fresh key goes to the owned variant, and a named-key assertion that it does not.
   Add a linked run that exercises `x = d[s[1:4]]; print(x)` and the loop shape. Pins:
   `test_dict_slot_read_regression.py`, `test_dict_none_key.py`.
4. Doc: delete this file in the commit where the named test passes and the owned path
   is in place. Until then the leak remains for slice, `upper()` and concat keys.

**Still open:** the Acceptance bullet "fresh key temp freed after the lookup". The routing
fix above is landed, and its test passes. The doc stays open for the free.

### 2026-12-11 (round 3): option (b) as written does not free the key; corrected plan

Re-reading round 2 against its own step 4: "Until then the leak remains for slice, `upper()`
and concat keys." Option (b) gives the RECORD a dict-owned copy, but the fresh `char *` temp
`_tN` from `mojo_cstr_slice_cp` / `string_upper` / concat is still never freed. So (b) moves the
ownership of the copy into the dict and leaves the leak where it was. It does not satisfy the
Acceptance bullet "the fresh key temp is freed after the lookup". Do not build it as written.

**Corrected plan (option (c): adopt-and-free at the lookup, dict-owned copy interned by content):**

1. Runtime (`runtime/fire_runtime.c`, header `runtime/fire_runtime.h` near `mojo_dict_subscript_boxed`
   at line ~1983): add `char *mojo_dict_adopt_key(MojoDict *d, char *key)`. It returns a copy of
   `key` owned by the dict. Copies are interned by content in a per-dict set, so repeated reads of
   the same key string reuse one copy, and memory is bounded by distinct keys (the same bound the
   dict's own slots have). The set is freed in `mojo_dict_destroy` (add a field to `MojoDict`,
   header line ~1793, initialised in `mojo_dict_init`). Do NOT reuse the slot's stored key pointer:
   `del d[k]` frees it, and a later re-read would then dangle.
2. Lowering: in `emit_calls._ls_dict` (line ~18113) and `_ls_dict_subclass` (~18421), take the
   index NODE (currently not passed in; `_lower_subscript` has it). When
   `gen._is_fresh_container_operand(node, iv)` is true, emit
   `_tA = mojo_dict_adopt_key(ov, iv)` AFTER the `mojo_dict_subscript_boxed` read, free `iv`
   via `ginf.free_fresh_read_operand(gen, node, 'char *', iv)` right then, and record
   `_tA` (not `iv`) with `_record_dict_read_src` so every later re-read by name uses the
   dict-owned copy. A named key (`d[k]`) takes the unchanged path, so its output is identical.
3. Why this is safe on the lifetimes the round-2 measurement found: the re-read `mojo_dict_slot_boxed(d, _tA)`
   and the `x = d[...]` alias read `_tA`, which lives until the dict dies, not the statement. The
   fresh `_t8` is freed behind the lookup in the same basic block, and nothing names it afterwards.
   A key inside a loop body is adopted and freed per iteration, against that iteration's temp.
4. Tests in `test_dict_subscript_slice_key_regress.py`: (i) shape: a fresh slice key emits
   `mojo_dict_adopt_key` and a `free` of the key temp after the lookup; (ii) named key `d[k]` emits
   neither; (iii) linked run `x = d[s[1:4]]; print(x)` prints `42`, and the 1000-iteration loop sum
   still matches. Pins: `test_dict_slot_read_regression.py`, `test_dict_none_key.py`.
5. Doc: delete this file only in the commit where (i)-(iii) pass. The leak is closed for slice,
   `upper()` and concat keys by step 2.

**Open decision for the controller (non-blocking):** interning by content costs one string
compare per distinct key per read (a hash would make it O(1)). Recommended: a simple FNV hash
set, which is a few dozen lines and avoids a per-read linear scan.

**Still open:** the Acceptance bullet "fresh key temp freed after the lookup". The routing fix from
round 1 is landed and its named test passes (verified 2026-12-11: 5/5 PASS under memslot 8 GB).
