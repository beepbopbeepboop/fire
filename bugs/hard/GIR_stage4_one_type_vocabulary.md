# GIR stage 4: two type vocabularies disagree; decide the one before `var_types` holds `Type`

Design work (hard class): decide this before any more stage-4 migration. Written 2026-11-23,
reviewing stage 4 of the GIR plan.

## The goal, and what exists

Stage 4's goal is "`var_types` holds `Type`": the 2,400 string tests become `Type` methods. What
landed is a BRIDGE. About 40 string predicates on `TypeLattice` (`mojo/middle/types.py`), such as
`is_cstr(t: str)` and `is_int_word_or_voidp(t: str)`, plus codemods that route ~1,300 tests through
them. That is the right first step: every test now has one spelling to change later. But:

1. **Two vocabularies.** `mojo/ir/types.py` (the plan's rule 1: "No new type-compatibility logic
   outside `mojo/ir/types.py`") defines `Type` and `type_named`. The string predicates are a second
   classification, and they disagree with it:
   - `type_named('char')` is `I8`, a signed 8-bit int, so `Type.is_int()` is True for `char`. But
     `TypeLattice.is_int('char')` is False, and `char` has its own `is_char`.
   - `type_named('long')` IS `type_named('int64_t')` (the same interned object, LP64). But the
     backend distinguishes `is_c_long` from `is_word`.
   - `type_named('bool')` IS `type_named('_Bool')`. But the backend has `is_cpp_bool` beside `is_bool`.
   - `Type.is_int()` excludes `_Bool` (kind `bool`). The string `is_int` excludes it too, but
     `is_cpp_int_scalar` includes both bools.
   The backend's distinctions are SPELLING distinctions: it prints `char` vs `int8_t` and `long` vs
   `int64_t` differently, and the C++ printer needs `bool`. Interning by C semantics loses them. So
   "`var_types` holds `Type`" as `mojo/ir/types.py` is written today would change generated text.
2. **Union-shaped predicates.** Nine predicates name a historical tuple, not a concept:
   `is_int_word_or_bool`, `is_int_word_or_voidp`, `is_word_or_cstr`, `is_int_word_or_none`,
   `is_word_or_none`, `is_word_or_bytes`, `is_word_or_list`, `is_word_or_unsolved` and
   `is_int_word_or_unsolved`. Some were added in W0 by the orchestrator, some later. Each one
   freezes an accident of some call site into the vocabulary, and none maps to a `Type` method.
3. **`None` / `''` / `'unknown'` are not types.** The backend passes them as "unsolved". The
   predicates answer False (or True, for `is_unsolved`) for them, and `ends_in_star(None)` answers
   False where `.endswith` used to raise, so a caller with a missing type now silently takes the
   "not a pointer" branch. A `Type` world needs an explicit `UNSOLVED` (or `Optional[Type]`), not
   magic strings.

## Decisions needed (with the trade-offs)

A. **Where the vocabulary lives.** Option 1: `TypeLattice`'s predicates delegate to
   `type_named(t)`, so `mojo/ir/types.py` is the one source and the string API is a thin adapter.
   Option 2: `TypeLattice` stays the source and `mojo/ir/types.py` follows it. Option 1 is what the
   plan's rule 1 says. It requires (B).

B. **Spelling-preserving types.** Either `Type` keeps the source spelling (an interned
   `(semantic type, spelling)` pair, so `char` and `int8_t` are distinct objects that share a
   class), or the backend is changed to print one canonical spelling per class, which changes
   generated C and needs its own review. The first is behaviour-preserving and lets the migration
   stay byte-identical.

C. **Union predicates.** Freeze them: add no new ones, and the codemod emits an `or` of class
   predicates instead. When a call site moves to `Type`, its union becomes the `or` of `Type`
   methods. Then delete the nine.

D. **Unsolved.** Pick `Optional[Type]` (None = unsolved) or an `UNSOLVED` sentinel `Type`, and
   decide whether `'unknown'` and `''` are one thing (today `is_unsolved` says yes, while several
   hand-written tuples named only `''`, which now ask `is_no_type`, the exact `''`-only predicate that
   does not take `'unknown'`: the 2026-11-23 exact-rewrite fix).

## Then the migration (each step byte-identical on `tools/c_oracle.py`, closure check per step)

1. Implement (B) in `mojo/ir/types.py`, then make every `TypeLattice.is_*` delegate to it. Pin the
   equivalence in `test_type_lattice_predicates.py`.
2. Move ONE side table to `Type` (for example `_elem_types`), with `type_named` at the writers and
   `.name` at the text edge. Measure, then do the next table.
3. `var_types` last: it has about 730 references.

## Related

- The exact-rewrite fix (landed 2026-11-23): the widened tuple rewrites are exact, so the bridge starts
  from exact predicates.
- The honest census (2026-11-23, `test_type_string_ratchet.py`): about 930 string tests before the rewrites.
- The single-type equality codemod (landed 2026-11-23): the cheap mechanical part.

## Status

### 2026-11-23: decisions A-D and migration step 1 LANDED

- **A.** `mojo/ir/types.py` is the source. Every `TypeLattice.is_*` that is a spelling test (all but
  `is_pointer`, `ends_in_star`, `is_unsolved`, which are structural or about the unsolved marker)
  calls `gir_types.spelled(t)` and one `Type` method (`is_word`, `is_cstr`, `is_ranked_int`, ...).
  Each answers EXACTLY the spellings it did: `test_type_lattice_predicates.py` keeps ANSWER_KEY
  unchanged and adds `check_legacy_equivalence` (every predicate against its old literal over 70
  probes, including `char*`, `long long`, `ssize_t`, padded text) and `check_type_vocabulary`.
- **B. Design: intern by spelling, share a class.** `type_named(name)` returns one object per C
  spelling. A spelling that is a class's own name is the canonical object (`I64`, `I8`, `BOOL`); any
  other (`long`, `int8_t`, `bool`, `ssize_t`, `unsigned int`) is a new `Type` with the same kind,
  bits and signedness and `cls` pointing at the canonical one. `trivially_convertible`,
  `mismatch_class`, `same_pointee` and `cast_is_legal` compare `.cls` instead of identity, so
  `long` is still `int64_t` to GIMPLE. A pointer to a spelled type has the matching pointer class.
  Chosen over canonical printing (which changes C) and over a pair `(class, spelling)` (a second
  object per use). `BASE_TYPES` still maps to the canonical types, so `reader.py`, `verify.py`
  and `build.py` are unchanged. `spelled(t)` is `type_named` that answers `OPAQUE` for text it would
  normalise (`char*`), since predicates answer for exact spellings only. `Type.ranked` marks the 13
  spellings of the arithmetic lattice (`RANKED_SPELLINGS`, pinned equal to `generated_dispatch`).
- **C.** The nine union predicates carry "frozen: no new callers; compose class predicates instead"
  and are pinned by the test. Nothing of that shape was added.
- **D.** `None`, `''`, `'unknown'` are untouched: every predicate answers what it did; `is_unsolved`
  stays string-level. No predicate's membership changed.
- Verified: `tools/c_oracle.py check` identical C on 285 programs and C++ on 35 coroutine programs.

**Next (migration step 2):** move ONE side table, `_elem_types`, to `Type`: `type_named` at its
writers, `.name` at the text edge, then the predicates take the `Type` directly (add `Type`-taking
overloads beside `spelled`). Measure the C diff per table, then do the next. Step 3 (`var_types`)
stays last. `is_pointer`/`ends_in_star` need a `Type` form before they can delegate; the union
predicates go when their callers become `or` of class methods.

### 2026-11-28: step 2 implementation guide (`_elem_types` -> `Type`)

Step 2, as `the GIR plan` states it: move ONE side table, `_elem_types`, so its values are `Type`.
`type_named` at the writers, `.name` at the text edge, then the predicates take the `Type`
directly. This section is the executable plan: the census, the exact sites, the order of landings
with the check each one runs, and the risks — each marked measured or open.

Scope, stated once: **`_elem_types` only.** `_nested_elem_types`, `_return_elem_types`,
`_param_elem_types`, `_global_elem_types`, `_field_elem_types`, `_dict_val_types` and `var_types`
stay string-valued in this step, so every cross-table copy into `_elem_types` is a CONVERSION
point, not a migration (§2, §6). A `Type` object is never a dict KEY anywhere in this design
(`_elem_types` is keyed by temp name), so this step does **not** touch the "a `Type` cannot be a
compiled-path dict key" question — `mojo/ir/types.py:142` `_INTERN: dict[str, Type]` is str-keyed
already, and it is populated on the compiled path today (`mojo/ir/build.py:219` calls `type_named`
from `_cast_ex`), which is the measured proof that a `dict[str, Type]` store+load works self-hosted.

#### 1. Measured census (2026-11-28, AST over `mojo/**/*.py` + `gimple_codegen.py`)

412 raw occurrences of the bare name `_elem_types` in `.py` files; **336 are code references**
(the other 76 are comments and docstrings). Grep without a word boundary reports 710 because it
also matches `_nested_elem_types`, `_field_elem_types`, `_return_elem_types`, `_param_elem_types`,
`_param_list_elem_types`, `_global_elem_types`, `_cpp_list_local_elem_types`,
`_dict_val_elem_types`.

| shape | n | notes |
|---|---|---|
| `gen._elem_types[k] = v` (subscript store) | **159** | the writer set; §2 |
| `k in gen._elem_types` (membership test) | **60** | presence only, no value read |
| `gen._elem_types[k]` (subscript read) | **55** | read shape; §4 classifies where the value goes |
| `gen._elem_types.get(...)` | **39** | only 3 pass a `'int64_t'` default |
| `gen._elem_types.pop(k, None)` | **6** | absence-restore, stays as is |
| `gen._elem_types.setdefault(...)` | **5** | all in `emit_funcs.py` |
| whole-table store (`gen._elem_types = ...`) | **3** | reset, scratch install, restore |
| `st.fs_elem_types = gen._elem_types` / back | **2** | save/restore around a nested func |
| `.clear()` + `.update()` pair | **1** | `module_gen.py:22066`, method-refusal rollback |
| `dict(self._elem_types)` (whole-table copy) | **1** | `module_gen.py:22047` |

Per file (code references): `emit_calls.py` 71, `emit_exprs.py` 62, `emit_stmts.py` 56,
`emit_methods.py` 50, `emit_infra.py` 34, `emit_loops.py` 19, `emit_resolve.py` 14, `emit_funcs.py` 7,
`module_gen.py` 6, `loops_shared.py` 6, `resolve_shared.py` 5, `stmts_shared.py` 4,
`cpp_core.py` 1, `gimple_codegen.py` 1.

Mediated reads: **59 `gen._elem_of(...)` call sites** in 10 files (`emit_calls` 17, `emit_stmts` 13,
`emit_methods` 10, `emit_loops` 7, `emit_infra` 4, `emit_exprs` 3, `loops_shared` 2,
`emit_resolve` 1, `stmts_shared` 1, `gimple_codegen.py:5911` the delegate).

Text-shaped helpers that consume an element type: **70** `TypeLattice.list_suffix(...)` /
`TypeLattice.slot_kind_byte(...)` call sites in the tree, of which 15 take an `_elem_of` result
directly and the rest take a local bound from it (or from `_elem_types`) a few lines earlier.

The census is re-derivable; this is the exact script (a `file:line` here is an anchor, the
file + shape + RHS is the stable identifier, and other lanes are editing these files):

    python3 - <<'EOF'
    import ast, os
    for dp, dn, fns in os.walk('mojo'):          # + 'gimple_codegen.py'
        for f in fns:
            p = os.path.join(dp, f)
            t = ast.parse(open(p).read())
            for n in ast.walk(t):
                if isinstance(n, ast.Attribute) and n.attr == '_elem_types':
                    print(p, n.lineno, ast.unparse(n)[:90])
    EOF

#### 2. The writer sites (all 159), and what each one must become

The chokepoint asked for by the plan is missing: there is no `elem_put`. Recommended shape (one
function, next to `_elem_of` in `emit_infra.py`):

    def _elem_put(gen, name: str, value) -> None:
        # None -> no entry (absence is "no key", see _declare_var's pop);
        # str -> type_named; Type -> as is; anything else -> store unchanged.

and every store site calls it. Classification of the 159 RHS expressions:

- **53 RHS expressions are string text: 52 pure literals in only 5 distinct spellings** — measured
  by collecting every `Constant(str)` RHS: `char *` 33, `MojoList *` 8, `int64_t` 6, `MojoBytes *` 4,
  `double` 1 — plus one conditional over two of them (`emit_methods.py:1995`,
  `'char *' if method == 'groups' else _re_result_elem(subj_t)`). All 5 spellings round-trip
  through `type_named` (`type_named(s).name == s`, measured), so `.name` at a text edge is
  byte-identical for every literal writer. This is the measurement that makes the `.name` plan
  safe; it is NOT a proof about the derived writers below.
- **71 are a derived local** (`elem`, `_e`, `_se`, `_et`, `_et_noinit`, `_elem_ct`, `elem_ct`,
  `_vt`, `_nd`, `_inner`, `_fl_se`, `_me`, `_elt`, `_cel`, `_ge`, `actual_elem`, `prev_elem`,
  `_pt_arg`, `_gsi['et']`, `slot_elem`, `slot_elems[i]`, `_struct_elem_ctype(codes)`,
  `_re_result_elem(at)`, `_callable_return_elem_type(gen, expr)`).
- **20 copy from `_elem_types` itself** (`= gen._elem_types[src]`), i.e. value-preserving.
- **6 copy from a DIFFERENT string table and are real conversion edges**:
  `emit_calls.py:13219` (`_return_elem_types[fname_raw]`), `emit_infra.py:748`
  (`_global_elem_types`), `emit_funcs.py:4344` and `:5823` (`_param_elem_types`), and the three
  `_nested_elem_types[ov]` copy arms at `emit_calls.py:14153-14154`, `:14333-14334`,
  `:14394-14395` (see the risk in §6).
- **2 already call `_as_str` on the RHS** (`emit_infra.py:748`, `:8621`) — those become
  `type_named(_as_str(...))`, i.e. the `_as_str` moves inside the chokepoint.
- **3 read `_elem_types` with `.get` on the RHS** (`emit_calls.py:14336`, `:14397`,
  `emit_methods.py:6481`) and inherit the table's value type, so nothing to do beyond the chokepoint.

Exact store lines, by file:

    emit_calls.py (35): 4211, 7170, 7612, 7770, 7821, 7962, 8017, 8024, 8158, 8162, 8172,
      8200, 8224, 8318, 8335, 8363, 8457, 8487, 8823, 13003, 13217, 13219, 13706, 14092,
      14153, 14154, 14333, 14334, 14336, 14338, 14394, 14395, 14397, 14399, 14965
    emit_methods.py (35): 1029, 1446, 1956, 1995, 1999, 2059, 2605, 3663, 3680, 3683, 4330,
      4368, 4378, 4387, 5400, 6481, 6604, 6874, 6896, 6972, 6980, 7184, 7327, 7375, 7621,
      7628, 8102, 8105, 8113, 8117, 8123, 8625, 8636, 8642, 9837
    emit_exprs.py (26): 880, 1056, 1370, 1881, 1892, 2074, 2098, 2571, 2606, 2649, 2655,
      2848, 3761, 4351, 5517, 5545, 5562, 5579, 5596, 5832, 6280, 8115, 9035, 9084, 9392, 9464
    emit_infra.py (18): 748, 2666, 6406, 6421, 6471, 6903, 6907, 6982, 6986, 7049, 7070,
      7110, 7128, 7637, 7643, 7650, 8621, 9158
    emit_stmts.py (17): 386, 631, 636, 645, 725, 804, 894, 929, 954, 961, 1080, 1474, 2274,
      2297, 2323, 5584, 5600
    emit_loops.py (14): 653, 693, 711, 722, 724, 820, 1309, 1346, 1564, 1945, 2560, 2929,
      3206, 3994
    emit_resolve.py (5): 5234, 5268, 5353, 5401, 5436
    module_gen.py (3): 8107, 21170, 21640
    loops_shared.py (3): 300, 339, 414
    emit_funcs.py (2): 4355, 5834
    stmts_shared.py (1): 446

Per-site "why" for the ones that are not a plain literal (the rest are `'<one of the 5>'`):

| site | RHS | why it needs `type_named` |
|---|---|---|
| `emit_infra.py:748` | `_as_str(_global_elem_types[k])` | global seeder; str table |
| `emit_infra.py:8621` | `_as_str(slot_elems[czi])` | starred comprehension slot |
| `emit_infra.py:2666` | `_elem_types[src]` | `carry_value_info` copy — stays a copy |
| `emit_infra.py:6903/7070` | `_elem_of(value)` / `_se` | derived from this table after §4 |
| `emit_infra.py:9158` | `prev_elem` | `_restore_binding` inversion, must round-trip |
| `emit_calls.py:13217/13219` | `_pt_arg` / `_return_elem_types[..]` | cross-table inbound, §6 |
| `emit_calls.py:14153/14333` | `_nested_elem_types[..]` | cross-table inbound, §6 |
| `emit_calls.py:8823` | `_elem_types[_copy_src]` | copy |
| `emit_calls.py:7770` | `_callable_return_elem_type(..)` | inference result (str today) |
| `emit_calls.py:4211`, `:13706` | `_elem_ct`, `elem_ct` | derived, str today |
| `emit_methods.py:1446` | `_struct_elem_ctype(codes)` | derived, str today |
| `emit_methods.py:1956` | `_re_result_elem(at)` | derived, str today |
| `emit_methods.py:6481` | `_elem_types.get(dv, _elem_types.get(..))` | copy, may be absent |
| `emit_stmts.py:386/725/804/1474/2274` | `elem`, `_et`, `_et_noinit`, `elem_type`, `_et` | derived |
| `emit_loops.py:1564/1945/2560/3994` | `_et`, `_inner`, `_fl_se`, `slot_elems[i]` | derived |
| `emit_resolve.py:5353/5436` | `et` | derived |
| `module_gen.py:8107/21170/21640` | `_cel`, `_elt`, `_elt` | global-container seeding |
| `loops_shared.py:300/339` | `slot_elem` | caller's `_elem_of` result |
| `emit_funcs.py:4352/5831` | `_as_str(_param_elem_types[..][0])` | parametric-annotation seed |
| `stmts_shared.py:446` | `_elem_types[ev]` | copy |

Two declarations change with the table: `gimple_codegen.py:2477`
`self._elem_types: dict[str, str] = {}` becomes `dict[str, gir_types.Type]`, and
`gimple_codegen.py:5910` / `emit_infra.py:2776` `_elem_of(...) -> str` becomes `-> Type`.
`emit_infra.py:1106` `self.fs_elem_types: dict = {}` is already untyped.

#### 3. Sentinels: which non-`Type` values must keep working

Measured, not assumed:

- **`None` is not a stored value** — no writer assigns it. "No element type" is the ABSENT KEY:
  `_declare_var` pops the key when its `elem` argument is `None` (`emit_infra.py:6406-6408`), and
  the `else` arm of `_elem_put` must keep that meaning (a `None` must never become an entry, or
  the 60 `in` tests start answering True for the 6 `.pop` sites).
- **`''` and `'unknown'`** are not written by any of the 52 pure literal stores and not returned by
  `_elem_of` (which answers `'int64_t'` for absence). They can only arrive through the six
  cross-table inbound edges in §2. Today two readers test for them by spelling:
  `stmts_shared.py:410` `elem_type != 'unknown'` and `emit_stmts.py:1451`
  `elem_type != 'unknown'`. `type_named('unknown')` round-trips as a struct `Type` spelled
  `unknown`, so `.name` stays byte-identical, but `is_unsolved(Type)` is False where the string
  said True (`mojo/middle/types.py:342`) — so the chokepoint must pass these through unchanged
  (stay `str`) rather than normalise them, and the two comparisons above stay as they are.
- **`_RuntimeKinded`** never enters `_elem_types` (all 14 writes are to `_struct_slot_kinds`:
  `emit_infra.py:313`, `:6977`; `emit_exprs.py:5533`, `:8195`, `:9190`, `:9200`;
  `emit_calls.py:4595`, `:4654`, `:13182`, `:14839`, `:14843`; `emit_methods.py:7280`;
  `emit_resolve.py:5331`, `:5342`). Nothing to do; do not "normalise" the class.
- **A `list` can be stored today**, because three writers copy `_nested_elem_types[..]` verbatim
  (six stores) and that table holds a 2-element list on some paths (`emit_infra.py:7638`, `:7646`,
  `:7648`). See §6; the chokepoint's `isinstance(v, str)` gate is what keeps this from raising.

#### 4. The central readers to change first

**`emit_infra._elem_of` (`:2776`)** is the one accessor every mediated read goes through. Today:

    if name in gen._elem_types:
        _v = gen._elem_types[name]
        if _v is None:                       # explicit "not known"
            return 'int64_t'
        if not _ptr_slot_in_range(_v):       # self-host erased-slot sentinel
            return 'int64_t'
        return _as_str(_v)
    return 'int64_t'

`_as_str` (`fire_compiler.py:4878`) is `return e` with a `-> str` annotation: **CPython identity**,
and on the self-hosted path a claim about the STATIC type of the result. That is what makes it
dangerous here — it is the mechanism by which a value's runtime type is overwritten by the
annotation, so a `Type` handed to `_as_str` keeps its pointer but every later `str` operation
(`+`, `mojo_str_cat`, `strlen`) treats the `Type` struct's address as a `char *`. The `-1` guard
above exists for exactly this class of failure (see its comment and `_ptr_slot_in_range`'s
docstring, `fire_compiler.py:4905`: the self-hosted binary has no collector and a metadata dict
whose slot type unified to `int64_t` hands back a tiny integer as `char *`). After the migration the
guard's test becomes `isinstance(_v, gir_types.Type)` and the return becomes `_v` (not `_v.name`),
because the *predicates* want the Type; only the text edges want `.name`.

New shape:

    def _elem_of(gen, name) -> gir_types.Type:
        v = gen._elem_types.get(name)
        if isinstance(v, gir_types.Type):
            return v
        if isinstance(v, str) and v not in ('', 'unknown'):
            return gir_types.type_named(v)    # transition bridge, see §5
        return gir_types.type_named('int64_t')

and its sibling accessors, all of which today return the raw value or a default:
`gimple_codegen.py:5911` (the delegate), `_dict_val_of` (`emit_infra.py:2805`, a different table,
untouched), and `_save_binding` / `_restore_binding` (`emit_infra.py:9069` / `:9125`, with the
`prev_elem` restore at `:9158`), which carry presence + value and work unchanged for a `Type`.

**Order inside the reader landing matters.** Thirty sites test the *emptiness* of the value:

    or 'int64_t'          emit_calls 7143, 7245, 7334, 13686; emit_loops 3520; emit_stmts 2941,
                          2960, 5736
    if <v>:               emit_calls 8361; emit_infra 6901; emit_loops 2102 (`_e if _e else`)
    if not <v> or ...:    emit_calls 14104; emit_loops 816; emit_stmts 2884
    if <v> and not ...:   emit_calls 7820, 8016, 8023, 8156, 8456; emit_exprs 4349, 4350;
                          emit_infra 7068; emit_stmts 385
    if <v> else 'int':    loops_shared 184; emit_methods 2701, 7585
    <v> if <v> else ...:  emit_stmts 420; emit_loops 2394, 2357, 2362

A `Type` is always truthy (no `__bool__`/`__len__`), so every one of these flips branch the moment
`_elem_of` stops answering `'int64_t'`/`''`-style strings. Two are already `None`-aware
(`emit_loops.py:2567` `elem is not None`, `stmts_shared.py:415` `.get(lp) is None`). Rewrite the 30
to ask presence explicitly (`name in gen._elem_types`, or a new `_elem_has(gen, name)`) in the SAME
commit that changes the return type; the arithmetic answer must stay `int64_t` for "unknown",
which is what the default `I64` above preserves.

**The `_as_str` and f-string sites a `Type` would reach.** Each needs `.name`:

| class | sites |
|---|---|
| `_as_str` over an element value | `emit_infra.py:2796` (in `_elem_of`), `:8717`, `:9176`, `:10475`; `emit_exprs.py:4470`, `:8290`; `emit_calls.py:8239`; `emit_stmts.py:4001` |
| f-string over an element value | `emit_calls.py:1562`, `1563`, `1659`, `1660`, `1787`, `1788` (`f'{_elem} *'`, `f'({_elem} *)…'`) |
| `+ ' *'` | `emit_calls.py:13687` (`_lelem + ' *'`), `:13959` (`tracked + ' *'`) |
| dict/predicate lookup keyed by spelling | `emit_exprs.py:4473` (`et in _TYPE_FLOAT`), `emit_infra.py:10476` and `emit_stmts.py:4000` (`{'char *': 'p', 'double': 'd'}.get(et)`) |

**The f-string class is invisible to the C oracle.** `Type.__repr__` returns `self.name`
(`mojo/ir/types.py:138`), so `f'{t}' == t.name` in CPython — measured — and `mojo/ir/build.py`
already relies on that. A missing `.name` at those six sites therefore produces IDENTICAL C under
`python3 tools/c_oracle.py check` and only fails on the self-hosted path. The `_as_str` class
behaves the same way (identity in CPython). Only two classes here are caught by the oracle: the
`_TYPE_FLOAT`/kind-map lookups (they answer wrong in CPython: `list_suffix(F64)` is `'int'`, not
`'double'`) and `+ ' *'` (a loud `TypeError` in CPython, because `Type` has no `__add__`).

**The two `TypeLattice` helpers that must gain a `Type` form before anything else does.**
`list_suffix` (`mojo/middle/types.py:771`) and `slot_kind_byte` (`:780`) each begin with
`elem in _TYPE_FLOAT`, a plain dict lookup. Measured: `list_suffix(type_named('double')) == 'int'`
and `slot_kind_byte(type_named('double')) == 'i'` — where the spellings give `'double'`/`'d'`. A
`double` element in the table (`emit_infra.py:6986` is the list-of-floats literal writer) would
therefore emit `mojo_list_set_int`/`append_int` for a float list. Both become three lines over
`_as_type` + `is_ranked_float()`, keeping their falsy guard first so `None`/`''` still answer
`'int'`/`'i'` instead of raising inside `type_named`:

    t = _as_type(elem) if elem else None
    if t is not None and t.is_ranked_float(): return 'double'

**`join` / `join_all` (`types.py:687`, `:728`)** over a list of `Type` returns `t1` (a `Type`) when
the two are the same object and the literal `'int64_t'` otherwise, and its rank tables
(`_TYPE_FLOAT.get(t1, 0)`, `_TYPE_SIGNED/UNSIGNED`) answer 0 for a `Type`. Its one caller over
element types is `resolve_shared.py:1679` (`join_all(acc)` in `_infer_return_elem_type`), whose
result is written into the string table `_return_elem_types` (`module_gen.py:13315`). Either give
`join` an `_as_type` bridge or map its result through `.name` at that one write — do not leave it
mixed.

#### 5. Order of landings (each a small commit, nothing else in it)

**L0 — measure before changing anything.** Add a temporary counter to the writers (the six
non-literal ones listed in §2 are enough) recording every `(raw, type_named(raw).name)` pair that
differs, then run `python3 tools/c_oracle.py check --base master` (it dumps the whole of
`tools/pydiff_corpus` twice). Expected: empty (all 5 literal spellings round-trip, measured). If it
is not empty, the affected spelling must be kept as text at the `.name` edge — this is the one
measurement that decides whether `.name` is a no-op for this table.

**L1 — the writer chokepoint, storing `Type | str | None` unchanged behaviour.** Add `_elem_put`
(§2), route the 159 stores through it, and change the two annotations. The function normalises
`str -> type_named(str)` except the sentinels of §3, and pops on `None`. No reader changes, so the
table is now half-`Type` and half-`str`, which is fine because `_elem_put` is the only writer and
`_elem_of` is the only reader that matters. Verify: `tools/c_oracle.py check --base master`
(byte-identical C — nothing reads a Type yet), `python3 test_type_string_ratchet.py`,
`python3 test_type_lattice_predicates.py`.

**L2 — `list_suffix` / `slot_kind_byte` accept a `Type`.** The `_as_type` form in §4, plus extend
`test_type_lattice_predicates.py::check_type_inputs` to assert `list_suffix(Type(s)) ==
list_suffix(s)` and `slot_kind_byte(Type(s)) == slot_kind_byte(s)` over `WIDE_PROBES`. This must
land before L3, otherwise the first `Type`-valued element read changes generated C. Verify:
`test_type_lattice_predicates.py`, `tools/c_oracle.py check` (still byte-identical — nothing stores
a `Type` yet beyond L1, and L1's `Type` values are already Type-vs-str equivalent).

**L3 — the reader flip.** `_elem_of` returns `Type` (§4 new shape), the 30 truthiness sites are
rewritten to presence tests, and the `_as_str`/f-string/`+`/lookup sites in the §4 table get
`.name`. Verify, in this order:
1. `python3 tools/c_oracle.py check --base master` — byte-identical C on 285 pydiff + 35 cpp
   programs. This catches the `_TYPE_FLOAT` class and the `+` class.
2. `python3 -c "import ast; ast.parse(open(f).read())"` over every touched file (the codemod
   lesson in `the GIR plan` §5).
3. `python3 test_type_lattice_predicates.py` and `python3 test_type_string_ratchet.py`
   (`--counts`, then lower `BASELINE` if any spelling test disappeared).
4. `python3 test_gimple_runner.py` — full file; the cases that matter for this step are the ones
   that assert element-type semantics across a copy and a call boundary, e.g.
   `test_gimple.py::test_a_string_passthrough_beside_an_int_one_keeps_its_own_elements`
   (`test_gimple.py:10616`, docstring at `:10622`: "a string value records no element type of its
   own" — the absent-key semantics the 30 truthiness rewrites must preserve) and
   `test_gimple_runner.py:4347` (`gen._elem_of` → `slot_kind_byte`).
5. `python3 compile_stdlib.py` + `python3 build_stdlib_dylib.py`: `skip <module>:` count must not
   increase and `FAILED: N (E expected, U unexpected)` must not gain a `U`.

**L4 — the predicate tail (prerequisite for step 3, not for this table).** 23 `TypeLattice`
predicates test the spelling by equality and answer **False** for a `Type` that the string says
True for — measured for `is_c_int`, `is_i8`, `is_short`, `is_c_float`, `is_generator`, `is_word_ptr`,
`is_const_cstr`, `is_fp16`, `is_none_type`, `is_u32`. Full list of the 23:
`is_unsolved`, `is_no_type`, `is_generator`, `is_async`, `is_bound_method`, `is_memoryview`,
`is_struct_fmt`, `is_siter_bytes`, `is_module_loader`, `is_word_ptr`, `is_const_cstr`, `is_short`,
`is_ushort`, `is_unsigned_int`, `is_fp16`, `is_none_type`, `is_c_int`, `is_i8`, `is_i16`, `is_i32`,
`is_u16`, `is_u32`, `is_c_float`. (`is_pointer` and `ends_in_star` already have a `Type` branch;
`check_type_inputs` currently iterates only `LEGACY`, its 36 pre-delegation entries — the 29 that
use `_as_type` plus a few composed/string-only ones — so these 23 are untested for a `Type` input,
which is why the gap is silent.) No element-type call
site uses any of them today, so L4 can land after L3; add a `Type` branch (or `_as_type` + a `Type`
method) plus the `check_type_inputs` coverage, because `var_types` will reach them.

**L5 — the self-host check.** `python3 tools/c_oracle.py check --base <L0 sha> --closure`
(5-8 min, ~6 GB, memslot-reserved). This is the ONLY check that sees the f-string and `_as_str`
classes; do not report step 2 done without it.

A sane intermediate state between L1 and L3, if the round must stop early: the table holds a mix of
`str` and `Type`, `_elem_of` coerces what it finds (`isinstance(v, str) -> type_named`), every
`list_suffix`/`slot_kind_byte` accepts both (L2), and every caller behaves exactly as before
because no `Type` is ever handed to a text edge. That state is byte-identical and safe to leave for
a session. The predicates need no work for it: `TypeLattice`'s 29 spelling predicates already go
through `_as_type` (`mojo/middle/types.py:34`), which passes a `Type` through and sends a `str` to
`spelled`, so they answer the same for both forms (`check_type_inputs` pins that). What is NOT safe
and must not be committed: `_elem_of` returning `Type` while the 30 truthiness sites are unchanged.

#### 6. Risks, each with its status

1. **Spelling round-trip is not guaranteed in general.** `type_named` normalises: measured
   `'const char * *' -> 'const char **'`, `'  MojoList *' -> 'MojoList *'`, `'  jmp_buf *' ->
   'jmp_buf *'` over all type-ish literals in the backend. None of those three reaches `_elem_types`
   today (they are `_new_val`/decl text at `emit_exprs.py:2237`, `emit_loops.py:409`,
   `emit_infra.py:6847`), but it is why L0 exists and why the chokepoint must not be applied
   blindly to arbitrary text.
2. **`'int'` vs `'int64_t'` is a real distinction here.** `type_named('int')` is `INT`, `int64_t`
   is `I64` (`mojo/ir/types.py:157-158`). No literal writer stores `'int'` (measured: the 5 spellings are
   above), but a derived writer could. `.name` preserves both and `is_word` answers False for `INT`
   exactly as it does for the string, so the export is safe either way — but `_elem_of`'s "unknown"
   default must stay `int64_t` (I64), never `int`.
3. **Same-basename type strings vs interning.** Interning is by exact spelling, so `Foo *` and
   `struct Foo *` are two objects whose `.name` round-trips; the identity comparisons in
   `join`/`join_all`/`trivially_convertible` therefore already agree with the string `==` for this
   table. A `struct X *` tag keeps its tag in `.name` (`ptr_to(struct_named('struct X'))` names it
   `struct X *`), measured.
4. **`'MojoTuple_*'` synthesized names** are typedef'd struct names (no `struct ` prefix), so they
   become `struct_named('MojoTuple_<hash>')` and `.name` is exact. They reach `_elem_types` only as
   element types of tuples-in-lists; nothing about the synthesized name is re-derived from the
   `Type`, so hashing stays in `mojo/middle/types.py` (`:1730`) and is not touched.
5. **`_nested_elem_types` is not always a `str`.** Annotated `dict[str, str]`
   (`emit_infra.py:749`) but written a 2-element list at `:7638`, `:7646`, `:7648`, and three
   `_elem_types` writers copy it verbatim (six stores: `emit_calls.py:14153-14154`,
   `14333-14334`, `14394-14395`, each guarded by `if ov in gen._nested_elem_types`). Whether a list
   can actually reach `_elem_types` is **open**: `_elem_of` would today do `_as_str(list)` →
   `str(list)`, which would be visible in emitted C, and no such C is observed. The chokepoint must
   therefore gate on `isinstance(v, str)` and pass anything else through, and L0 should log it if
   it ever fires.
6. **The scratch-dict pool mixes value types.** `resolve_shared._scan_scratch_dict` (`:1532`) hands
   out one pooled dict per nesting depth and the pool is indexed by depth only, so the same physical
   dict can serve `var_types` (str) in one scan and `_elem_types` (Type) in the next
   (`:1607` / `:1624` / `:1626`). Whether the compiled path tolerates a table whose slot kind flips from `char *`
   to a struct pointer is **open**. If the closure check (L5) flags it, give `_elem_types` its own
   pool index or a `dict` per scan; do not special-case the type inside the pool.
7. **`emit_calls.py:13219` reads `_return_elem_types[fname_raw]` with no default**, so absence
   raises `KeyError` today; the writer must keep that and not silently accept a missing entry.
8. **`_declare_var`'s `elem` parameter is a second writer entry point** (`emit_infra.py:6331`,
   stored at `:6406`, popped at `:6408`). It must call the chokepoint like any other writer, and its
   own `ctype = _as_str(ctype)` guard (`:6358`) must NOT be extended to `elem` — that is the exact
   line that `strlen()`s garbage on the self-hosted path.
9. **Not touched: `_RuntimeKinded`, `_dict_val_types`, `_actual_types`, `var_types`.**
   `_actual_types` is read beside `_elem_types` in several predicates and stays a string; a caller
   that compares the two tables' answers must convert, not assume they agree in representation.

#### 7. Open questions (measure, do not assume)

- Does any `'unknown'` / `''` / `'void'` value actually reach the table through the six inbound
  edges? L0's log answers it; §3's pass-through rule is safe either way.
- Does a `list` value reach `_elem_types` (risk 5)? Same log.
- Does the scratch-pool value-kind flip compile self-hosted (risk 6)? L5 answers it.
- Is `f'{type}'` on the compiled path `__repr__`-dispatched or a reflective field dump? Not
  measured here. Irrelevant to correctness if every f-string site takes `.name`, which is why §4
  lists them all rather than relying on the question's answer.

### 2026-11-28: L1 landed (the writer chokepoint; canonical names, not `Type` objects)

`_elem_put(gen, name, value)` now lives beside `_as_type` in `mojo/middle/types.py`
(cycle-safe for the middle tier, which no backend module can import back) and owns all **159**
writer sites — the census's exact count: `emit_calls` 35, `emit_methods` 35, `emit_exprs` 26,
`emit_infra` 18, `emit_stmts` 17, `emit_loops` 14, `emit_resolve` 5, `module_gen` 3, `emit_funcs` 2,
`loops_shared` 3, `stmts_shared` 1. Semantics: `None` pops the key (absence is "no element type"),
`''`/`'unknown'` pass through, a `str` is canonicalised through `type_named(...).name`, a `Type` is
stored as its `.name`.

**One measured deviation from this guide: L1 stores the canonical NAME, not the `Type` object.**
Storing the object here is not byte-identical: `Type` has no `__str__`, so every `_as_str` /
f-string read of the table that has not been converted yet emits the object's repr into the C, and
`_elem_of`'s `_ptr_slot_in_range` compares a `Type` against ints. Measured: four corpus programs
(`containers/04,05,06,07`) failed with `TypeError: '<=' not supported between instances of 'int'
and 'Type'`. The object flip is L3's reader change, and the chokepoint is where it will happen.

L2 landed with it: `list_suffix` / `slot_kind_byte` now read `.name` for the `_TYPE_FLOAT`
membership and pass `_as_type(elem)` to the predicates, so a `Type` and its spelling answer
identically (measured over `char *`, `int64_t`, `double`, `MojoList *`, `MojoBytes *`, `''`,
`'unknown'`).

Deliberately NOT changed here: the `dict[str, str]` annotation (`gimple_codegen.py`) and
`_elem_of -> str`. The self-hosted compiler types dict reads from the annotation, so re-typing the
table at L1 would change the compiled compiler's own C; that belongs with L3's reader flip.

Verification (all on the L1 tree):
- `python3 tools/c_oracle.py check --base master` (`3a51eaabf`): **all 288 programs generate
  identical C**, **all 35 coroutine programs identical C++**.
- six element-type-heavy corpus programs' `.ci` byte-identical before/after.
- whole closure: dump clean (no module-compile error, 0 stubs), `gcc -x c -fgimple` **0 errors**.
- `test_type_string_ratchet.py` and `test_type_lattice_predicates.py` pass.
- corpus 288: OK 186 / WRONG 85 / CRASH 13 / ERROR 2 / GCC 2 (unchanged); compile_stdlib 610
  passed / 0 failed; runner 688 passed / 0 failed.

Next: L3 (`_elem_of` returns `Type`, the 30 truthiness sites become presence tests, the §4
`_as_str`/f-string/`+`/lookup edges get `.name`, and the two annotations flip) with the guide's
five-step verification. L2 is already in place for it.

### 2026-11-28: L3 attempted, measured unsafe at the `_elem_of` seam — corrected plan

Flipping `_elem_of` to return `Type` was implemented and measured before any landing. It breaks the
backend's C-TYPE flow, not just the guide's ~50 text edges: all 59 call sites feed C-type contexts,
e.g. `_declare_var(vn, elem)` (the loop variable's own ctype), `gen._cast(elem, t)`,
`_actual_types[...] = elem`, a subscript read's result type (`_ls_list`/`_ls_dict` return it), and
`_struct_name_of` / `_dict_subclass_of` / `_safe_coerce_emit`. Measured within minutes on
`containers/06_nested_lists`: `TypeError: can only concatenate str (not "Type") to str` in `_cast`;
`'Type' object has no attribute 'startswith'` in `_struct_name_of` (reached from
`_lower_builtin_len` via `_dict_subclass_of`) and in `_safe_coerce_emit`; and the same class in a
comprehension loop's `_declare_var`/coercion. `containers/06_nested_lists` broke within minutes;
each fix exposed the next of the same class, and the others were not reached only because the first
program already failed.

**Corrected plan: the migration needs TWO accessors, not one flip.**
`_elem_type(gen, name) -> Type` answers the predicate / `list_suffix` / kind-map consumers (they
already accept either form through `_as_type`), while `_elem_of` keeps answering the SPELLING for
the C-type flow. L3 then becomes a per-class conversion:
1. add `_elem_type` (the `Type` answer; `_elem_of` is a thin `.name` over it);
2. move the `TypeLattice` predicate call sites over `_elem_of` (the `is_cstr`/`is_double`/
   `is_word_or_none`/`is_list` sites) to it — predicates answer the same, so byte-identical;
3. move `list_suffix`/`slot_kind_byte`/kind-map consumers (L2 already made them `Type`-safe);
4. only when no consumer needs a spelling, flip the table's values to `Type` and delete
   `_elem_of`'s string form and the two annotations.
Each class is byte-identical by construction and verifiable with `c_oracle check --base master`.

Landed from this attempt: `_elem_name` (the Type-or-string spelling helper every future text edge
will use) and `_elem_of`'s acceptance of a `Type` value (answered by `.name`), so a later table flip
does not have to touch it again. `_elem_of`'s return stays a spelling; the two annotations stay.

### 2026-11-28: L3 steps 1-2 landed (the parallel `_elem_type_of` accessor)

`emit_infra._elem_type_of(gen, name)` answers the element type as a `Type`
(`type_named(_elem_of(...))`, with absence, `''` and `'unknown'` answering `int64_t` — the
arithmetic default). It is named `_elem_type_of`, not the guide's `_elem_type`:
`mojo.middle.types` already defines `_elem_type(ptr_type)`, and two sibling modules defining one
bare free-function name makes the whole-closure compile's module-member call ambiguous ("error:
import of '_elem_type' is ambiguous") — measured on the first dump after the patch, which rolled the
`emit_methods` module compile back. The rename fixed it with no other change.

The six `TypeLattice` predicate sites that read an element type through `_elem_of` now take the
`Type`: `emit_calls` (`is_cstr` in `sorted`, `is_double` in the len/float path), `emit_loops`
(`is_cstr`), `emit_stmts` (`is_word_or_none`), `emit_methods` (`is_word_or_none`, `is_cstr`). The
predicates accept either form through `_as_type`, so no answer can move; the point is that those
consumers no longer depend on the spelling, which is what lets the table flip at step 4.

Verification (this tree):
- `python3 tools/c_oracle.py check --base master` (`5a195361f`): all 288 programs identical C, all
  35 coroutine programs identical C++.
- six element-type-heavy corpus dumps byte-identical to the L1 baselines.
- whole closure: 0 module-compile errors, 0 stubs, `gcc -x c -fgimple` **0 errors**, peak 8.5 GB.
- `test_type_lattice_predicates.py`, `test_type_string_ratchet.py` pass; corpus 288 OK 186 /
  WRONG 85 / CRASH 13 / ERROR 2 / GCC 2; compile_stdlib 610/0; runner 688/0.

Next: step 3 — move the `list_suffix` / `slot_kind_byte` / kind-map consumers over `_elem_of` to
`_elem_type_of` (the helpers are already `Type`-safe from L2); then step 4 — the table flip, with
`_elem_of` becoming `.name` over `_elem_type_of` and the two annotations changing.

### 2026-11-28: L3 step 3 landed (`list_suffix`/`slot_kind_byte` consumers take the `Type`)

`_elem_type_of` moved from `emit_infra` to `mojo/middle/types.py` (so the middle tier can reach it),
together with `_elem_stored` — the one reader that knows the table's three shapes (a `Type` passes
through, `None`/the self-hosted erased-slot sentinel mean "nothing recorded", a spelling is returned
as `_as_str` so `''`/`'unknown'` survive). `emit_infra._elem_of` is now a thin SPELLING view over it
(`Type -> .name`, absence -> `int64_t`, sentinels passed through), so the two accessors cannot drift.

Fourteen `list_suffix`/`slot_kind_byte` arguments that read an `_elem_of` result now pass
`_elem_type_of(gen, <source>)`: `loops_shared` (`_tuple_elem_value` and its list arm),
`stmts_shared` (list-pattern unpack), `emit_calls` (`min`/`max` cursor, `set` elements,
`slot_kind_byte` in the cursor kinds, `_ls_list`), `emit_infra` (comprehension loop), `emit_stmts`
(starred multi-assign), `emit_methods` (`set.update`, `insert`, `pop`) and `emit_loops`
(`_gen_for_enumerate`, `_gen_for_list`).

Left as spellings, each for a measured reason: `itcursor`'s cursor record (`rec['elem']` is also
concatenated into `'<elem> *'` in the struct-pointer arm — converting the record is a data-model
change, not this step); `emit_exprs`' list/tuple literal sites (their `elem` comes from
`_infer_list_elem_type`, not this table); `emit_loops`' `_zip_longest` `seqs` tuples, the
starred-slot `_se` and the `_gen_for_list` parameter path (the local is used as a C type at the same
site, not only as a suffix selector).

