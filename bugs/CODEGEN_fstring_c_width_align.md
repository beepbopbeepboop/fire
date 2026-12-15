# CODEGEN: f-string `{x:Nc}` left-aligns the padded character; CPython right-aligns it

Found 2026-12-15 while measuring the `%c` truncation family (probe for
`bugs/CODEGEN_percent_c_non_ascii_truncated.md`). ASCII-general — not a
Unicode issue: the bytes are right, the padding side is not.

## What was run

A program compiled with `test_gimple_runner.compile_mojo_to_gimple_exe`, its
stdout bytes compared with CPython on the same source:

| format | CPython | compiled |
|---|---|---|
| `f"[{72:5c}]"` | `[    H]` | `[H    ]` |
| `f"[{233:5c}]"` | `[    é]` (C3 A9 padded left) | `[é    ]` |

The `%` operator's width form MATCHES CPython (`"%5c" % 72` prints
`[    H]` — it routes through C `sprintf`, which right-aligns an int like a
number; pinned by `test_percent_c_static_width.py`). Only the f-string path
diverges. No test in `test_*.py` pins the f-string `c` width form today
(searched: no `:Nc}` spec and no `_fmt_finish` test), so nothing currently
depends on the left default.

## Root cause

`runtime/fire_runtime.c`, `mojo_fmt_int`'s 'c' branch:
`return _fmt_finish("", cbuf, &f, '<');` — the DEFAULT align argument for
`'c'` is `'<'` (left). CPython's format-spec parser treats `'c'`
integer-like for alignment, so the default is right (`'>'`-family; measured
above for both ASCII and non-ASCII). `_fmt_finish` already honours an
explicit spec align (`f->align`) and already pads by code point
(`mojo_str_codepoint_len`), so only the default is wrong.

## Expected

CPython: the `'c'` width form defaults to right-aligned padding; an explicit
`<`/`^`/`>`/`=` in the spec still wins (`f"{72:<5c}"` is left-aligned on
both sides once the default is fixed — verify against CPython when landing).

## Next step

Change the 'c' branch's `default_align` argument from `'<'` to `'>'` in
`mojo_fmt_int` (keep the `f->align` override — `_fmt_finish` already does).
Then check the other `'c'`-bearing callers of `_fmt_finish` for the same
default (the `%`-operator sprintf path is C code and unaffected). Quick
test: `print(f"[{72:5c}]")`, `print(f"[{233:5c}]")` and an explicit
`print(f"[{72:<5c}]")` in a compiled program compared with CPython bytes —
an addition to `test_percent_c_static_width.py` or a sibling
`test_gimple*.py`.