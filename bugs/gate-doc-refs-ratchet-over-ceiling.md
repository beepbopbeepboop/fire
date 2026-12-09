# gate: `doc-refs` is red — 8 files cite more deleted docs than the ledger allows

Filed 2026-12-09 while landing `LAND-codegen-adopt-emitted-sig-symbol-col-2` (that doc is deleted by the landing; this defect is unrelated to it and was already present at the branch's base commit).

This is NOT the `doc-refs-stale-verdicts` job (that one is `test_dangling_doc_refs.py` and was re-enabled on master by fc37ea334). This is the `doc-refs` job, `tools/dangling_doc_refs.py --ratchet`, registered in `tools/suite.py` with no `expect=` marker, in the `check` bucket.

## Symptom

On the integration tip `ef32c1e56` and on top of it:

```
$ python3 tools/dangling_doc_refs.py --ratchet ; echo $?
ledger: 1 entry(ies) the corpus has outgrown — the citation(s) were fixed, so the ceiling may be dropped:
  tools/test_swarm_rescue.py: 0 (baseline 12) — entry is stale; delete it, or re-run --write-baseline
ratchet: 8 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
  bugs/CODEGEN_globals_subscript_store_new_module_global.md: 3 (baseline 0)
  bugs/CODEGEN_list_concat_rowless_zeros_print_none.md: 1 (baseline 0)
  bugs/CODEGEN_list_slot_store_keeps_int_kind.md: 1 (baseline 0)
  bugs/CODEGEN_mixed_list_bignum_float_compare.md: 1 (baseline 0)
  bugs/CODEGEN_module_globals_text_into_int_global_refused.md: 1 (baseline 0)
  bugs/LAND-gpu-offload-validation-nvidia-part3b.md: 1 (baseline 0)
  bugs/OPEN_WORK.md: 1 (baseline 0)
  test_formal_svc_x16.py: 1 (baseline 0)
1
```

The cited targets no longer exist in the tree. They were retired by landed
commits — `6cd1368ca` ("gate: retire six stale red-gate docs") deleted
LAND-compile-fail-tools-cases-generator-a (deleted), gate-module-globals-compiled (deleted), and FORMAL_x86_endtoend_memory_ceiling_over8GB-part2 (deleted); the list-kinds row family is from `be2d55e0e`/`67466c398` deleting CODEGEN_list_kinds_row_desyncs_on_plain_append (deleted) and CODEGEN_unmarked_param_bignum_cmp (deleted); GPU_offload_validation_nvidia-part3a (deleted) and FORMAL_svc_exit_handling_incomplete (deleted) likewise predate this filing.

`tools/dangling_refs_baseline.py` has no entry for any of the 8 citing files, so their ceiling is 0. The ledger was therefore not regenerated (and the citations not cleaned) in the commits that deleted the target docs.

Because `doc-refs` is a `check`-bucket job with no `expect=` marker, every lane's `make check` is red until this is resolved, independent of what that lane changed.

## What I expected

Either the retiring commit rewrites each surviving citation to name the BUG (its symptom, or the commit that fixed it, which is the preferred fix per `CLAUDE.md`), or it banks the sweep with `--write-baseline` and commits the regenerated ledger. Neither happened.

## Exact next step

1. For each of the 8 rows, open the citing line and rewrite the deleted-doc path into prose (name the symptom / the fixing commit). Seven are one-line references in bug docs; `test_formal_svc_x16.py` is one reference in a docstring (the `test_arm64_encoders.py` shift-sweep comment at the top of `test_formal_svc_x16.py` shows the accepted wording).
2. If any reference is deliberate history rather than a pointer, use the documented convention in `tools/dangling_doc_refs.py` (`bare_find`'s `deleted_convention`): write the bare stem with the word "deleted" on the same line, which neither walk counts.
3. The stale `tools/test_swarm_rescue.py: 12` ledger entry is a separate nit: its citations resolve now, so `python3 tools/dangling_doc_refs.py --write-baseline` drops it. If step 1 is done, run `--write-baseline` once at the end and commit the ledger alone.
4. Verify with `python3 tools/memslot.py --gb 8 --label docrefs -- python3 tools/dangling_doc_refs.py --ratchet` (exit 0; ~1.4 s) — no gate, no stdlib sweep needed.

Measured cost of the failing job: 1.4 s / 0.15 GB (`MEMCLASS['doc-refs']` in `tools/suite.py`).