Verification (this tree): `c_oracle check --base master` (`5e6c20466`) — all 288 programs identical C,
all 35 coroutine programs identical C++; six element-heavy dumps identical; whole closure 0 module
errors / 0 stubs / gcc 0 errors (peak 8.5 GB); `test_type_lattice_predicates` and
`test_type_string_ratchet` pass; corpus 186/85; compile_stdlib 610/0; runner 688/0.

Next: step 4 — flip the table to `Type` and make `_elem_of` return `.name` over `_elem_type_of`;
the audit list is every remaining string consumer (`_declare_var`, `_cast`, `_actual_types`,
`var_types`, `_struct_name_of`, `_dict_subclass_of`, `_safe_coerce_emit`, subscript results).

### 2026-11-28: L3 step 4 landed — `_elem_types` stores `Type` values (stage-4 step 2 complete)

`_elem_put` stores the interned `Type` (the `''`/`'unknown'` sentinels remain strings; `None`
pops); `_elem_of` is unchanged as the ONE spelling view (`Type -> .name`, absence -> `int64_t`),
and the field annotation is `dict[str, gir_types.Type]`.

The flip exposed three read classes, each found by measurement (corpus oracle, whole closure,
stdlib sweep) and converted:

1. **String/KIND reads of the raw value.** `_as_str` is IDENTITY for a `Type`, so
   `_as_str(gen._elem_types.get(...))` produced a Type at the
   `mojo_list_set_kinds_uniform` kind maps (`emit_infra`, `emit_stmts`, `emit_exprs`), the
   `_TYPE_FLOAT` lookup in `emit_exprs` and `_static_type_name`'s quick-type read. Those use
   `_elem_name` (`.name` for a Type, identity for a spelling).
