# CODEGEN: a module-global dict read is never recorded in `_dict_read_src`, so `==`/truthiness on it answers with word semantics

Status: open, measured 2026-12-05, found while verifying the BUG-2026-032
fix (word-key dict slot reads re-emit through the `_kw` twins; codegen half
in 421d63c80, runtime half in 61f0cac3f). This is a SEPARATE defect: the
global-read record is missing entirely, not mis-spelled, and it is not
word-key specific — str keys lose the kind the same way.

## Measured shapes (interpreter vs compiled, both engines agree on nothing here)

`var g_d = {}` at module scope (the object loads as a word, so the subscript
takes `_ls_scalar_word`'s actual-type-dict branch), word keys:

    g_d[key] = 1.5
    if g_d[key] == 1.5:   # interp dbl-ok   compiled dbl-BAD
    g_d[key] = True
    if g_d[key] == True:  # interp bool-ok  compiled bool-BAD
    g_d[key] = ""
    if g_d[key]:          # interp falsy    compiled truthy   (empty-truthy-BAD)

Str keys, same dict shape (`g_s["k"] = 1.5; if g_s["k"] == 1.5:`):
interp dbl-ok, compiled dbl-BAD — the gap is key-shape independent.

What still answers right, and why it matters for the fix's shape: `is None`
on a global read is CORRECT (`_mark_unknown_dict_value`'s
`_word_mark_maybe_none` mark arms the box-kind None test), and truthiness of
a `0` / a `1.5` / a `True` is correct (the word/box answers those right by
accident); the measured wrongs are `==` against a double or bool literal and
truthiness of an empty string.

## Mechanism

Two subscript paths record differently. The MAIN path (`_ls_dict`, a
statically-`MojoDict *` receiver — locals) records the read in BOTH
`_dict_slot_reads` (skip for word keys, since BUG-2026-032) and
`_dict_read_src` (word keys record the word with an 'int64_t' key type since
BUG-2026-032; str keys the char*). The ACTUAL-TYPE path (`_ls_scalar_word`,
the branch a module-global read takes — the object is an int64_t word whose
`_get_actual_type` says dict) records `_dict_slot_reads` only and never calls
`_record_dict_read_src`.

Every kind-aware consumer reads `_dict_read_src`: the None-identity re-read
and the two `== <double>` arms (`emit_exprs._lbt_boxed_none_compare` /
`_lower_binary_tail`, both now through `ggc._tagged_dict_reread`) and the
truthiness arm (`emit_stmts._ensure_bool_cond`'s dict arm). With the record
missing they fall through to word compares, which cannot see a double box's
value, a bool box's payload, or an empty string's NUL — the measured wrongs.
`_dsr` (the slot-reads record) does not help these consumers: it feeds the
escape re-emission, str and repr, all of which a global read DOES get (that
is BUG-2026-032's surface, fixed).

## Next step

Call `_record_dict_read_src` in `_ls_scalar_word`'s actual-type-dict branch
(the branch that emits `mojo_dict_subscript_boxed` + `_mark_unknown_dict_value`),
word-aware exactly like `_ls_dict` does since BUG-2026-032: capture the word
from `gen._kw_key_src` BEFORE the `_call_expr` consumes the registration, and
record `(dp, word, 'int64_t')` for a word key, `(dp, idx_for_dict,
idx_type_for_dict)` otherwise. `_tagged_dict_reread` then dispatches both key
shapes to the right twin (`mojo_dict_subscript_tagged` / `_kw`) with no
further change. The safety argument is the main path's own: the re-read is
emitted only for the None-literal / double / truthiness consumers, the
subscript that produced the record already raised on a missing key, and the
dict is unchanged between the read and the test.

Verification: the three measured shapes above (each engine-paired), plus the
existing str-key global comparisons, plus the full check bucket — the change
moves EVERY global dict comparison onto the tagged re-read, so it is a
behavior change at breadth (stdlib compile with the two verdicts, then
gimple/gimplerunner/linkmode/runtimediff).

## Notes

- The typed-value arms of the same branch (`Dict[Int64, float]` reads via
  `mojo_dict_subscript_double`) return a typed `double` and need no record —
  the gap is the unknown-kind boxed read only.
- A local dict (`d = {}` + `d[k]` in-function) takes the main path and is
  recorded, so `d[k] == 1.5` is correct there — which is why this reads as a
  globals-only wrong answer rather than a general one.