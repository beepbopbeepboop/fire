# CODEGEN: storing a new kind into a gimple list slot keeps the old kind byte

**Job:** none (found while fixing the owned-kinds extend bug tracked by
`bugs/hard/GATE_red_recover-land_2026-11-02-part5-part2`; first filed on the
dead branch `work/bug-gate-red-recover-land-2026-11-02-par-3`, whose worktree
is gone, and re-verified here on master `5d7bf71c1`, 2026-12-08).
**Symptom:** a list slot that is assigned a value of a different kind renders
as an integer decimal (a pointer) or as the wrong number, exit 0.

Status: open, measured 2026-12-08 on master `5d7bf71c1`. The dead branch's
third case (mixed literal) NO LONGER reproduces — see below; the str- and
double-into-an-int-list cases do.

## Reproduce

Quick single-file harness (the same `compile_to_gimple` + `fire_runtime.c`
link the bootstrap `stage2-cc` step uses):

```
python3 - <<'PY'
from gimple_codegen import compile_to_gimple
print(compile_to_gimple('''def main():
    a = [1, 2, 3]
    a[0] = "y"
    print(a)
main()
'''))
PY
```

The store is emitted as

```
mojo_list_set_int (a, _t8, _t9);
```

so the string's bits land in the slot as a raw word with the int kind, and
`print` shows the address as a decimal. Measured on master `5d7bf71c1`
(2026-12-08, compiled vs CPython on the same text, both exit 0):

| program | CPython | compiled |
|---|---|---|
| `a = [1, 2, 3]; a[0] = "y"; print(a)` | `['y', 2, 3]` | `[4374263776, 2, 3]` |
| `a = [1, 2, 3]; a[0] = 2.5; print(a)` | `[2.5, 2, 3]` | `[2, 2, 3]` |

The double case is the double's bit pattern read as an int, because the store
again goes through `mojo_list_set_int`.

A mixed literal is NO LONGER affected on master:
`a = [1, "x"]; a[0] = "y"; a.append(2); print(a)` prints `['y', 'x', 2]`,
matching CPython — the heterogeneous literal promotes the list's element type
to `char *`, so the store takes `mojo_list_set_str` and the kinds stay right.
(The dead branch measured `[4330274696, 'x', 2]` for this case on 2026-11-17;
that half of the finding is stale.)

## Where it is

`mojo/backend_gimple/emit_stmts.py` `_gen_stmt_AssignStmt`'s
`MojoList *` subscript arm (the `is_list(ot)` branch, ~line 3133) chooses the
setter from the LIST's static element type:

```
elem = gen._elem_of(obj_v)
suf  = _list_store_suffix(gen, vtype, elem, v)
...
gen._rt_void(f"mojo_list_set_{suf}", ...)
```

`_list_store_suffix` (same file, ~line 95) special-cases CONTAINER values
(a list/dict/set/bytes value is a word, suffix `'int'`), but for a scalar
value of a different kind than the list's element type it still falls through
to `gimple_ctypes.TypeLattice.list_suffix(elem)` — the list's type, not the
value's.

The runtime's per-slot kind is stamped by the setter that RUNS:
`mojo_list_set_int` / `_double` / `_str` each call `_kinds_set_byte` with
their OWN kind (`runtime/fire_runtime.c` ~lines 5642-5665). When the list's
element type is `int64_t` (or unknown, which is the same suffix `'int'`), a
str/double store takes `mojo_list_set_int`, which stores the raw word and
stamps `'i'` — so the slot's kind never matches its value. (An all-int list
has no `_KindRow` at all — `be2d55e0e` — so there is no byte to fix either;
the repr prints the raw word as a decimal.) The CPP backend
(`mojo/backend_gimple/cpp_core.py` `_cpp_expr`, BinaryOp `':='` subscript arm,
~line 7737) infers from the RIGHT-hand expression
(`gimple_exprtypes._infer_simple_expr_ctype(e.right, ...)`), which is why the
2026-10-21 `ll[1] = "nomnomnom"` report was fixed there and why a statically
`str` typed list still stores correctly (`def f(a): a[0] = "y"` on
`["x","z"]` prints `['y','z']`).

## Next step

Give the gimple path one store entry point that decides the kind from the
stored VALUE at run time, instead of choosing a setter from the list's static
element type. The runtime already has the value-kind decision
(`_list_word_push`, `runtime/fire_runtime.c` ~line 2820, reached from
`mojo_list_append_word`), so the smallest correct shape is a
`mojo_list_set_word(MojoList *, int64_t idx, int64_t word)` that sets
`l->data[idx]` and then takes the same kind byte `_list_word_push` would
append for that word, with `_kinds_set_byte` doing the copy-on-write. Emit it
when `_elem_of` is unknown or the RHS static kind differs from it (extend
`_list_store_suffix`'s decision, or bypass it at the call site), and keep the
typed setters for the provably-typed cases so the `int64_t`/`double` fast
paths do not regress.

Regression test: the two failing programs above under the existing
`test_regress_list_extend_owned_kinds.py` harness pattern (compile via
`compile_to_gimple`, link against `runtime/fire_runtime.c`, compare CPython's
stdout and exit status); they currently fail with the outputs quoted above.

## Related

The list-kinds row desync on the plain-append path (fixed by 67466c398) is the sibling
kinds-table bug on the APPEND path (a plain appender does not extend an
existing row). Distinct root cause and fix site; both break the one invariant
the kinds row must keep — one byte per slot, matching the slot's value.