2. **C-TYPE sinks** normalize at the chokepoint: `_new_temp`, `_cast`, `_cast_into`,
   `_safe_coerce_emit`, `_coerce_to_type` and `_declare_var`. A `Type` on a declaration/cast edge
   is its spelling, never its address.
3. **Type-inspecting helpers** normalize at entry: `_struct_name_of`, `dict_value_kind`,
   `struct_elem_repr_shim`, `_static_type_name`, `_quick_type` (WRAPPED: its `join` branches can
   return a `Type`, so the public estimator is now `_elem_name(_quick_type_raw(...))`), the spread
   read in `_infer_list_elem_type`, `_ref_scalar_lvalue_pair`, and `_ls_pointer_arith`'s raw
   `tracked` read.

What the measurements caught, in order: the un-converted flip broke 12 corpus programs (3 with
`'Type' object is not subscriptable`/`startswith` at `_struct_name_of`, `dict_value_kind`,
`struct_elem_repr_shim`); the closure then failed 26 module compiles on
`'Type' object is not subscriptable` (coro/cpp_core); the stdlib sweep failed 6 Span/vectorize
modules with `unsupported operand type(s) for +: 'Type' and 'str'` (the `tracked` read); and the
runner's `gimple_and_chain_bool_call_empty_list_caller` failed at `_quick_type`'s `join`.

