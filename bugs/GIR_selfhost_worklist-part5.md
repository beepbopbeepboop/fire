# GIR self-host worklist part 5: `repr("\x00")` prints `''`

Split from `GIR_selfhost_worklist` (hard). A `'\x00'` string literal compiles to an empty C string,
so `repr("\x00")` prints `''` where CPython prints `'\x00'`.

Affected corpus program: `strings/18_repr_string_quotes.py`.

## Goal

Make the self-hosted compiler lower a string literal containing an embedded NUL to a C string
with the correct length (or an escaped byte sequence), so `repr` sees the NUL and prints `'\x00'`.

## Acceptance

- `strings/18_repr_string_quotes.py` is OK under the self-hosted binary.
- `print(repr("\x00"))` prints `'\x00'`, and `len("\x00")` is 1.
- The doc records where the literal is emitted as a NUL-terminated C string and where its length
  is lost.

## Done when

New test `test_gir_selfhost_worklist_part5.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/18_repr_string_quotes.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Measure the reference path first (`python3 fire.py run` on a two-line program). If the reference
  is already right, the defect is only in the compiled literal emitter; say so in the doc.
- A NUL inside a literal cannot be represented as a plain C string; the fix is to carry the length
  (the runtime string constructor that takes a length) rather than to strip the NUL.

## Status (2026-12-10): literal fold landed; value-level NUL still lost (planning round)

### Measured state

Measured on the reference codegen (`python3 fire.py build -o <out> <file>`, then run). The
self-hosted binary was NOT built or run this round (a build is ~15 min / 10 GB and is the
integrator's job), so acceptance #1 is unverified.

| program | interpreter (`fire.py run`) | compiled (reference codegen) |
|---|---|---|
| `print(repr("\x00"))` | `'\x00'` | `'\x00'` (ok) |
| `print(len("\x00"))` | `1` | `1` (ok) |
| `print(repr("a\x00b"))`, `print(len("a\x00b"))` | `'a\x00b'`, `3` | `'a\x00b'`, `3` (ok) |
| `s = "\x00"; print(repr(s))` | `'\x00'` | `''` (WRONG) |
| `s = "\x00"; print(len(s))` | `1` | `0` (WRONG) |
| `t = "a\x00b"; print(len(t))` | `3` | `1` (WRONG) |
| `u = "x" + "\x00"; print(len(u))` | `2` | `1` (WRONG) |
| `s = "\x00"; print(s)` | emits a NUL byte | emits nothing (WRONG) |
| `e = "é"; print(len(e))` | `1` | `1` (ok: `mojo_str_codepoint_len` counts non-continuation bytes) |

So the literal case the doc was written for is already fixed. The `repr("\x00")` fold is in
`mojo/backend_gimple/emit_calls.py` `_lc_repr_arm` / `_literal_body_has_nul`, landed in
961403e1e. It folds only a literal whose RAW body contains a NUL escape, and it returns
Python's repr computed at compile time. It does not help any value that is not a literal.

### Where the length is lost (root cause, still open)

- A `str` is a NUL-terminated UTF-8 `char *` everywhere in the compiled path
  (`TypeLattice`: `str` -> `char *`; `MojoStr` exists but is the less-common wrapped form).
- `mojo/backend_gimple/emit_exprs.py` `_lower_StringLiteral` (plain path, ~line 520):
  `_c_escape(val)` turns `\x00` into the C octal escape `\000`, and `_intern_string` puts it in
  the `_slit_N` pool. The C compiler then stores a NUL byte, so every reader stops there.
- Every reader calls `strlen` or a `char *` runtime entry: `mojo_str_codepoint_len`,
  `mojo_repr_str`, `mojo_str_print`/`print`, `mojo_str_cat`, `mojo_str_slice`, and about 159
  `strlen(` sites in `runtime/fire_runtime.c`. Any value that carries a NUL is truncated at it.

### Decision needed (the one that picks the implementation)

- **A. Length-carrying `str`** (every `str` value is a `MojoStr *` with `len`). This is the
  textbook fix. It changes the ABI of every `str` operation in `gimple_codegen`,
  `mojo/backend_gimple/emit_*.py`, `cpp_async.py`, and `runtime/fire_runtime.c`. It is a
  multi-round program, and it would have to land atomically with the self-host closure.
- **B. Modified-UTF-8 NUL encoding (recommended).** Store U+0000 as the two-byte overlong
  sequence `C0 80` (Java's "modified UTF-8"). `C0 80` is never produced by a valid UTF-8
  encoder, so it cannot collide with real text, and the `char *` ABI and the NUL terminator
  stay intact. `mojo_str_codepoint_len` already counts `C0 80` as ONE character (`C0` is a lead
  byte, `80` a continuation byte), so `len` is already right. The change is at the boundaries
  only.

Recommendation: B. It is self-contained, it keeps the `char *` ABI, and it is the only option
that a single round can finish. The cost is that the invariant "no `C0 80` in a `str`" must be
enforced at every byte-to-str boundary (see step 5).

### Plan for B (exact files and ordering)

1. **Literal emitter.** In `emit_exprs.py` `_lower_StringLiteral`, on the plain (non-bytes,
   non-f-string) path, map each decoded U+0000 to the two C escapes `\300\200` before
   `_c_escape` and `_intern_string`. Keep the bytes path (`is_bytes`) unchanged: it already
   emits raw octal bytes. Mirror the same mapping in the f-string literal parts (`plain`,
   `emit_exprs.py` ~line 540) so `f"a\x00"` is consistent. Also `_emit_string_literal` in
   `gimple_codegen.py`.
2. **Runtime write side.** In `runtime/fire_runtime.c`, add `mojo_str_write(FILE *, char *)`
   that converts each `C0 80` to one NUL byte while writing. Route `mojo_str_print` and the
   `print` lowering through it, and the file-write paths that take a `str`.
3. **Repr.** `mojo_repr_str` (fire_runtime.c, referenced at ~1527 and ~4298) must render
   `C0 80` as `\x00`, and `_python_repr_text` in `emit_calls.py` must render a decoded NUL the
   same way. Once that is correct, `_literal_body_has_nul` and the `_lc_repr_arm` fold can be
   DELETED (they become a special case of the general path). Delete them in the same commit.
4. **Index, ord, slice.** `ord(s)` on a `C0 80` character must return 0 (decode the pair as one
   code point). Check `mojo_str_char_at` and `mojo_str_slice`, which index bytes today; for
   non-ASCII they are already wrong, so the NUL pair only needs to be "one character" wherever
   codepoint indexing exists. Scope this step's test to `ord` and `len` first.
5. **Byte boundaries (the invariant).** `str.encode` / `mojo_bytes_from_str` must map `C0 80`
   to one `0x00` byte, and `bytes.decode` / `mojo_str_from_bytes` must map a `0x00` byte to
   `C0 80`. Any input byte sequence that contains a literal `C0 80` must NOT be accepted into a
   str as-is: the decoder must reject it (or substitute U+FFFD), so the encoding stays
   injective. Without this, `b"\xc0\x80".decode("utf-8", "replace")` would produce a value that
   prints as NUL. (`fire_runtime.c` `mojo_bytes_from_str` and the decode path.)
6. **Tests.** (a) The doc's Done-when test: `test_gir_selfhost_worklist_part5.py` runs
   `tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/18_repr_string_quotes.py`
   and asserts OK; it fails when `SELFHOST_OUT` is unset. (b) A reference-codegen regression
   test next to `test_gimple*.py` that compiles the table above with `fire.py build` and asserts
   the interpreter's output, so it fails before step 1 and passes after. (c) A `bytes`
   round-trip test for step 5.

### What this round did NOT do

- No code changed. The literal `repr` case already passes on the reference codegen, so no
  change was made for it. The `_literal_body_has_nul` fold is a known special case that step 3
  removes.
- No regression test was added. A test that only asserts the table above fails today, and
  adding a red test to the tree is not a landing. It belongs in the implementation round, with
  the change that makes it pass.
- The self-hosted binary was not built. Acceptance #1 is the integrator's to confirm.
