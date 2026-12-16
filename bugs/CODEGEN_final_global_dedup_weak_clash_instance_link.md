# CODEGEN: build()'s final global dedup treats weak defs as clashes and localizes the caller's generic-instance object off the foreign-arch link line (case 2d red)

## Symptom

`test_dylib_generic_instances.py` — registered in `tools/suite.py` as
`dylib-generic-instances` with NO `expect=` marker, so the red fails the gate —
fails on master:

    python3 tools/memslot.py --gb 8 --label x -- python3 test_dylib_generic_instances.py
    -> 30 passed, 1 failed
    FAIL 2d: the x86_64 link line carries the caller's instance object

Case 2d stubs the final `-dynamiclib` link, captures argv, and asserts the
caller's foreign-arch monomorphized instance object (the CAS object defining
`_poly_1_T_3_Int_12_coefficients_2_cs`) is ON the link line — the guarantee the
part3 bug pinned (the object used to be gated off the link for a foreign arch;
that gate is gone and part3 is closed). The sibling pins all pass: the instance
object exists and defines the symbol, the link happens exactly once, the arch
flags are present, and case 2c (the REAL foreign dylib defines the instance and
does not leave it undefined) passes. So the dylib still resolves the instance;
what changed is that the link line now carries a LOCALIZED COPY of the instance
object instead of the object itself.

This is a NEW regression, not part3 reopening: it was introduced after the
part3 doc was deleted as fixed (`8a7210684`, whose message records the 31/0
verification), by a lane fixing a different problem.

## Measured (2026-12-15, arm64 Darwin host, one machine state)

- master `334ea6541`: 30 passed, 1 failed — TWICE (deterministic; the second
  run warm from the first's CAS publishes, same result). The two commits master
  has gained since (`01101303d`, `1fb5c44eb`) are bugs/-docs only and touch
  neither `build_stdlib_dylib.py` nor the test, so the red carries to the tip
  as of this writing.
- `8a7210684` (the part3-doc deletion, verified 31/0 in its message):
  31 passed, 0 failed on the SAME host the SAME day with the SAME CAS —
  including `PASS 2d: the x86_64 link line carries the caller's instance
  object`. A real regression between the two, in code: the test file is
  unchanged except one docstring rewording (`62a59ab1b`);
  `build_stdlib_dylib.py` is +300/-34 across the range.
- `git bisect` (good `8a7210684`, bad `334ea6541`, 11 revisions tested of the
  ~990 in range): **first bad commit `2f5b172ec`** — "Fix stdlib dylib build:
  string pool forward declarations, variadic function signatures, and multiple
  definition errors" (2026-12-15), the commit that added the Phase 1/Phase 2
  dedup split, `include_weak=True` instance symbol detection, and the
  "Final global dedup" pass. Its own verification: "compile_stdlib.py passes
  610/610, multiple definition errors eliminated" — it fixed the monolithic
  dylib's duplicate-definition errors and regressed this pin.
- Probe replicating case 2d's flow on master with instrumentation (scratch,
  not committed): the captured link argv carries
  `global_9db285f1....o.local.o` (the instance object's localized copy) and
  `global_66ff369e....o.local.o` (the definer's) — the final dedup's
  `global_<object-basename>` naming — and NOT the instance's CAS path
  `~/.gmojo/cas/inst/9db285f1....o`. (The probe's post-hoc `nm` of the copies
  found nothing only because `build()` deletes its workdir before returning;
  the copies' symbol tables are established from the code and the surviving
  CAS objects below, not from that check.)
- Symbol tables (`nm`) of the three fixture objects: ALL of them define the
  same four `__mojo_gpu_*` globals (`__mojo_gpu_dispatch_count`,
  `__mojo_gpu_failure_count`, `__mojo_gpu_have_device`,
  `__mojo_gpu_kernel_count`) as Mach-O **weak external** definitions
  (`nm -g -m` spells them "weak external"; plain `nm` reports `T`). The
  instance symbol itself is strong `external`, defined ONLY by the instance
  object. Pairwise intersections: caller∩definer = caller∩instance =
  definer∩instance = exactly those four weak symbols.

## Mechanism

`_defined_symbols`' own docstring states the principle the new pass violates:
a weak definition is left out of the clash check by default, because "a weak
definition is merged by the linker rather than colliding." Phase 1 and Phase 2
honor that (their clash sets come from the `include_weak=False` default —
Phase 2's `include_weak=True` on the instance side is harmless because
`seen_syms` lacks the weak defs), so the weak GPU stubs are invisible to them
and the instance object passes Phase 2 with its ORIGINAL path, as it did
before `2f5b172ec`.

The "Final global dedup" block `2f5b172ec` added recomputes every object's
defs with `_defined_symbols_by_object(objs, include_weak=True)` and localizes
any object whose defs intersect `global_seen`:

1. The caller module object (first in `objs`) puts the four weak GPU stubs
   into `global_seen`.
2. The definer module object and the instance object then "clash" on those
   weak symbols and join the link as localized copies: `_localize_symbols`
   demotes the clashing symbols to file-local and the copy keeps every OTHER
   global — including the strong instance symbol.
3. The instance object's original path is no longer on the link line, so
   case 2d's `inst_obj[0] in argv` fails.

Functional impact: the dylib is still correct FOR THE INSTANCE (the localized
copy exports the strong instance symbol — hence 2c passes and the dylib loads),
but the weak GPU stubs no longer merge across objects: each localized copy
carries its own file-local counter, a state-splitting the pre-`2f5b172ec`
link did not have (the linker merged the weak defs). The same
`include_weak=True`-in-a-clash-check pattern also exists in the runtime-object
dedup `af18284a1` added (the three `rtobj_*.local.o` copies in the same argv)
— check it in the same pass.

## Next step

1. In `build()`'s "Final global dedup" block (`build_stdlib_dylib.py`), stop
   treating weak definitions as clashes: compute the clash set with
   `include_weak=False` (the linker merges weak defs; they are not clashes —
   `_defined_symbols`' docstring says exactly this), or skip localization when
   every clashing symbol is weak. Keep the `_init`/`_fini` drop if it is
   earning its keep. Apply the same correction to `af18284a1`'s
   runtime-object dedup if its weak-inclusion is likewise not load-bearing.
2. Verify BOTH directions:
   - `python3 tools/memslot.py --gb 8 --label x -- python3 test_dylib_generic_instances.py`
     back to 31/0, with 2d passing on the ORIGINAL instance-object path;
   - the multiple-definition errors `2f5b172ec` eliminated must STAY
     eliminated: rerun that lane's stdlib-dylib build / its pin (the commit
     message records `compile_stdlib.py 610/610`). If weak-inclusion in the
     clash check turns out to be load-bearing for a real duplicate-definition
     case, find that case before reverting — do not paper over it.
3. If the weak-inclusion is deliberate for some real case, the alternative is
   to update case 2d's pin to accept a localized copy that defines the
   instance symbol — but that weakens the part3-era "the instance object is on
   the link line" guarantee and must be a conscious decision recorded here,
   not a test edit made to make the red go away.

Per the verification policy, a `build_stdlib_dylib.py` change owes the stdlib
compile (`compile_stdlib.py`, skip/unexpected counts must not increase) plus
the targeted test above; the full gate is the integrator's.