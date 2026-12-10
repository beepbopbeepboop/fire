# FORMAL: the `formal-dylib` job is red on master with 5 failures in the mach-O / runtime lane

Status (2026-12-09, filed from `bug:FORMAL_call_proof_gen_reds_behind_the_same_image_fix`
triage — the whole file was run once to check the call-proofgen round's generator
fix did not regress it): NOT INVESTIGATED here — none of the five touches the
proof generator (26 of 31 rows PASS, including the Lean termination proofs), and
the subjects are the mach-O linker, symbol binding, and the runtime's stack-floor
guard. Each needs its own pass; this doc is the measurement so the reds are not
mistaken for fallout of that round. Re-measured at the LAND onto master
(2026-12-09, after the merged `macho_section_extent` refactor):
**PASS=26 FAIL=5**, the same five rows with the same messages.

## What was run

```
python3 tools/memslot.py --gb 8 --label final-dylib -- python3 test_formal_dylib.py
```

(the file runs as a script with its own `shared` setup, not under pytest —
`python3 -m pytest test_formal_dylib.py` cannot resolve its `shared` argument).
Result: **PASS=26 FAIL=5**, peak 2.9 GB.

## What was seen (the five, verbatim messages)

1. `dylib structure and export trie` — `missing load command 0x80000022`
   (the dylib image carries no `LC_dylib_info`-family load command the row
   expects).
2. `an export symbol that already begins with an underscore` — `the image
   binds [] for the C names ['__pkg__helper_twice_9f63a2',
   'helper_add_2dbb98']; the bind stream carries the C identifier as given
   and dyld prepends the underscore, so a name that already begins with one
   must not lose it (formal/macho_linker.py's _bind_info)`.
3. `a dylib export traps at its stack floor, not a signal` — `[arm64]
   deep(240) past the stack budget should exit 2 (the floor trap), got -11
   (signal 11)`: the runtime takes a SIGSEGV instead of the guard's exit.
4. `executable links a dylib and runs` — `linklib_a.dylib is not an
   LC_LOAD_DYLIB dependency` (the linked executable's dependency list shows
   `@rpath/linklib_a.dylib` but the row's check does not read it as one).
5. `the dylib's mach header flags and stub/GOT metadata match ld` — `the
   library calls out but carries no __DATA_CONST GOT segment`.

Rows 1/4/5 are the tree's own macho output vs what the row (or the system
`ld`) expects; row 2 is `formal/macho_linker.py::_bind_info`; row 3 is
runtime behavior. Whether any of them is environmental (this machine's
toolchain) vs a tree defect is exactly what the next step has to decide.

## What was expected

`formal-dylib` green — it is registered in `tools/suite.py` with NO `expect=`
("No `expect=` any more", the comment at the registration), and it is in the
`proofs` bucket, so a red here is an undeclared red of that bucket.

## Exact next step

Triage each of the five into its own `bugs/FORMAL_dylib_*.md` (one doc per
bug — this doc is the cluster measurement, not five causes), starting with the
cheapest discriminator for the mach-O three: build one dylib by hand and read
its load commands / GOT segment against the row's expectation, and decide
whether the row or the emitter moved. Row 3 needs a dylib run under lldb (the
tree's recorded debugging method) to see where the floor guard's edge is
crossed. Do not pin the job `expect=` without a reason per row.