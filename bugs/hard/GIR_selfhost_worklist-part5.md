SPLIT: GIR_selfhost_worklist-part5-part1, GIR_selfhost_worklist-part5-part2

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

## Status (2026-12-10): fix B landed for the reference codegen; self-host acceptance still open

### Landed (2026-12-10, implementation round)

Option B (modified-UTF-8 NUL, `C0 80`) is implemented, with its regression test
`test_gimple_string_nul_literal.py` (fails on the parent tree, passes here; the
table below is checked against CPython output, byte for byte):

- `mojo/middle/types.py` `_c_escape`: every spelling of U+0000 in a literal (`\x00`,
  `\0`, `\000`, `\u0000`, `\U00000000`, `\N{NULL}`, a raw NUL) becomes the octal
  pair `\300\200`. The C literal then holds two non-zero bytes, so `char *` readers
  see the whole string. Covers the plain path, the f-string parts and `gimple_codegen`'s
  `_emit_string_literal`, since they all go through this one function.
- `runtime/fire_runtime.c` `mojo_str_put_n`: `mojo_print`, `mojo_print_stderr` and
  `mojo_str_print` write `C0 80` as one 0x00 byte.
- `mojo_repr_str`: `C0 80` renders as `\x00`.
- `mojo_bytes_from_str` (UTF-8): `C0 80` becomes one 0x00 byte. `mojo_bytes_decode`
  (ascii, latin-1, utf-8 strict and lenient) writes `C0 80` for a 0x00 byte. Strict
  UTF-8 already rejects `C0 80` ("invalid start byte", as CPython does); lenient turns it
  into U+FFFD, so no input can produce the NUL pair by accident.
- `mojo_chr(0)` returns the registered `C0 80` string.
- Deleted: the compile-time `repr` fold (`_literal_body_has_nul`, `_python_repr_text`,
  the branch in `_lc_repr_arm`). It is subsumed by the runtime rendering above.
- `len`, `ord` and `==` needed no change: `mojo_str_codepoint_len` counts `C0 80` as one
  character, `mojo_utf8_next` decodes it to 0, and `strcmp` compares it as bytes.

Measured on the reference codegen, before (parent tree) and after: `s = "\x00"; print(repr(s))`
was `''` and is `'\x00'`; `len(s)` was 0 and is 1; `print(s)` emitted nothing and emits the
NUL byte; `len("a\x00b")` was 1 and is 3; `len(chr(0))` was 0 and is 1.

### Quick-test verification (2026-12-10, worker round)

- `python3 test_gimple_string_nul_literal.py` (under `tools/memslot.py --gb 8`): PASS, exit 0,
  peak 1.0 GB.
- `python3 test_gir_selfhost_worklist_part5.py` with `SELFHOST_OUT` unset: FAIL with the
  "SELFHOST_OUT is unset" message, exit 1, as the Done-when requires.
- No remaining references to the deleted `_literal_body_has_nul` / `_python_repr_text`.
- The Done-when test has NOT passed (no self-host build was run), so this doc is still open.

### Sink round (2026-12-10): `sys.stdout.write` and file `write` now carry `C0 80`

- Found by the extended `test_gimple_string_nul_literal.py` (new `sinks` program): before
  the fix the binary wrote `b'\xc0\x80a\xc0\x80b\n...'` where CPython writes
  `b'\x00a\x00b\n...'`. Confirmed it fails on the unfixed runtime, then passes after.
- `runtime/fire_runtime.c` `mojo_stream_write` and `int_write` now call `mojo_str_put_n`
  (the same writer `print` uses), so the encoding is decoded in one place.
- Quick tests: `test_gimple_string_nul_literal.py` PASS (exit 0, peak 1.0 GB);
  `test_gir_selfhost_worklist_part5.py` with `SELFHOST_OUT` unset FAILS as the Done-when
  requires. The Done-when test has still not passed, so this doc stays open.

### Set-print sink (2026-12-10, worker round)

- `runtime/fire_runtime.c` `mojo_set_print`: a str member was printed as `printf("\"%s\"")`,
  which (a) stopped at a NUL and (b) used double quotes where CPython uses repr's single quotes
  (`{'a'}`). It now prints `mojo_repr_str(member)`, the same renderer `repr` uses, so
  `{"a\x00b"}` prints `{'a\x00b'}`, matching CPython byte for byte.
