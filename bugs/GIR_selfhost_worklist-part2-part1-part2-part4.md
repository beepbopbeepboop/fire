# GIR self-host worklist part 2 part 1 part 2 part 4: record the runtime word reading on the self-hosted binary (`add3(*args)`)

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). This part is the
parent doc's runtime half — the measurement every earlier round left
unmeasured because it needs a self-hosted binary (~15-30 min, 16-30 GB
build; an integrator/fleet job, never a light worker's). The parent doc's
static half (sibling parts 2-3 in this split) predicts a healthy pair: the
producer stores the pair under kind `'l'` (`lower_call_arg_pairs`,
`emit_calls.py:15679` at replan measure) and the consumer reads it back as
the bare list pointer through the typed-accessor chain (16093-16094). That
prediction is a code reading, not a measurement; this part turns it into
one, or records exactly how it fails.

Prerequisites, in order: sibling part 1 (the `full_arg_pairs` refusal that
currently stops even the reference whole-file compile, and with it the
self-host build — see `bugs/hard/GIR_selfhost_worklist-part4-part3-part3.md`'s
first diagnostics), then a green fleet self-host build. The two stage1 gcc
loci the parent doc's top note records as closed
(`test_gir_selfhost_stage1_parse_stmt_gcc.py`,
`test_gir_selfhost_stage1_binder_bound_gcc.py`, fix `fcd1628a9`) are NOT
this part's work; both pass at HEAD (verified 2026-12-14).

## Goal

Land the turnkey runtime apparatus in-tree (so the next attempt does not
recreate scratch files in a temp dir, as three rounds already have), and
record on a built binary, in the parent doc's Status: the `selfhost_probe`
verdicts and the consumer's runtime reading — the word, its kind/header at
the first pair read, and whether the fault (if any) is `w == 0`, a boxed
kind other than `'l'`, or a bare unregistered word.

## Acceptance

- New test `test_gir_selfhost_worklist_part2_part1_part2_part4.py` embeds:
  the `add3` program (`def add3(a, b, c)` / `args = [1, 2, 3]` /
  `print(add3(*args))`), an lldb batch + python callback generated into
  `.tmp/` at run time, with breakpoints filtered to the
  `_expand_sole_spread_into_fixed_slots` caller on the HEAD accessors
  (`mojo_list_get_str_checked` for slot 0 is the first pair read; keep
  `mojo_word_subscript` too — it may simply never hit on the HEAD chain)
  plus `mojo_raise_type_error`/`mojo_raise_index_error`, printing
  `x0`/`x1` and the `MojoList` header (`data,len,cap`, first elements) at
  `x0`. Breakpoints are re-derived from sibling part 2's HEAD chain, not
  copied blindly from the parent doc's 2026-12-11 Acceptance.
- On the integrator-built binary (exact commands in the parent doc's last
  Status, steps 2-4): `tools/selfhost_probe.py probe <dir>` verdicts for
  the `add3` program and `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`,
  recorded verbatim in the parent doc; and the lldb reading (`w`, `i`,
  len-2 header with element 0 the ctype string = healthy pair, or the
  raised message), recorded in the parent doc.
- Disposition recorded, branch chosen by the reading, not guessed here:
  healthy (`identical` + len-2 header) — the parent doc closes per its
  step 5 (delete + `python3 tools/dangling_doc_refs.py --ratchet`, parent
  part 3 close-out alongside); raises — the reading names the locus
  (producer 15679 or consumer 16093-16094 at replan measure) for the
  parent part 3 fix. No fix is chosen in this part.

## Done when

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part4 -- python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py

The test's reference half (seconds, no binary): the embedded `add3` program
under `fire.py run` equals CPython on the same text, and the generated lldb
apparatus contains the filtered breakpoints above. Like its sibling part
tests it stays unregistered in the gate (the `SELFHOST_OUT` class in
`test_suite.py`'s UNREGISTERED table); the binary half is the integrator
commands in Acceptance, whose output is recorded in the parent doc — an
unset `SELFHOST_OUT` must not read as a pass for that half.