Verification on the final tree:
- `c_oracle check --base master` (`739375523`): all 288 programs identical C, all 35 coroutine
  programs identical C++.
- whole closure: 0 module-compile errors, 0 stub definitions, `gcc -x c -fgimple` **0 errors**
  (peak 8.6 GB); six element-heavy dumps byte-identical.
- `test_type_lattice_predicates.py`, `test_type_string_ratchet.py` pass.
- `compile_stdlib.py`: **610 passed / 0 failed**; corpus 288: OK 186 / WRONG 85 / CRASH 13 /
  ERROR 2 / GCC 2; `test_gimple_runner.py`: **688 passed / 0 failed**.

**Stage 4 step 2 (moving `_elem_types` to `Type`) is complete.** The remaining stage-4 work is
step 3 (`var_types`), whose prerequisite is L4's predicate tail: 23 `TypeLattice` predicates still
answer False for a `Type` where the spelling says True.

### 2026-11-28: L4 landed (the predicate tail takes a `Type`)

The 21 `TypeLattice` predicates whose body was one exact-spelling equality now read
`_elem_name(t) == '<spelling>'` — `.name` for a `Type`, identity for a string — so a migrated table's
`Type` gets the same answer its spelling does. The two sentinels (`is_unsolved`, `is_no_type`) needed
no change: a `Type` is never `''`/`'unknown'`.