- Quick tests: `test_gimple_string_nul_literal.py` PASS (its `sinks` program now includes
  `print({"a\x00b"})` and `print({"a"})`, compared to CPython bytes); `test_gimple_set_op_boxed_container_local.py`
  PASS. The pre-fix output was `{"a"}`-style and differs from CPython, so the new lines fail on the
  parent tree; I did not re-run the parent tree to measure that.

### Still open

- **Acceptance #1 (self-hosted binary) is unverified.** `test_gir_selfhost_worklist_part5.py`
  (the Done-when test) is written and fails without `SELFHOST_OUT`, as the Done-when
  requires. It needs `tools/selfhost_probe.py build` (about 15 minutes, 10 GB) and is the
  integrator's run. Note the probe prints `identical`, not `OK`, for a match; the test
  checks for `identical`. **This doc is not deleted** until that test passes.
- **Stdlib gate:** `compile_stdlib.py` and `build_stdlib_dylib.py` were not run (the
  integrator's job). The `_c_escape` change reaches every str literal in the stdlib, so
  `skip` and `FAILED` counts must be compared before and after.
- **Other byte-to-output sinks still use `char *` reads.** Audited 2026-12-10 (sink round
  below): `mojo_stream_write` (`sys.stdout.write`/`stderr.write`) and `int_write` (file
  write of a `str`) now go through `mojo_str_put_n`. `mojo_set_print` was fixed in the
  set-print round above. Still NOT audited: the `%`/format paths, and
  `mojo_str_char_at`/`mojo_str_slice` (byte indexing, which is already wrong for non-ASCII).
  A `str` that reaches any of these still prints `C0 80` as two bytes or stops at the NUL.
- **`"\xNN"` for NN >= 0x80 is a raw byte today**, not a UTF-8 encoding of U+00NN (a
  pre-existing gap). So the source literal `"\xc0\x80"` now reads as a NUL. A
  correct fix encodes `\xNN` as UTF-8 in `_c_escape`; that is a separate bug.
- Step 4 (index/slice of a NUL-bearing string by codepoint) is only checked for `len` and
  `ord`; `mojo_str_slice` and `mojo_str_char_at` were not changed.

### Format and slice audit (2026-12-11, worker round)

- Measured the `%`-format, f-string and slice paths on the reference codegen
  (`fire.py build` then run) against CPython: `"[%s]" % s`, `"[%s]" % t`, `f"[{s}]"`,
  `f"[{t}]"`, `len(f"{t}")`, `repr(t[0:2])`, `len(t[1:])`, `repr(t[1])` all match
  byte for byte. No runtime change was needed for these sinks.
- Pinned as the `FORMAT_PROGRAM` case in `test_gimple_string_nul_literal.py`, which
  PASSES (exit 0, peak 0.9 GB).
- Still open from the audit: `mojo_str_char_at` / `mojo_str_slice` index bytes, so
  codepoint indexing past a NUL pair is not checked beyond the `t[1]` / `t[0:2]` cases above.
- The Done-when test and self-host acceptance #1 are unchanged: the doc stays open until
  the integrator's `tools/selfhost_probe.py build` run passes `test_gir_selfhost_worklist_part5.py`.

### Planning-round notes (kept for the record)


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

### What the planning round did NOT do (superseded by the landing above)

- No code changed. The literal `repr` case already passes on the reference codegen, so no
  change was made for it. The `_literal_body_has_nul` fold is a known special case that step 3
  removes.
- No regression test was added. A test that only asserts the table above fails today, and
  adding a red test to the tree is not a landing. It belongs in the implementation round, with
  the change that makes it pass.
- The self-hosted binary was not built. Acceptance #1 is the integrator's to confirm.

### Index and slice audit (2026-12-11, worker round part5-2)

- Measured codepoint indexing and slicing past a NUL pair on the reference codegen
  (`fire.py build` then run) against CPython: `t[2]`, `t[-1]`, `t[1:]`, `t[2:]`,
  `ord(t[1])`, `len("é\x00x")`, `u[1]`, `u[2]`, `u[1:3]` all match byte for byte.
  No runtime change was needed: `mojo_str_slice` converts codepoint offsets through
  `mojo_utf8_codepoint_to_byte_offset`, which counts `C0 80` as one character.
- Pinned as the `INDEX_PROGRAM` case in `test_gimple_string_nul_literal.py` (PASS, exit 0,
  peak 0.9 GB). This closes the step-4 "index/slice" item from the planning round.
- Still open: `mojo_str_char_at` (`runtime/fire_runtime.c`, the `MojoStr *` byte accessor,
  `s->data[i]`) is byte-indexed by design and was not reached by any program above. Its
  callers are the wrapped-`MojoStr` codegen forms (`emit_resolve.py`, `emit_loops.py`); a
  NUL-bearing value through that path is not yet measured.
- Done-when is unchanged: `test_gir_selfhost_worklist_part5.py` with `SELFHOST_OUT` unset
  still FAILS as required (checked this round). The doc stays open until the integrator's
  `tools/selfhost_probe.py build` run makes that test pass.

### Materialize-as-list round (2026-12-13, lane a20n44-gir-selfhost-worklist-part5)

- Found the remaining byte-indexed sibling of the part5-part2 for-loop fix:
  `_materialize_as_list`'s char* arm in `mojo/backend_gimple/emit_infra.py`
  bounded its loop by `mojo_strlen` (bytes) and read each element with the byte
  accessor `mojo_char_at_str`, so every form that materializes a string into a
  list through that chokepoint (`list(s)`, `tuple(s)`, `"".join(s)`, `sorted(s)`,
  enumerate/all/any over a str) split a multi-byte character -- and the NUL's
  C0 80 pair -- into one garbage element per byte.
- Landed: that arm now uses `mojo_str_codepoint_len` (bound) +
  `mojo_char_at_str_cp` (element), mirroring `emit_loops._gen_for_cstr` and the
  bytes arm directly above it. This was the last `mojo_char_at_str` emission in
  the backend; the runtime function itself is unchanged (declared, no caller).
- Measured before/after on the reference codegen (`fire.py --dump-full` of a
  list/tuple/join/sorted program): before, the generated C spelled
  `mojo_strlen` + `mojo_char_at_str` in the materialize arms; after, no byte
  accessor remains and `mojo_char_at_str_cp` count rises 5 -> 7. Build-and-run
  through the single-TU path (`_run_pipeline` + gcc + `fire_runtime.c`) against
  CPython: `list(t)`, `len(list(t))`, `repr(list(t))`, `list(u)`, `tuple(t)`,
  `"".join(t)` all match byte for byte (`t = "a\x00b"`, `u = "é\x00x"`, NUL
  included), pinned as `MATERIALIZE_PROGRAM` in
  `test_gimple_string_char_at_nul.py`. That file's own harness builds via
  `fire.py build` (stdlib dylib), which on this master state aborts at load
  (`dyld: symbol not found in flat namespace '_typing_Literal'` in the freshly
  built `build/libmojostdlib.arm64.dylib`, reproduced after deleting the local
  dylib -- a current-tree dylib defect outside this doc); hence the single-TU
  verdict above rather than the file's harness this round.
- New measured divergence, NOT fixed here (separate compare locus):
  `sorted("a\x00b")` orders the NUL character after `'b'` on the compiled path
  but first under CPython (['a', 'b', '\\x00'] vs ['\\x00', 'a', 'b']), because
  string comparison is `strcmp` over the modified-UTF-8 bytes and C0 sorts
  above ASCII. `sorted` is therefore excluded from the pinned program. Fixing
  it means a codepoint-aware compare at every `strcmp` compare site (sorted,
  `<`/`>` on str, min/max) -- its own round; noted so nobody re-derives it.
- Still open, unchanged: acceptance #1 (self-hosted binary) -- the Done-when
  test `test_gir_selfhost_worklist_part5.py` still needs the integrator's
  `tools/selfhost_probe.py build`; and the
  `mojo_str_char_at` note from part5-part2 is now moot for emission (no emitter
  remains; the Mojo-`Str` subscript already lowers via `mojo_char_at_str_cp`).
- Verification this round: `python3 tools/suite.py stdlib` PASS, exit 0
  (stdlib-syntax ok, peak 2.6 GB; stdlib-dylib DISABLED by its own doc switch)
  on a `MEMLIMIT_GB=8` rerun after a first RESOURCE cap at the 4 GB ceiling
  under machine load -- the cap is a load fact, not a verdict. The pinned
  `MATERIALIZE_PROGRAM` matches CPython byte for byte through the single-TU
  path above; it will run through the file's `fire.py build` harness once the
  dylib load defect noted above is fixed.
