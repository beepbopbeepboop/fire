# CODEGEN: a plain call that omits a required positional argument binds 0 instead of raising

Found 2026-12-11 while fixing the missing-required-argument-under-`**dict`
spread defect (`test_dict_spread_missing_required.py`); this is the same
silent answer for the plain-call shape, which that fix does not cover.

Repro:

    def f(a):
        return a
    try:
        print(f())
    except TypeError as e:
        print("TypeError:", e)

Measured:

| engine | output |
|---|---|
| CPython | `TypeError: f() missing 1 required positional argument: 'a'` |
| `fire.py run` (interpreter) | `TypeError: f() missing 1 required positional argument: 'a'` (correct) |
| `fire.py --jit` (compiled) | `0`, exit 0 — silently wrong |

## Why (read, not measured)

Two places deliberate it rather than miss it:

- `_lnc_pad_args` (`mojo/backend_gimple/emit_calls.py`) pads each missing slot
  with the declared default or a typed NULL/0 — the pad this repro takes.
- `_direct_call_binding_message` (same file) refuses a missing required
  keyword-only argument at compile-visible call sites but says of the
  positional case that it "is covered by the pad-with-0 convention (a call
  the compile cannot see the argument for), which is deliberately left
  alone".

The conservative line exists for calls whose arguments the compile genuinely
cannot see (a forwarded `*args`, say). A call to a function defined in the
same module with NO spread and too few positional arguments is a static
fact of exactly the kind the keyword-only check already decides
(`_lnc_keyword_only_check`, same file), so the pad is not forced there.

## Expected

Every engine raises `TypeError: f() missing 1 required positional argument:
'a'` for `f()` against `def f(a)`, with CPython's wording, catchable by the
enclosing `except TypeError`.

## Exact next step

1. In the direct-call binding check (`_direct_call_binding_message` /
   `_direct_call_binding_error`, `mojo/backend_gimple/emit_calls.py`), extend
   the existing required-keyword-only refusal to required POSITIONAL
   parameters — but only where the call's argument count is a compile-time
   fact: no `*`/`**` spread in `node.args` (the splat binders own those
   shapes and already raise), no `*args` pack on the callee, and the callee
   resolved to a definition this module declares (the `_analysis_funcs`
   line `_lnc_keyword_only_check` already draws). Parameters already filled
   positionally or by an explicit keyword, and parameters with a declared
   default, are not missing. Reuse `_emit_binding_type_error`; do not add a
   second wording.
2. Leave the pad-with-0 convention in `_lnc_pad_args` for every shape the
   compile cannot see whole — deleting it globally is what the existing
   comment warns against.
3. Add a regression test next to `test_dict_spread_missing_required.py`
   running `def f(a)` with `f()` through `python3`, `fire.py run` and
   `fire.py --jit`, requiring all three outputs to agree, plus the
   with-default and supplied-positionally controls.