`test_type_lattice_predicates.py::check_type_inputs` now also iterates those 21 predicates over
`WIDE_PROBES`, comparing `fn(Type(s))` with `fn(Type(s).name)` — the canonical spelling. Comparing
against the RAW probe would confuse `type_named`'s canonicalisation (`'char*'` -> `'char *'`) with a
predicate disagreement.

Verification (this tree): `test_type_lattice_predicates.py` and `test_type_string_ratchet.py` pass;
`c_oracle check --base master` (`a933bb96`) — all 288 programs identical C and all 35 coroutine
programs identical C++; whole closure 0 module errors / 0 stubs / `gcc -fgimple` 0 errors (peak
8.2 GB); `compile_stdlib.py` 610/0; runner 688/0.

This is the prerequisite for stage-4 step 3 (`var_types` -> `Type`): its table is read by several of
these predicates, and they now answer identically for both forms.

### 2026-11-28: step 3 (`var_types`) L0 measured — the census and the landing plan

Census (AST over `mojo/**/*.py` + `gimple_codegen.py`, subscript writers only): **93**
`X.var_types[k] = v` sites — `gen` 56, `self` 25, `ctx` 12 — plus the root
`var_types.update(...)`/`clear`/`pop` sites. RHS shapes: 22 string LITERALS in four spellings
(`MojoList *` 9, `char *` 5, `int64_t` 4, `MojoDict *` 4), every one round-tripping through
`type_named(...).name` (measured: 0 failures); 71 DERIVED values — `Name` 36, `Call` 15,
`Subscript` 9, `JoinedStr` 7, `BoolOp` 2, `BinOp` 1, `IfExp` 1. The `JoinedStr` class is the one
that needs an explicit `.name` if it interpolates a stored element/var type.

