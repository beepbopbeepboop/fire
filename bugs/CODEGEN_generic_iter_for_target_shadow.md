# CODEGEN generic-iter for-target: shadow/name mismatch and empty-iterable divergence

A for-loop whose iterable is an UNTYPED word (a parameter, an unannotated
local) takes the generic-iter dispatch path in `_gen_for_iter`
(`mojo/backend_gimple/emit_loops.py`), which lowers a runtime-dispatch chain
(file-lines / dict-iter / registered-list / set / gen-handle / class-members /
boxed-list branches). The target's handling on that path is broken in two
measured ways. Found 2026-12-12 while measuring the binding shapes named by
`bugs/GIR_selfhost_worklist-part7-part3.md` item 3 (for-loop targets /
function parameters / augassign); PRE-EXISTING and independent of the
record-staleness class that doc's fix landed — G1 carries no dict record at
all, and E2 was broken identically before the rebind fix (this path's
consumers never consult the record; they read the raw target/shadow word).

## What I ran

Reference-compiled (`test_gimple_runner.compile_mojo_to_gimple_exe`) vs
CPython, work-10732, 2026-12-12.

G1 — plain generic iter, NO dict record anywhere:

```python
def f(v):
    for x in v:
        pass
    if x:
        print("G1-truthy: truthy")
    else:
        print("G1-truthy: falsy")
    print("G1-repr:", x)

def probes():
    f([1, 2])
    f([])

probes()
```

E2 — a recorded read rebound by the generic-iter target:

```python
d = {}
d["f"] = False
d["lst"] = []
d["one"] = [5]

def run(v):
    x = d["f"]
    for x in v:
        pass
    if x:
        print("E2-runtime: truthy")
    else:
        print("E2-runtime: falsy")
    print("E2-repr:", x)

def probes():
    run(d["lst"])
    run(d["one"])

probes()
```

G2 (control) — the same shape with a LOCAL list iterable (the typed path,
not the generic dispatch): `lst = [3, 4]; for x in lst: pass; print(x)` —
MATCHES CPython. The bug is specific to the untyped/generic dispatch path.

## What I saw

G1: CPython prints `G1-truthy: truthy\nG1-repr: 2\n` and then RAISES
NameError on `f([])` (an empty loop leaves the target unbound; consuming it
is an error) — exit 1. The compiled program prints
`G1-truthy: truthy\nG1-repr: 2\nG1-truthy: falsy\nG1-repr: []\n` — exit 0.
The empty-iterable call prints `falsy` + `[]`: the target's word ends up a
registered empty-list word (`mojo_cstr_or_int_str` renders a registered
container from its entries) where CPython says the name is unbound.

E2: CPython prints `falsy/False/truthy/5`. The compiled program prints
`truthy/<decimal address>/truthy/<decimal address>` — the post-loop consumers
answer off a raw word that is neither the element nor a readable box. Broken
identically BEFORE and AFTER the part7-part3 rebind fix (the consumer here
never consults the record).

The C evidence (`compile_to_gimple_with_cpp` dump of E2): the generic-iter
dispatch lowers the target through `_shadowN_<name>` identifiers minted by
`_declare_var(force=...)` re-typing. The dispatch branches write DIFFERENT
identifiers — `x` (the file-lines / registered-list / set / dict-iter
branches), `_shadow1_x` (the gen-handle str-kind branch), `_shadow2_x` (the
gen-handle non-str branch) — and the post-loop consumer reads `_shadow2_x`:
`_t95 = _shadow2_x != 0` (raw, no `mojo_truthy_word`) and
`mojo_cstr_or_int_str(_shadow2_x)`. A branch/consumer name-capture mismatch:
for a registered-list argument the branch that runs writes `x`, and the
consumer reads a `_shadow2_x` that branch never assigns.

Contrast (G1, single call): when the target is NOT pre-declared, the loop
declares it and the consumer reads it kind-aware (`mojo_truthy_word(x)`,
`mojo_cstr_or_int_str(x)`) — no shadow, correct. The shadow is minted when
the target is pre-declared (E2: `x = d["f"]` declares it first) and the
generic path force-re-types it.

## What I expected

CPython semantics: an empty-iterable call leaves the target unbound (a
consumer of it is a NameError); an executed-loop consumer answers off the
element; a recorded read rebound by the loop answers off the element once
the stale record is cleared (the part7-part3 fix, landed on branch
work/bug-gir-selfhost-worklist-part7-part3, does clear it — this doc's bug
is what is left AFTER that clear on this path).

## Exact next step

1. Reproduce with the two programs above; dump their C with
   `compile_to_gimple_with_cpp`.
2. Trace the generic-iter dispatch in `_gen_for_iter`
   (`mojo/backend_gimple/emit_loops.py`): find where `_shadowN_<target>` is
   minted (the `_declare_var(force=...)` re-type) and which identifier each
   branch's store and the post-loop consumer resolve to. The documented
   precedent for this mismatch class is the tuple-unpack path at
   emit_loops.py:2545-2553 — "`force` mints a fresh `_shadowN_<name>` C
   identifier and re-points `_c_names` at it, so a `_cname` captured first
   names the OLD variable ... the body read the never-assigned shadow" —
   fixed there by capturing `_cname` AFTER the declaration. The generic-iter
   dispatch needs the same discipline: every branch's store and the consumer
   must resolve the target to ONE identifier.
3. The empty-iterable case additionally needs a decision: CPython's unbound
   semantics (NameError) or a consistent defined value — align the generic
   path with whichever contract it targets (G1's `[]` is neither).
4. Discriminators: G1 and E2 above; re-run the part7-part3 doc's item-3
   measurement programs (its `.tmp`-style suite) to confirm no regression
   from the rebind fix when touching this path.