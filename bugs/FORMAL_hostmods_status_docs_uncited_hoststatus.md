# Census red: `status docs cite hoststatus` (heap.mojo, strings.mojo)

**Job:** `formal-hostmods-census` (`test_formal_hostmods_census.py`, test
`status docs cite hoststatus`). Observed 2026-12-09 on work/bug-gate-formal-admitted
while running the census as a quick test for an unrelated hostmod edit.

**What fails:** the rule requires any hostmod whose text says `0 on success`
or `-1 on failure` to cite `hoststatus`. Two files do not:

- `formal/hostmods/heap.mojo:44` — "Returns 0 on success."
- `formal/hostmods/strings.mojo:83`, `:112`, `:249` — "Returns 0 on success, -1 on failure."

Both lines predate the admitted-contract work (present at HEAD).

**Expected:** either the files cite `hoststatus` (the status convention module,
`formal/hostmods/hoststatus.mojo`), or their wording is changed to the convention
the rest of the tree uses.

**Next step:** read `hoststatus.mojo` and the other hostmods that already pass
this rule (e.g. `fcntl.mojo`), then add the citation (or reword) in `heap.mojo`
and `strings.mojo`. Then run `python3 test_formal_hostmods_census.py` — all four
tests must pass. Do not add the files to an exemption list.

## Done when

`python3 test_formal_hoststatus_citations.py` passes — the fast regression that
pins the `status docs cite hoststatus` rule itself on synthetic sources and on
the real corpus, including the two files above — and
`python3 test_formal_hostmods_census.py` reports `PASS=4 FAIL=0` (106/106 rows).
This doc is deleted in the commit where both hold.
