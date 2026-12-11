# Formal backend prints unconditional DEBUG lines to stderr on every build

## Symptom, measured 2026-12-10

    python3 test_formal_builtins_conformance.py sorted zipenumerate

Every group whose arm64 build refuses prints the whole debug trace as the
"refusal message", so the two-backend comparison reports a difference:

    FAIL  of_a_list: the two backends refuse DIFFERENTLY ... {'arm64': "DEBUG compile_formal: ordered functions = ['main']\nDEBUG compile_formal:   main: captures=None\nDEBUG _codegen_and_link: ...

`python3 test_formal_x86_64_parity.py` shows the same lines in its own output.

## Where

Unconditional `print(..., file=sys.stderr)` (or plain `print`) calls with a
`DEBUG ` prefix, not gated by any env var or flag. Measured sites:

- `formal/build.py` (15): `make_fn`, `_lift_lambdas`, `walk_expr`,
  `_codegen_and_link` (line ~1717), and others.
- `formal/arm64_codegen.py` (6): `_emit_extern_call` (9706), `_emit_mov_imm`
  (15460), `_emit_malloc` (17373).
- `formal/arm64.py` (4), `formal/model/calls.py` (3), `formal/macho.py` (3),
  `formal/macho_object.py` (2), `formal/link.py` (2: `link_with_clang`,
  `link_dylib_with_clang`), `formal/model/module.py` (1).

Run `grep -rn 'DEBUG ' --include=*.py formal` for the current list.

## Expected

A build writes the refusal sentence (and nothing else) to stderr on refusal, and
debug tracing is either removed or behind an explicit opt-in. Note that
`formal/arm64_codegen.py`'s `_emit_mov_imm` prints once per immediate, so the
noise is large.

## Why it matters

The conformance and parity tests take the first non-empty of stderr/stdout as the
refusal text, so any stray print becomes a wrong answer in a refusal comparison.
It also makes every `fire.py build --formal` log noisy.

## Next step

1. Decide: delete the prints (they read as abandoned debugging), or route them
   through a single `_debug(...)` helper gated by an env var such as `FORMAL_DEBUG`.
   Prefer deletion unless a current debugging workflow in `HOW-TO-DEBUG` names one.
2. Remove or gate every site in the list above in one commit; re-run
   `grep -rn 'DEBUG ' --include=*.py formal` to confirm none remain unconditional.
3. Quick test: `python3 test_formal_builtins_conformance.py sorted zipenumerate`
   should print no `DEBUG` in any failure line; `sorted` and `zipenumerate` should
   pass or fail for their real reasons.
