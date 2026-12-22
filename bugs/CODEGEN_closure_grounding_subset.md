# CODEGEN: the closure call-site grounding believes a SUBSET of the calls — one str literal grounds `char *` past an int/bool caller

Found 2026-12-22 while landing the tagged half of `CODEGEN_closure_float_param_evidence`
(fixed; that doc is deleted). `module_gen._gmi_closure_call_site_param_evidence` (the float
pass) records, per unannotated nested-def parameter, the ctypes of the calls that pass an
unambiguous literal — and a call that passes an int, a bool, None or an identifier contributes
NOTHING, including as evidence AGAINST the grounded type. `discover_closures` then applies the
"unanimous" answer to the declaration (`ClosureInfo.call_site_param_types` -> the lifted
signature), so one str-literal call grounds `char *` while an int/bool call still passes raw
words into that pointer slot.

## Measured (reference GIMPLE backend, run vs CPython; all three nested, all DIFF)

```python
def main():
    def g(a):
        print(a)
    g("s")
    g(True)
main()
```
- CPython `s\nTrue`; compiled `s\n1`. Grounded `char *` from `"s"` alone; the `True` call
  passes the raw word 1 into the pointer slot (`mojo_cstr_or_int_str` renders it `1`).

```python
def main():
    def g(a):
        print(a)
    g(1.5)
    g(2)
main()
```
- CPython `1.5\n2`; compiled `1.5\n2.0`. Grounded `double` from `1.5` alone; the int call is
  printed as a float. (CPython's own answer needs a TAGGED slot here: neither `double`
  (`2.0`) nor `int64_t` (`1`) prints both.)

```python
def main():
    def g(a):
        if isinstance(a, int):
            print("int")
        else:
            print("other")
    g(5)
    g("s")
main()
```
- CPython `int\nother`; compiled `int\nint`. Grounded `char *` from `"s"` alone; `isinstance`
  on the char* slot answers "int" for every word (the body-side half of this doc's question 3
  below — even a correctly-raw `"s"` answers "int" through that slot).

Top-level counterparts, measured the same day: the str+int print shape and the isinstance shape
both MATCH at module level (the free-function pass `_gmi_apply_call_site_param_evidence`
grounds narrower: only when the body gives the parameter NO type (`cur is None`), only
bytes/`char *`/`double`, and scoped to the str-vs-container settle), while the float+bool shape
is a SEPARATE top-level gap (`g(1.5)` prints `1` — `_gmi_literal_ctype` never answers for
floats, so the top-level slot stays `int64_t` and truncates; the closure pass answers `double`
for floats, which is why the float half of the deleted doc was needed).

## Why the tagged landing did not absorb these

The tagged-evidence pass added with the fix (`_gmi_closure_callsite_tagged_params`) deliberately
SKIPS a parameter the grounding pass grounded (`gen._closure_call_site_types`), mirroring the
free-function twin's `_plain_word_slot` refusal to box a pointer/double slot. So shape 1's `a`
(`char *`-grounded) gets no tagged word and the bool call stays raw. Fixing the grounding
subset would let shape 1's `a` fall through to the TAGGED mechanism instead (the `True` literal
is then its only evidence, `g("s")` boxes as a str box, the body dispatches by kind) — but
shape 2 needs the float machinery (below), not the tagged one.

## Next step

1. Decide what contradicts a grounding: measure which of the free-function pass's guards
   (`cur is None`, the bytes/`char *`/`double`-only arm, the str-vs-container scope) actually
   keep the top-level shapes correct, and port the equivalent to the closure pass — at minimum
   an INT-literal (or any scalar-kind) call must disqualify a `char *` grounding, and a
   non-float scalar call must disqualify a `double` one (CPython prints both kinds; the slot
   has to be the word/box, not the grounded scalar type).
2. For the float+int shape, once the grounding declines, the slot is the `int64_t` word and
   the float argument needs the free-function twin's per-callsite boxing:
   `emit_infra._box_float_call_args` (reads `gen._int64_may_hold_float[callee]`, boxes a
   `double` argument into the word slot). It is called by `_lower_named_call` and
   `_box_generator_start_args` but NOT by `_lower_closure_call`/`_lower_outer_closure_call`;
   wire it into `_box_lifted_closure_call_args` (or beside it) and register the lifted name's
   may-hold-float row where the conflicting float/int evidence is found.
3. The isinstance-on-a-grounded-slot symptom (shape 3's `int\nint`): with the grounding fixed
   the slot is the word and the arguments arrive boxed (shape 3's top-level twin works exactly
   this way — `mojo_box_int_value` / `mojo_box_from_str` + `mojo_isinstance_p` reading the
   kind), so step 1 likely absorbs it; verify rather than assume.
4. Regression: the three nested programs above, each failing before the fix; keep
   `nested_float_arg` / `nested_float_spread` in `test_gir_spread_static_literal_args.py`
   green — PURE-float calls must still ground `double` (the contradiction rule fires only
   when a non-float scalar call exists).

## Done when

All three measured nested programs match CPython, the two float programs stay green, and the
stdlib-syntax `U` count does not increase (the grounding feeds every module's signatures).