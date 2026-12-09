# CODEGEN: `in` over a list with a promoted `double` element type bit-casts the int needle and misses its int slots

Status: open, measured 2026-12-09 on `f8d2b5933` while landing the
extend-gained-row subscript fix (whose doc is deleted with its fix; the
fold-mark propagation it landed is `ginf.fold_kinds_may_mix` in
`mojo/backend_gimple/emit_infra.py`). Filed per the worker rule "file bugs
you hit but do not fix": the probe that found it
(`1 in xs` after `xs.extend([3.5])`) was run against the fixed tree, but
the SAME wrong answer reproduces on a plain heterogeneous literal with
none of the fold paths involved — this is a master-era membership defect,
not a regression of that fix, and it is a different consumer (the `in`
lowering, not `_ls_list`).

## Repro (compiled path: `compile_to_gimple` + `gcc -fgimple` against
## `runtime/fire_runtime.c`; CPython is the oracle)

    xs = [1, 2.5]        # heterogeneous literal: promoted 'double' elem,
    print(1 in xs)       #   per-slot row "id", read-side mark. NO extend.
    # CPython True;  compiled False
    print(2.5 in xs)     # CPython True;  compiled True   (double needle arm)

    xs = [1, 2]
    xs.extend([3.5])     # the fold fix marks xs now, but membership never
    print(1 in xs)       #   consults the mark
    # CPython True;  compiled False

Controls that PASS on the same build: `xs = [1, 2]; print(1 in xs)`
(uniform int list, row-less, `int64_t` elem), and
`xs = [1]; xs.append(2.5); print(1 in xs); print(2.5 in xs)` — the
append arm does NOT widen the element type, so the int needle keeps the
int accessor and `mojo_list_contains_mixed_double` answers the float one.

## Mechanism (measured in the lowering and the runtime)

The list membership lowering (`_lower_binary_tail`'s `in` arm,
`emit_exprs.py` ~10797-10907) picks the runtime helper from the list's
RECORDED element type (`gen._elem_types[rv]`), never from the value's
kinds row or its `_word_has_slot_kinds` mark:

- A heterogeneous literal `[1, 2.5]` promotes its element type to
  `double` (`_infer_list_elem_type`'s join), and an all-int list that
  gained a float via `extend` is widened to the source's element type by
  the extend arm's pre-existing `_elem_put`. Either way `list_elem` is
  `double`.
- An INT needle then falls past every mixed arm (the `is_cstr(list_elem)`
  and `is_double(xt)` arms do not match) into the plain
  `mojo_list_contains_double` (`list_suffix('double')` -> `'double'`).
- `mojo_list_contains_double` (fire_runtime.c:5450) bit-casts the needle
  and delegates to `mojo_list_contains_int` — raw WORD equality. The int
  slot 1's word is `1`; the needle's bits are `0x3FF0000000000000`; they
  never match, so `1 in [1, 2.5]` is False where Python's `==` (int vs
  float, exact) says True. The double slot matches only because its word
  IS the needle's bits.

The runtime already has the correct, row-aware tool:
`_list_slot_equals_int` (fire_runtime.c:5559) compares each slot in ITS
OWN domain — 'i'/'b' by word, 'd' by exact integral equality
(`(int64_t)d == d && (int64_t)d == v`, the CPython `1 == 1.0` rule, with
the large-int rounding guard), everything else never — and
`mojo_list_contains_mixed_int` (5607) loops it. For a row-less list
`mojo_list_slot_kind` falls back to 'i', so `mojo_list_contains_mixed_int`
answers EXACTLY what `mojo_list_contains_int` answers there: routing the
int needle to it is safe for every list shape, marked or not.

## Next step

In the membership lowering's list arm (`emit_exprs.py` ~10892-10907),
route an int/bool needle to `mojo_list_contains_mixed_int` when the
list's recorded element type is `double` (the promoted-literal /
extend-widened shape) — or, more generally, whenever
`gen._word_has_slot_kinds(rv)` or the value carries a row, since the
helper is row-aware and identical to the plain one on a row-less list.
The `else` arm's `mojo_list_contains_double` stays for a genuinely
uniform double list ONLY if the row check says no row can hold int slots
— measured first: does a homogeneous `[1.5, 2.5]` list's row ('dd') make
`1 in ds` (False in CPython: `1 == 1.5` is False) come out right through
`_list_slot_equals_int`'s 'd' arm? It should — the 'd' arm compares the
slot's double value against the needle's integer exactly — so the
element-type test may not even be needed: one routing rule ("int needle
over a list -> contains_mixed_int") may cover every shape, with
`mojo_list_contains_int` kept only where a needle is provably a word the
runtime cannot classify... verify against CPython before choosing.

Pinning cases go in `test_container_membership.py` (the CASES harness
there is the same compiled-vs-CPython shape): `1 in [1, 2.5]`,
`2.5 in [1, 2.5]`, `1 in [1, 2]` (control), `1.5 in [1.5, 2.5]`
(control, False), the extend shape `xs = [1, 2]; xs.extend([3.5]);
1 in xs`, and `9 in [1, 2.5]` (False control). No change to
`runtime/fire_runtime.c` is needed — `_list_slot_equals_int` is the
correct comparison already; the defect is the accessor/route choice, the
same shape of defect as the subscript one this sibling was filed beside.