# CODEGEN: a dict read of a recorded scalar-DOUBLE value, bound to a module global, is misread by every consumer (prints `1`, compares `false`, where CPython says `1.5` / `true`)

## Symptom

A dict whose VALUE type the compiler recorded as a scalar `double` (the
single-double-value shape) returns its entry through the typed subscript
accessor `mojo_dict_subscript_double`, and that value does not survive being
bound to a module global:

```python
d = {}
d["x"] = 1.5
xA = d["x"]
print(xA)          # CPython: 1.5   compiled: 1
if xA == 1.5:      # CPython: true  compiled: false
    print("eq: true")
else:
    print("eq: false")
```

Measured 2026-12-14 (reference-compiled vs CPython, this worktree):

- `d = {}; d["x"] = 1.5; xA = d["x"]; print(xA)` -> compiled `1`, CPython `1.5`.
- `... ; if xA == 1.5:` -> compiled `false`, CPython `true`.
- The same global read INSIDE a function (`def f(): if xA == 1.5:`) -> compiled
  `false`, CPython `true`.

## What is NOT broken (the discriminator)

- A DIRECT double-literal global is fine: `xA = 1.5; print(xA)` -> `1.5`,
  `if xA == 1.5` -> `true` (both MATCH CPython). So double-valued module
  globals are supported in general; the break is specific to the dict-read
  path.
- A MIXED-domain dict is fine: `d = {}; d["f"] = False; d["x"] = 1.5; ...`
  takes the BOXED subscript path and `xbA = d["x"]; if xbA == 1.5:` answers
  `true` (this is the shape test 21 of
  `test_dict_read_source_propagation.py` pins, and it passes). The
  single-value double dict is the one that breaks.
- A function-LOCAL binding of the same read is fine:
  `def f(): y = d["x"]; if y == 1.5:` -> `true` (the local keeps the double
  type). The break needs the value to pass through the module-global field.

## Mechanism (hypothesis, the next step confirms it)

The subscript lowering (emit_calls.py, the dict arm around the
`mojo_dict_subscript_double` / `mojo_dict_subscript_str` early returns) picks
its accessor from the dict's recorded VALUE type. For a recorded `double`
value type it emits `mojo_dict_subscript_double`, which returns a
`double`-typed temp and RETURNS EARLY -- before the `_record_dict_read_src` /
`_mark_unknown_dict_value` calls that the `int64_t` boxed path
(`mojo_dict_subscript_boxed`) makes, and before any boxing of the result. So
the read's word is a raw double with no dict-read record and no box.

When that raw double is stored into a module global (whose C field is an
`int64_t` box-word slot), the double's BITS are kept as the integer word, and
every consumer reads the bits as an int: `print` spells the integer `1` (the
truncated/rounded double), and `== 1.5` compares the int word against the
double and answers false. The mixed-domain dict avoids this because its value
type is not a recorded scalar, so the read takes the boxed path (which boxes
and records), and the boxed word survives the field and is rendered by kind.

A related observation, same family (a double value failing to survive the
global field through a non-literal path), measured but NOT fully characterized
here: `xA = d["f"]` (a bool dict read) then `def w(): global xA; xA = 1.5`
then `print(xA)` prints `1` (CPython `1.5`), and a dict-valued global prints
its address. Those go through the function-store / print paths rather than the
typed-subscript read, so they may be a separate site; the dict-read-double
shape above is the one pinned here.

## Exact next step

Make the typed-subscript double (and str) arms carry their value the way the
boxed arm does, so it survives the module-global field:

1. Confirm the mechanism: dump the generated C for
   `d = {}; d["x"] = 1.5; xA = d["x"]; print(xA)` and check (a) the read uses
   `mojo_dict_subscript_double` returning a `double`, (b) the toplevel store
   `xA = <double>` writes the double's bits (or a truncating coercion) into
   the `int64_t` `_root_globals.xA` field, and (c) `print` / `==` read that
   field as an int. Compare against the mixed-domain dict's boxed path.
2. Decide the fix shape at that point -- the candidates, in the order the
   codebase prefers: (a) box the double result at the typed-subscript arm so
   the field holds a kind-carrying box like the boxed arm's (then the existing
   kind consumers -- `mojo_repr_boxed` / `mojo_box_eq` / `mojo_truthy_word` --
   render it), or (b) give the double-valued global a `double` C field instead
   of the `int64_t` box slot (check how `_global_var_types` / the field freeze
   type a global whose only bind is a typed-subscript double read), or (c)
   record the read (`_record_dict_read_src`) on the typed-subscript path too so
   the dict-read gate consumers fire -- though a gate alone cannot fix a field
   that holds raw bits, so this only helps if paired with (a) or (b).
3. Pin next to the dict-read propagation tests
   (`test_dict_read_source_propagation.py`): the single-double-value dict read
   bound to a global (print, `==`, a function read), the direct-double-literal
   global guard, and the mixed-domain boxed-path guard (already test 21).
   Expected answers are CPython's.
4. Byte-compare generated C outside the double-dict-read shape.

## Relation to the part7-part3 chain

Same dict-read family (the read-source record and its consumers), distinct
mechanism (the typed-subscript double path returns before the record/box the
chain's fixes rely on), and NOT part of part 7's closure. Found while
measuring the fifteenth round's clear-on-function-store decision (the
double-dict `==` shape was one of the discriminator probes, and it answered
the same wrong word before and after that round's fix -- pre-existing, not a
regression).
