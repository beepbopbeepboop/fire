# Gate: re-enable linked-list-copycounter-element and retire its stale doc

**Area:** suite registration and gate ledger cleanup for the
`linked-list-copycounter-element` job. Split from
`bugs/hard/gate-linked-list-copycounter-element.md` (hard — no slot: opus).

## Goal

`bugs/hard/gate-linked-list-copycounter-element.md` was re-filed from the old
full-gate ledger at `e6fe6d42c8`, but the job's underlying failure is already
fixed on current master: `9fb72bcf4` keeps C-shape type spellings (`int64_t`)
out of direct type-argument binding (`_is_c_shape_type_spelling` in
`elaborate.infer_struct_type_args`), and both halves of
`test_linked_list_copycounter_element.py` (parts 1 and 2) pass on master.
The registration in `tools/suite.py` still carries
`disabled='bugs/hard/gate-linked-list-copycounter-element.md'`, so the gate
never runs the job.

In one commit: drop the `disabled=` argument from the
`linked-list-copycounter-element` registration in `tools/suite.py`, confirm
the job passes in the suite, and delete
`bugs/hard/gate-linked-list-copycounter-element.md` (the disabled marker's doc
is the switch, and the doc's own two-state rule says delete it when the job is
green). Do not change the test's assertions or behavior.

## Acceptance

- The `linked-list-copycounter-element` registration in `tools/suite.py` has
  no `disabled=` or `expect=` marker.
- `python3 tools/suite.py linked-list-copycounter-element` reports the job as
  one passed test (peak about 0.2 GB, `tiny`).
- `bugs/hard/gate-linked-list-copycounter-element.md` is deleted in the same
  commit, and `python3 tools/dangling_doc_refs.py --ratchet` reports no new
  dangling citation.
- Both halves of `test_linked_list_copycounter_element.py` still pass.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label copycounter-part3 -- \
        python3 test_linked_list_copycounter_element.py

It exits 0 with both `PASS  [local]` and `PASS  [imported]` lines (the
equivalent suite job is `python3 tools/suite.py linked-list-copycounter-element`).