Landing order, the same one that worked for `_elem_types`:
1. **W0** — `_var_put(gen, name, value)` in `mojo/middle/types.py` (`str` -> canonical `.name`,
   `Type` -> `.name`, `None` -> pop), all 93 writers routed through it. Byte-identical by the
   literal round-trip measurement above; verify with the oracle.
2. **W1** — `_var_of(gen, name) -> Type` for the predicate consumers (L4 made the predicates answer
   for both forms); the C-type sinks (`_new_temp`, `_cast`, `_declare_var`, `_coerce_to_type`,
   `_safe_coerce_emit`, `_new_val`) already normalize through `_elem_name`, so a `Type` reaching them
   is safe. The remaining string consumers are the `+ ' *'`/`[:-2]`/`.startswith(...)`/dict-key
   edges — the same classes catalogued for `_elem_types` in L3.
3. **W2** — flip `_var_put` to store `Type`; run the oracle, the closure and the stdlib sweep. The
   closure is the only check that sees the self-hosted f-string/`_as_str` class.

No writer was touched in this round, so the table is unchanged; this is the measured start of
step 3, whose prerequisite L4 landed in the same commit.

### 2026-11-28: step 3 W0 landed — `_var_put` is the single writer of `var_types`

`_var_put(gen, name, value)` (beside `_elem_put`) now owns all **93** subscript writers — module_gen
23, emit_funcs 17, closures 12, emit_loops 10, emit_calls 6, emit_infra 6, infra_infer 4,
module_shared 4, resolve_shared 4, emit_stmts 3, emit_exprs 2, emit_resolve 2. It stores the value
UNCHANGED (a `Type` as its `.name`); `None` pops the key, because absence is how "not declared" is
said and every `name in gen.var_types` test means declared.

