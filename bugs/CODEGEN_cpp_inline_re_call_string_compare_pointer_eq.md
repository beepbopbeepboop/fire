# CODEGEN: inline dynamic-`re` call result compared to a string literal compiles to POINTER equality in C++ generator bodies

**Symptom:** silent miscompile (wrong output, no refusal). A C++ generator
body that compares a run-time `re` call result INLINE against a string
literal — `if mo.group(0) == '22': break` — emits a raw C++ `==` between a
`char *` and a string literal, which is POINTER equality and is therefore
always false (always true for `!=`). The `break`/`continue`/branch never
fires and the program prints the wrong answer. The same shape with the
result bound to a local first (`kind = mo.group(0); if kind == '22'`) works:
the local is declared `char *`, so the content-equality arm fires.

Found 2026-12-12 while verifying the `gimple-cpp-core-arms` gate fix (the
arm extraction itself is NOT the cause: the generated C/C++ is byte-identical
before and after it — see the measurement below). Pre-existing on master at
the time of writing.

## What was run

The oracle harness of `test_gimple_generator_runner.py`
(`test_generator_matches_cpython`: compile via
`gimple_codegen.compile_to_gimple_with_cpp`, link, RUN, compare stdout with
CPython on the identical source), wrapped in memslot. Two programs, both
cpp-eligible (the `re` shape is; a plain int/str-yield loop lowers via the
A3 C path and never reaches `_cpp_stmt_dispatch`/`_cpx_binary_op`):

```python
# BREAK case — inline comparison
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        if mo.group(0) == '22':
            break
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
```

The CONTINUE case is the same with `if mo.group(0) == '1': continue`.

## What was seen

- BREAK case: CPython prints `'1'` then `''` (the break fires); the compiled
  program prints `'1'`, `'22'`, `''` — the break never fires.
- CONTINUE case: CPython prints `'22'` then `''`; the compiled program
  prints `'1'`, `'22'`, `''` — the continue never skips.
- The generated C++ for the condition (measured, `.tmp` capture):

      if ((((char *)([&]() -> char * { ... mojo_re_call(..., "group", ...) ... }())) == "22")) {
          break;
      }

  `char *` vs the literal `"22"`: pointer comparison, always false. The
  `break;`/`continue;` lines themselves are emitted correctly and in the
  right place — the extracted `_cps_break_continue_stmt` arm is fine; the
  CONDITION is what miscompiles.
- The local-binding control (same program with `kind = mo.group(0)` bound
  first, then `if kind == '22'`) generates `mojo_cstr_cmp((char *)(kind),
  (char *)("22")) == 0` and passes end-to-end — as does the existing
  `cpp_generator_re_gettext_tokenize_shape` oracle case (measured PASS on
  this tree), which uses exactly that local-binding idiom.

## What was expected

CPython-identical stdout for both cases (the break/continue fire on content
equality), i.e. what the local-binding shape already produces.

## Root cause (measured)

The chain, all in `mojo/backend_gimple/cpp_core.py` unless noted:

1. `_cpp_str_compare` (line 3812) lowers `==`/`!=`/ordering by CONTENT only
   when at least one side has a static ctype from `_cpp_expr_static_ctype`:
   both `char *` → `mojo_cstr_cmp(...) op 0`; one `char *` against an
   int-word/void* → `mojo_cstr_cmp_word(...)`. Otherwise it returns None.
2. `_cpp_expr_static_ctype` (line 2090) answers a dynamic-`re` member call
   with None: among CallExprs it only answers the container constructors
   (`set`/`list`/`dict`/...). `mo.group(0)` is a MemberExpr-callee call
   lowered by `_cpp_re_dynamic_call_ex` (line 1163) into a lambda Ex whose
   `.text` is `char *` for `group` — but the lambda Ex is not a node
   `_cpp_expr_static_ctype` looks at, so the call site sees no type.
