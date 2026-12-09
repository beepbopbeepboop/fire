# `@dataclass` value equality and struct-element set membership: the compiled analyzer raises

`test_analyzer_build.py` (`reg-analyzer-build`) is red on master: the compiled
`Tools/cases_generator/analyzer.py` builds, then raises
`Escaping call ... in condition` from `check_escaping_calls` on
`Python/bytecodes.c`. CPython runs the same analyzer cleanly. The cause is in
how the analyzer's `Token` values are compared and hashed, not in the
analyzer's own logic.

## Status

### 2026-12-09: verdict and partial landing (interpreter side)

**Verdict on master (bc40b6350).** The bug's doc
(`bugs/LAND-compile-fail-tools-cases-generator-a.md`) was deleted by
`22adbe73a`, which names `test_casesgen_decorated_method_gate.py` as its
landed test. That test PASSES on master. But the branch's own end-to-end pin,
`test_analyzer_build.py`, FAILS on master:

```
python3 test_analyzer_build.py   # exit 1
FAIL  test_analyzer_build  compiled analyzer exit 1: Unhandled exception:
  mojo_raise <- check_escaping_calls_816ff1 <- find_escaping_api_calls_9f63a2
  <- compute_properties_9f63a2 <- make_uop_3bb9b5
```

So the analyzer work is not fully landed: a later master change or an
underlying gap leaves the compiled analyzer wrong. The other analyzer pins
pass on master (`test_casesgen_analyzer_p3p2_regressions_build.py`,
`test_casesgen_dataclass_ctor_literal_union_build.py`,
`test_casesgen_analyzer_p3p2_regressions.py`,
`test_casesgen_dataclass_ctor_literal_union.py`).

**The cause, reduced.** `check_escaping_calls` builds
`calls = {e.call for e in escapes.values()}` over frozen `Token` dataclasses
and then tests `tkn in calls`. Three separate gaps show up:

1. **Interpreter: a struct's own `__eq__`/`__hash__` were ignored.**
   `MojoInstance` had no `__eq__`/`__hash__`, so `==` and every set/dict
   lookup used Python identity. A Mojo `__eq__` written by the user was never
   consulted. Measured with `fire.py run` before the fix:
   `c in {a}` was False for a `c` equal to `a` (CPython: True).
2. **Interpreter: `@dataclass` synthesized no value equality.**
   `_DATACLASS_DECORATORS` is a no-op on `MojoClass` (myinterpreter.py,
   the comment above that set). `U(...) == U(...)` was False; CPython: True.
3. **Compiled: no synthesized `__eq__`/`__hash__` for a dataclass, and no
   struct-element set.** `mojo/backend_gimple/emit_exprs.py`'s
   `_user_eq_struct` only dispatches to a method the struct DEFINES, so
   `==` on a dataclass is identity. The compiled set runtime
   (`runtime/fire_runtime.h`: `mojo_set_contains_int/str/none/bytes/word`)
   has no struct-element form. Measured on `.tmp/repro/probe1.py` and
   `probe3.py` (a hand-written `__eq__`/`__hash__`, so the gap is in set
   membership, not the user code): `c in {a}` is False (CPython True), and
   `b in calls` inside a nested closure is True for an unequal `b`, which
   makes `check_escaping_calls` raise. Top-level `b in {a}` in the same
   program is correctly False, so the closure-captured set path is wrong as
   well.

**Landed this round (interpreter side, fixes gaps 1 and 2).**
- `myinterpreter.py`: `MojoInstance.__eq__`/`__ne__`/`__hash__` call the
  struct's own `__eq__`/`__ne__`/`__hash__` when it defines one. A
  `@dataclass` with eq=True gets field-wise `__eq__` and, with `frozen=True`,
  a field-tuple `__hash__`; a non-frozen one is unhashable, as in CPython.
  `eq=False` keeps identity. The records live in the module table
  `_DATACLASS_EQ_SPECS` (written by `_record_dataclass_eq` in
  `execute_StructDef`), not as new `MojoClass` attributes, because the
  self-hosted compiler hardcodes `MojoClass`'s field table.
- `test_interp_oracle.py`: corpus case `dataclass_eq_and_set_membership`
  (CPython and `fire.py run` agree on it, and it failed before the change).
  `test_interp_oracle.py` 29/29 pass.

**Not landed: the compiled side (gap 3). This is what `test_analyzer_build.py`
needs.** The next round should do this in order:

1. `ast_rewriter.py`: add a desugar pass (next to `desugar_enums`, which
   `gimple_codegen.py` calls at about line 7456) that, for each `@dataclass`
   StructDef with eq=True, appends a synthesized
   `def __eq__(self, other: <Name>) -> Bool` comparing each field in order,
   and for `frozen=True` a `__hash__(self) -> Int` over the fields. Use the
   same field-collection rule as `_record_dataclass_eq`: inherited dataclass
   fields first, then own annotated fields. Keep ONE implementation; the
   interpreter already has its own (the interpreter does not run
   `ast_rewriter`, so do not port it there).
2. Set membership with struct elements. Pick: (a) lower `x in s` for a struct
   element to a call that uses the struct's `__hash__` and `__eq__`
   (a new `mojo_set_contains_struct(MojoSet *, void *, hashfn, eqfn)`
   runtime helper), or (b) store struct elements as `MojoSet` words and call
   the struct's dunders from the runtime. Look at `emit_calls.py` near
   `_lc_hash` (the `__hash__` lookup) and `cpp_core.py` near 273 (the
   `mojo_set_contains_*` dispatch) before choosing. The closure-captured
   `b in calls` returning True is a SEPARATE symptom of the same missing
   path: the first step is to confirm the top-level and closure paths
   lower to the same helper.
3. Pin: a `test_*.py` that compiles `.tmp/repro/probe1.py`-style code
   (frozen dataclass in a set, `in` from a nested closure) through
   `fire.py build` and requires the CPython output. It must FAIL before
   step 1 and pass after. Then `test_analyzer_build.py` should pass.

**Repro (compiled, gap 3).** The scratch probes live under the
git-ignored `.tmp/`, so the minimal one is inlined here:

```python
from dataclasses import dataclass

@dataclass(slots=True, frozen=True)
class Token:
    kind: str
    text: str

def main() -> None:
    a = Token("I", "foo")
    c = Token("I", "foo")
    s: set[Token] = {a}
    print(c in s)        # CPython: True. Compiled: False.

main()
```

`fire.py build` then run: `c in s` prints False. Add a nested
`def visit(t): if t in s: ...` inside a function that takes `s` as a
parameter, and pass an unequal token: the compiled binary takes the branch
(CPython does not).

**Do not** special-case `Token` or `check_escaping_calls` in the analyzer
source. The analyzer is correct Python; the defect is the language runtime.
