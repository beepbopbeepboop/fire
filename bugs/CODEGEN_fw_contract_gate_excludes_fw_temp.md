# CODEGEN: the `+ - *` contract gate excludes fw_temps — `512 + h*16` stays dynamic, which is what keeps the struct-fields probe loop's `blocks_base + base` on the helper

Status: open. Found 2026-12-08 while fixing the struct-field
fw-provenance bug (struct-field reads carried no fixed-width evidence;
fixed in the same landing, commit 9b1865da6). That bug's field-read evidence
is landed; this is the SEPARATE residual that keeps the doc's illustrative
probe shape from going fully native. Severity: minor (performance; part of
the BUG-2026-035 follow-up family alongside `CODEGEN_fw_provenance_call_returns`
and `CODEGEN_fw_provenance_module_globals`).

## Measured state

The struct-fields doc's probe shape, reduced to its `base` chain (no struct
field involved — this path is untouched by the field-read fix):

```mojo
def idx(chunk_key: Int64) -> Int64:
    var h = Int(Int64(chunk_key) & 8191)
    var base = 512 + h * 16
    return base
```

emits (dump, 2026-12-08, on the struct-fields-fix branch):

```c
_t7 = h * _t6;                    /* native — h is an fw param, 16 a constant */
_t9 = mojo_add_words (_t8, _t7);  /* <-- THE HELPER: 512 + <fw_temp> */
```

`h * 16` is native (the fw gate passes: `h` is an fw-annotated param, the
contract gate `_fw_fixed_width_evidence(h)` accepts it), so `_t7` is recorded
in `_fw_temps`. But `512 + _t7` pays the helper.

## Root cause

`_fw_evidenced_operand` accepts `_t7` (source 3, an fw temp), and `512` is
source 1 (a constant) — but the `+ - *` arm's CONTRACT gate
(`_fw_fixed_width_evidence`, emit_exprs.py) accepts only an `IdentExpr` that
is an fw local / fw-annotated param, or (since the struct-fields fix) a
`MemberExpr` field read. An fw_temp is a `BinaryOp` result, so the contract
gate answers False for it, the arm falls to `mojo_add_words`, and the helper
result is marked dyn/boxed — so `base` is a DYN word.

That dyn `base` is the second-order damage: in the struct-fields probe shape
`self.blocks_base + base`, the dyn `base` trips the may-hold/dyn intercept arm
(`_lower_binary_tail`, the `mojo_add_words`-for-unknown-kind arm) BEFORE the
fw gate is ever reached, so the field add stays on the helper regardless of
the field-read evidence. The contract gate is the single root: fix it and the
whole chain (base AND the field add) goes native.

## Expected behavior

The struct-fields doc's measured state (2026-12-06) recorded `_t9 = _t8 + _t7`
as NATIVE — so this chain was native when that doc was written and has since
regressed (the contract gate's "not just by being a constant or fw_temp"
exclusion). An fw temp is contract-backed BY CONSTRUCTION: `_fw_temps` is
recorded only by the native `+ - *` arm (which fires on proven operands), the
contract-side bitwise recorder, and the int-scalar cast — never by a constant
fold (the fold arm records nothing) and never by an unproven site. So an
fw_temp IS a fixed-width value, and `constant + fw_temp` / `fw_temp + fw_temp`
should pass the contract gate and go native (wrapping is the fw contract, the
same rule the `h * 16` mul already follows).

## Fix direction (NOT landed — needs the gate)

One line in `_fw_fixed_width_evidence` (emit_exprs.py), after the negative
evidence checks:

```python
if val in gen._fw_temps:
    return True
```

CONFIRMED by temporary edit + revert (2026-12-08): with that line, the `base`
chain above emits `_t9 = _t8 + _t7` (native), and the struct-fields probe
shape's `self.blocks_base + base` goes native end to end (base is no longer
dyn, so the intercept arm does not fire).

WHY IT IS NOT LANDED HERE: it is a semantic change to the shared contract
gate with a wide blast radius — every `+ - *` whose operand is an fw_temp now
goes native (wrapping) instead of the helper (bignum-on-overflow). That is
sound for contract values (an fw_temp is a plain int64 word), but it changes
the answer for any program that relied on the helper boxing such a site, and
only the gate battery (stdlib compile + pydiff + the test suites) can confirm
no regression. That is the integrator's run, not a light worker's. It is also
a DESIGN call the contract gate's own comment made deliberately ("not just by
being a constant or fw_temp") — whether an fw_temp produced by contract
arithmetic should count as contract-side evidence is exactly the question this
doc puts to the owner.

It does NOT affect the shift arm (which reads `_fw_evidenced_operand(...,
contract_side=True)`, not `_fw_fixed_width_evidence`), nor
`const_expr_init_not_fw` / the census-seeded-constant rules (a non-fw local
fails `_fw_evidenced_operand` before the contract gate is reached).

## Tests that prove the fix

- The `base` chain above: dump asserts native `_t8 + _t7` (no
  `mojo_add_words`) once the gate accepts fw_temps; value build+run.
- The struct-fields probe shape end to end (`self.blocks_base + base` with
  `base = 512 + h*16`): no `mojo_add_words` in the body.
- Soundness: a `constant + fw_temp` site whose fw_temp came from a contract
  chain still answers the fw contract (wrap); an UNPROVEN operand beside a
  constant keeps the helper (the `_fw_evidenced_operand` half is untouched).
- pydiff + stdlib compile (the gate battery) — the blast-radius check this
  fix direction needs before landing.
