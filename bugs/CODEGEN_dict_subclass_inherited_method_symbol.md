# CODEGEN: two-level dict subclass — inherited override call names a phantom `Sub_keys`

**Status: open, bisected, mechanism hypothesized (not yet verified by a fixer).**
Found 2026-12-14 while running `test_gimple.py` as existing coverage during the
LAND-rescue task for the nvidia-PTX-emitter branch — that task's doc was
deleted by its own landing commit
(LAND-fix-rescue-gpu-offload-validation-nvidia-ptx-emitter-not-i-2.md deleted;
this failure is pre-existing on master and unrelated to the rescue branch's work).

## What ran

1. `python3 tools/memslot.py --gb 8 --label test-gimple -- python3 test_gimple.py`
   on master (peak 1.6 GB): **499 passed, 1 failed** — the failure is
   `dict_subclass_method_override_wins_over_delegation` (test_gimple.py,
   added by 3dfa6b5ab, the dict-subclass delegation feature). Deterministic:
   reproduced identically on four consecutive runs.
2. A standalone in-process repro (no gcc, ~2 s, peak 0.0 GB) that compiles the
   same program with `gimple_codegen.compile_to_gimple` and checks whether the
   generated C calls a `Sub_keys` symbol that is never declared or defined:

   ```python
   import sys
   sys.path.insert(0, '/Users/mrs/net/chatgpt/claude/work-10964')
   import gimple_codegen
   SRC = '''\
   class Bag(dict):
       def keys(self) -> str:
           return "override"

   class Sub(Bag):
       def __missing__(self, key) -> int:
           return 0

   def main():
       s = Sub()
       s["x"] = 1
       print(s.keys())
       print(s.get("x"))
   '''
   text = gimple_codegen.compile_to_gimple(
       SRC, do_imports=False, filename='sub_keys.mojo')
   import re
   calls = re.findall(r'\bSub_keys\b', text)
   defs = re.findall(r'(?:char \*\s*Sub_keys\s*\(|__GIMPLE[^)]*Sub_keys)', text)
   print(len(calls), len(defs))   # master: 1 0  (bug); 3dfa6b5ab: 3 2 (ok)
   ```

## What was seen

On current master the generated C contains exactly one `Sub_keys` — a CALL —
and no declaration or definition:

```
_t5 = Sub_keys (s);
```

while `Bag_keys` IS declared (`char * Bag_keys (Bag *);`) and defined
(`__GIMPLE char * Bag_keys (Bag * self)`). gcc then fails the program with
`implicit declaration of function 'Sub_keys'` + `assignment to 'char *' from
'int'` — which is what `test_gimple.py` reports (the suite's `gimple` job is
red on master because of this one test).

The call site resolved `s.keys()` on a `Sub` instance — where `keys` is
inherited from `Bag`, which overrides the builtin-`dict` method — to a symbol
named after the RECEIVER's class (`Sub`), and nothing emits it.

## What was expected

Either (a) the call resolves to the DEFINING class's symbol `Bag_keys`, or
(b) `Sub_keys` is emitted as a real (inherited-body/thunk) definition like it
was when the feature landed. Measured at the feature commit 3dfa6b5ab
(2026-09-06): `Sub_keys` occurs 3 times with 2 declarations/definitions —
shape (b); the repro exits 0 there.

## Bisect (done, 2026-12-14)

- **good: 3dfa6b5ab** (2026-09-06, "codegen: dict-subclass inherited
  container-method delegation" — the commit that added both the feature and
  the failing test).
- **bad: c07ef39f6** (2026-12-13, "CODEGEN selfhost gcc locus 1: second
  sibling subclass emits inherited base methods (a20n237 round 3, partial)").
- `git bisect run` over the 8482-revision range with the in-process repro
  above; first bad commit c07ef39f6, its parent good. The bug is present at
  the master tip measured after the bisect (961928883).

## Mechanism (hypothesis — verify before fixing)

c07ef39f6's Fix A added an incompleteness guard to
`gimple_codegen._merge_struct_inheritance`: a base absent from the by-name map
(or whose own merge is incomplete) aborts the graft unmutated and unflagged.
The builtin terminal base `dict` is ALWAYS absent from by_name, and the guard
propagates incompleteness upward (a base that has bases and lacks
`_inheritance_merged` marks the merge incomplete). For `Sub(Bag(dict))`:

1. `Bag(dict)`: base `dict` absent → Bag's graft aborts, Bag stays unflagged.
2. `Sub(Bag)`: Bag has bases and is unflagged → Sub's graft aborts too.

So `Sub`'s merged view never carries `keys`, and whatever pass emitted
inherited method bodies under the subclass name (the pre-regression `Sub_keys`
definition) no longer does. Meanwhile `_lower_method_call`
(`mojo/backend_gimple/emit_methods.py`, ~7455-7462) correctly SKIPS the
builtin-dict delegation for `s.keys()` — `_dict_subclass_defines` walks
Sub → Bag and finds Bag's own `keys` override (that gate is right) — and the
ordinary struct-method dispatch below then names the call from the receiver's
struct (`Sub_keys`) without checking that the DEFINING class is a base.
Same phantom-symbol family `_lmc_super_call`'s `_base_defines_method`
(emit_methods.py ~5882) documents for the `super()` spelling ("symbols
NOTHING defines ... failing the final LINK").

Verify by: probing the merged view at c07ef39f6 (are Bag/Sub StructDefs
missing `keys`?), or reverting ONLY Fix A in the working tree and re-running
the repro (expect the bug to vanish if the hypothesis is right).

## Next step (exact)

1. Verify the mechanism (probe above).
2. Fix, choosing (or combining):
   - **(a)** In `_merge_struct_inheritance`'s incompleteness guard, do NOT
     count a recognized builtin terminal base (`dict`/`bytes`/...) as
     "incomplete" — the documented convention is that "the builtin terminal
     base (`dict`) contributes no method bodies of its own"
     (`_dict_subclass_defines` docstring, `mojo/backend_gimple/emit_calls.py`
     ~20881). A builtin base's absence from by_name is normal, not a partial
     view.
   - **(b)** In the struct-method dispatch of `_lower_method_call`, when the
     receiver's struct does not define the method but a base does, resolve the
     call to the DEFINING class's symbol (walk `_struct_bases` like
     `_lmc_super_call`'s `_base_defines_method`). This kills the whole
     phantom `<Subclass>_<method>` family, not just the dict-subclass case.
3. CONSTRAINT: do not regress c07ef39f6's own pin
   `test_gir_build_gimple_operands.py::test_second_sibling_subclass_emits_inherited_base_methods`
   (6/6) or the sibling-module selfhost-gcc work it landed — the guard exists
   because a poisoned `_inheritance_merged` flag broke those cases; the fix
   must keep "abort unmutated" semantics for genuinely-absent LOCAL bases
   while not letting builtin bases poison the chain upward.

## Tests that prove it fixed

- `python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple.py`:
  500 passed, 0 failed (the named test compiles gcc-clean).
- The standalone repro above exits 0.
- Neighbours still pass: `dict_subclass_container_method_delegation`,
  `bytes_subclass_method_override_wins` (same file), and
  `test_gir_build_gimple_operands.py` (c07ef39f6's pin).

## Done when

`test_gimple.py` is 500/500 on a tree that contains c07ef39f6, and this doc
is deleted in that commit.