Canonicalising the spelling here (`type_named(v).name`) was measured NOT byte-identical and is
dropped until W2: the codegen's own pointer-to-pointer spelling `'char * *'` normalises to
`'char **'`, and the consumers that slice the spelling (`ot[:-2]`, `rstrip(' *')`,
`_struct_name_of`) then misparse it — `std/os/os.mojo`'s generic `List[String]` elaboration emitted
`char*_unsafe_origin_cast` stubs and gcc refused it (5 stdlib files). The exact spelling stops
mattering at W2, when the readers move to the `Type`.

Verification (this tree): `c_oracle check --base master` (`e0552f53`) — all 288 programs identical C
and all 35 coroutine programs identical C++; six element-heavy dumps identical; whole closure 0
module errors / 0 stubs / `gcc -fgimple` 0 errors (peak 9.0 GB); compile_stdlib 610/0; runner 688/0;
the two type tests pass.

Next: W1 (`_var_of(gen, name) -> Type` for the predicate consumers) then W2 (the flip), with the
same verification.

### 2026-11-28: step 3 W1 landed — `_var_of` bridges `var_types` for the predicates

`_var_of(gen, name, default=None)` answers the recorded type as a `Type`, whether the table holds a
spelling (W0/W1) or the object (W2); a missing name answers `default` — itself converted when it is a
spelling — so the `is_word_or_none`-style absence semantics are unchanged. **55 predicate reads** of
`var_types` now go through it (emit_loops 28, emit_stmts 8, emit_funcs 5, emit_exprs 3, stmts_shared
3, emit_infra 1, emit_resolve 1, resolve_shared 1; the counts include the `_as_str(...)`-nested
argument forms the flat scan could not rewrite).