3. `_cpx_binary_op`'s comparison arm (line 5178) then falls to the
   mixed-pointerness guard (line 5185): the StringLiteral side IS statically
   `char *` (line 2090's own answer for literals), the call side is not, so
   the guard casts the call side `(char *)` and emits the raw `==` — valid
   C++, pointer semantics, always false.

The typing that would fix it already exists one layer over: ed87ab9ba1
("CODEGEN stdlib closure: dynamic re in C++ generators, match attrs,
VERBOSE") added to `_infer_simple_expr_ctype` (`mojo/middle/exprtypes.py`,
the `e.func.member == 'group'` branch at line 1541) the answer
`m.group(...)` on a non-struct receiver types as `char *` — that is what
types the YIELD slot for `yield mo.group(0)`. The cpp emitter's own
`_cpp_expr_static_ctype` simply never consults it for this shape, even
though `_cpx_binary_op`'s `+` arm already calls
`gimple_exprtypes._infer_simple_expr_ctype` (the `_is_str_operand` helper,
around line 4950) — the plumbing is in the same function.

## Reachability

Made reachable by ed87ab9ba1: before it, `pat.finditer(s)` stubbed to the
zero-iteration path, so this shape could never compile to real code. It is a
latent gap in the landed `re` lowering, not a regression of it. Any stdlib
or user generator code that compares a match result inline (`if
m.group(0) == ...`, `if m.group(1) != prefix`) miscompiles silently inside a
C++ generator body. Ordering operators (`<` etc.) against an inline re call
result hit the same gap (`_cpp_str_compare` returns None for them even when
both sides are known, unless BOTH are statically `char *`).

## Exact next step

1. Type the dynamic-`re` member call for the comparison path. Preferred:
   teach `_cpp_expr_static_ctype` (or add the check inside
   `_cpp_str_compare`) to answer `char *` for a MemberExpr-callee call whose
   method is in `_CPP_RE_DYN_METHODS` (line 1084) and whose receiver passes
   `_cpp_re_dyn_receiver_ok` (line 1117) — mirroring the result-kind table
   `_cpp_re_dynamic_call_ex` already applies (`group` → `char *`; the rest
   are words/lists and must NOT answer `char *`). Keep it conservative: a
   wrong `char *` answer corrupts the `not`-truthiness and comparison
   lowerings this function documents. The alternative is to route the
   comparison arm's ctype lookup through `exprtypes._infer_simple_expr_ctype`
   with the gen's tables (it already answers `char *` for `m.group(...)`);
   whichever is chosen, the `lastgroup` member read (also typed `char *` by
   ed87ab9ba1, via `mojo_re_getattr`) should get the same answer if it is
   still a call-shaped node at that point — check first, it may already be
   a declared local in practice.
2. Regression test: add the INLINE shape above as a
   `test_generator_matches_cpython` case beside the eight `cpp_generator_re_*`
   cases in `test_gimple_generator_runner.py` (`run_mixed_yield_kind_tests`,
   around line 3151+), CPython-compared. The local-binding variant is
   already covered by `cpp_generator_re_gettext_tokenize_shape`; the inline
   variant is the gap.
3. Verify: the new case passes; `cpp_generator_re_gettext_tokenize_shape`
   and the other `cpp_generator_re_*` cases still pass; the generated C for
   the tokenize shape is unchanged (byte-identical, per the behavior-
   preserving standard in CLAUDE.md — the fix must not alter the local-
   binding path's output); stdlib compile per CLAUDE.md's verification
   policy (the umbrella `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md`
   is the project this lowering landed under; its own Status entry describes
   the landed `re` work this gap belongs to).

## Measurement notes (2026-12-12)

- The `gimple-cpp-core-arms` fix (extracting the `GlobalStmt` and
  `BreakStmt/ContinueStmt` arms of `_cpp_stmt_dispatch` into
  `_cps_global_stmt` / `_cps_break_continue_stmt`) leaves the generated C
  and C++ BYTE-IDENTICAL for three probe programs (lazy-global `re` pattern,
  break-in-loop, continue-in-loop) — `cmp` of the captures before vs after.
  The miscompile above is present identically on both sides of that
  extraction, so it is not caused by it.
- End-to-end oracle results on this tree: `cpp_generator_re_lazy_global_pattern`
  PASS; break/continue with the local-binding (working) comparison PASS;
  break/continue with the INLINE comparison FAIL exactly as described above.