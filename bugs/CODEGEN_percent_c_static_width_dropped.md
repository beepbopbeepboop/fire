# CODEGEN: `%c` with a STATIC width drops the width (`"%5c" % 72` prints `H`, not `    H`)

**Filed 2026-12-10** by the `bug-mid-gate-native-dumpfull-2` worker while landing the
`%`-format width-form free increment (Status 2026-12-10f of `bugs/mid/gate-native-dumpfull.md`).
A correctness divergence found by measuring the same code the memory increment touched;
filed, not fixed, because that round's scope is the leak.

## What was run

A linked program through `test_gimple.program_stdout_linked`, compared against CPython:

```python
def main():
    print("[%5c]" % 72)
    print("[%5c]" % "i")
    print("[%*c]" % (5, 72))
    print("[%5s]" % "bc")
    print("[%5r]" % "de")
```

## What was seen (compiler) vs expected (CPython)

| spec | compiler | CPython |
|---|---|---|
| `"%5c" % 72` (int code, static width) | `[H]` | `[    H]` |
| `"%5c" % "i"` (str operand, static width) | `[i]` | `[    i]` |
| `"%*c" % (5, 72)` (dynamic width) | `[    H]` | `[    H]` ✓ |
| `"%5s" % "bc"` | `[   bc]` | `[   bc]` ✓ |
| `"%5r" % "de"` | `[ 'de']` | `[ 'de']` ✓ |

So only `%c` with a STATIC width (and no `*`) drops it; `%s`/`%r` and the dynamic-width
`%c` are correct.

## Root cause (read, not changed)

`emit_resolve._format_percent_spec`'s `%c` arm routes through `_sprintf_n` (which applies
the spec text's width) only when `width_ints` is non-empty — and `width_ints` carries only
the `*`/`.*` OPERANDS (`emit_exprs._lower_percent_width_args`; a static width like `5` stays
in the `full_spec` text, `dyn == 0`). The two non-sprintf paths therefore ignore the width:

- cstr operand, no `width_ints`: `return ev` — the operand's own string, no padding.
- int operand, no `width_ints`: `mojo_char_to_str(cv)` — the 1-char string, no padding.

The `%s`/`%r` arms do not have this gap: every spec except the bare `%s`/`%r` goes through
`_sprintf_n(full_spec[:-1] + 's', ...)`, so the static width rides in the format text.

## Exact next step

Make the `%c` arm's static-width specs go through `_sprintf_n` too, mirroring `%s`/`%r`:

- int operand: `nv = gen._to_int64(et, ev)`; when the spec is not the bare `%c`, render with
  `_sprintf_n(full_spec, [nv])` (C's `%c` takes the code as an `int`; the existing `%*c`
  branch already proves the shape — the only change is that the condition becomes "has a
  width/precision OR has `*`", i.e. `full_spec != '%c'` rather than `width_ints`).
- cstr operand: the existing `width_ints` branch already converts `c` -> `s` and passes the
  string; extend its condition to `full_spec != '%c'` the same way (a static width then
  rides in the format text).
- The bare `%c` (no width/precision/flags) keeps today's paths (`ev` / `mojo_char_to_str`).

Beware the freshness tables while there: `mojo_char_to_str` answers a pointer into a static
256-entry table (runtime/fire_runtime.c `mojo_char_to_str`, `_mojo_char_tbl`) — its result
must NEVER be marked fresh or freed (the 2026-12-10f comment in `_format_percent_spec` says
so). The `_sprintf_n` buffer it would replace IS fresh; `_format_percent_spec`'s `%c` arm
already registers those via `ginf.note_fresh_result` (2026-12-10f).

Pin (same style as `test_percent_format_frees_fresh_operand.py`): a linked 1000-iteration
loop printing `len("%5c" % 72)` and `len("%5c" % "i")` must equal CPython's (5, not 1), plus
a shape pin that the static-width `%c` now renders through `sprintf` with the width in the
format text. Run `test_gimple.py` after (it carries the `%c` correctness cases, e.g.
strings/12's `"%c%c" % (72, "i")`).

## Notes

- Not a leak: the static-width paths return the operand itself or a static-table pointer;
  nothing to free. Purely a wrong-output divergence.
- Not measured whether fire.py's own source uses `%c` with a static width (unlikely); the
  divergence is reachable by any user program, so it is a real correctness bug regardless.