The remaining direct reads are: membership tests (`name in var_types`, unaffected by the flip), the
two `_as_str(gen.var_types.get(...))` TEXT edges (`infra_infer` and `emit_infra` — W2 converts them
to `_elem_name`), and `_global_var_types`, a separate side table out of this step's scope.

Verification (this tree): `c_oracle check --base master` (`4fbfa055`) — all 288 programs identical C
and all 35 coroutine programs identical C++; six element-heavy dumps identical; whole closure 0
module errors / 0 stubs / `gcc -fgimple` 0 errors (peak 8.9 GB); compile_stdlib 610/0; runner 688/0;
the two type tests pass.

Next: **W2** — flip `_var_put` to store `Type`, convert the two `_as_str` text edges, then let the
oracle/closure/stdlib find the remaining spelling consumers (the C-type sinks already normalize
through `_elem_name`).

### 2026-11-28: step 3 W2 landed — `var_types` holds the `Type` (step 3 complete)

`_var_put` now stores `gir_types.type_named(value)` for a spelling and the object itself for a
`Type`; `_var_of` answers the `Type` and `_elem_name` the spelling, so a reader says which it wants.
The dict-merge writers that had bypassed the chokepoint now go through it too — `_var_update` for
`ctx.var_types.update(outer_scope)` (3 sites in `closures.py`, the scratch-table restore in
`module_gen`) and `_var_setdefault` for the six `setdefault` seeds (`module_gen` 2, `emit_funcs`,
`resolve_shared` 2, plus `module_gen`'s rollback). Every entry is therefore the normalised `Type`
whatever the writer held; `.clear()`/`.pop()`/`del` stay raw removal.

Reader audit: **108** direct `var_types[...]`/`.get(...)` READ expressions across 15 files are
wrapped in `_elem_name` (writes, membership tests and deletions untouched), and the two
`_as_str(...)` TEXT edges (`infra_infer._type_of`, `emit_infra`'s `_ldm_get` guard) use it. Absence
semantics are unchanged: `_elem_name(None)` is `None`, and `''`/`'unknown'` round-trip through
`type_named` unchanged.

The flip exposed ONE class of spelling bug, the same one W0's text canonicalisation measured: the
canonical `Type.name` of a pointer-to-pointer is `char **`, where the codegen's older spelling was
`char * *`, and every `x[:-2]` that meant "drop the one `' *'`" silently produced `char ` or
`char*` instead. `std/os/os.mojo`'s `List[String]` elaboration then emitted
`char*_unsafe_origin_cast` stubs and gcc refused it (5 stdlib files). Fixed at the root with one
helper and one shared definition:

- `_base_ctype(t)` — the type with EVERY trailing star removed — replaces the `[:-2].strip()`
  struct-name idiom in `exprtypes` (5 sites), `calls_shared` (2), `resolve_shared`, `infra_infer`,
  `module_shared`, `emit_exprs` (2). `_elem_type` keeps its one-level meaning and now drops the star
  with `rstrip`, not a fixed `[:-2]`.
- `_struct_name_of` strips every trailing star instead of one `' *'`, so a `char **` receiver no
  longer becomes the struct name `char*`.
- `TypeLattice.ends_in_star` and `Type.ends_in_star` share ONE rule,
  `mojo/ir/types.ends_in_star_spelling`: a trailing `*` over a non-empty base is a pointer however
  it is spaced, a bare `*` is not a type. Before this the `Type` form said False for the canonical
  `char **` while the spelling form said True, which is the drift L4 exists to prevent.
  `test_type_lattice_predicates.py`'s `ends_in_star` literal is widened with the same rule.

Residual, measured and recorded rather than churned: about 90 `[:-2]` sites in the backend still
assume the one-level `'X *'` spelling. For an `'X **'` input they compute `'X '` and then answer
"not a struct named X", which is the same answer such a site gave before W2 for the double-pointer
case it was never written for. None is exercised by a double pointer in the 288+35 oracle corpus,
the 610-file stdlib sweep or the whole closure; converting them per site to `_base_ctype` /
`_elem_type` is a hardening pass, not a W2 requirement.

Verification (this tree): `c_oracle check --base master` (`8815f375`) — all 288 programs identical C
and all 35 coroutine programs identical C++ to the base; six element-heavy dumps identical; whole
closure rc=0, 154,199,643-byte artifact, **0** module-compile errors, **0** "unavailable in compiled
mode" stubs, `gcc -x c -fgimple -fsyntax-only` **0** errors, peak 8.2 GB; `compile_stdlib.py` **610/0**;
runner **688/0**; `test_type_lattice_predicates.py` and `test_type_string_ratchet.py` pass.

**Stage-4 step 3 is complete.** Next open stage: 5c (`None` representation — landed
2026-12-02, its doc deleted with the fix; the rules live on in test_gimple_runner's
stage5c cases), then stage 7 T8 (retire the plan document), with
`make bootstrap` as the owner's acceptance.
