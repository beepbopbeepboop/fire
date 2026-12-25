# SUITE: stale BUCKETS['check'] member for gpu-offload-validation-part3 breaks suite.py loading

Found 2026-12-24 while replanning `gate-linked-list-copycounter-element`.

## What ran

    python3 tools/suite.py linked-list-copycounter-element

## What was seen

The runner exits before planning any job with:

    suite.py: bucket 'check' lists 'gpu-offload-validation-part3', which is neither a test nor a bucket

`tools/suite.py:6784` still has
`BUCKETS['check'].append('gpu-offload-validation-part3')`, while commit
`bfbb08378` deleted the `gpu-offload-validation-part3` registration and test
`test_gpu_offload_validation_part3.py`. Any `python3 tools/suite.py ...`
invocation (including `test_suite.py`'s import of `suite`) fails the same way.

## What was expected

`tools/suite.py` loads its registry and runs/plans the requested job or
bucket. Every name in a bucket must be a registered test or a bucket.

## Exact next step

Delete the stale `BUCKETS['check'].append('gpu-offload-validation-part3')`
line (around `tools/suite.py:6784`) and re-run
`python3 tools/suite.py --list` and
`python3 tools/suite.py linked-list-copycounter-element` to confirm the runner
loads and the named job is selectable. This is separate from
`bugs/gate-suite-self-test.md`; no suite.py edit was made by the replan lane.

## Done when

The quick test `test_suite_registry_stale.py` (run directly:
`python3 test_suite_registry_stale.py`) passes. It asserts that
`python3 tools/suite.py --list` exits 0 and that the job
`linked-list-copycounter-element` is selectable, and that no bucket member is
a name that is neither a test nor a bucket.
