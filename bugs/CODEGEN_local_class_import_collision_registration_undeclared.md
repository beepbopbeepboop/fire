# CODEGEN: a local class whose name collides with an imported module's class registers a bare, undeclared method symbol

Found 2026-12-22 while verifying edge shapes for the cross-module
imported-float-param-evidence fix (that bug's method facet, fixed 2026-12-22
and its doc deleted with the fix; this shape fails IDENTICALLY with and
without that fix — verified by reverse-applying the fix patch and
re-running, so it is pre-existing on master, not a facet of that bug).

## Measured (2026-12-22, fresh process, single case; reference GIMPLE backend)

`xdefn.py`:

```python
class A:
    def m(self, a, b):
        return a + b

class B:
    @classmethod
    def cm(cls, a, b):
        return a + b
```

caller (`compile_two_files` from `test_gir_spread_static_literal_args.py`,
gcc `-fgimple`):

```python
class A:
    def m(self, a, b):
        return a + b

from xdefn import B

def main():
    o = A()
    print(o.m(1.5, 2.5))
    b = B()
    print(b.cm(0.5, 0.5))
main()
```

CPython: `4.0` / `1.0`, exit 0. Compiled: gcc rejects the generated C:

```
error: 'A_m' undeclared (first use in this function)
  ... in function '__mojo_register_classes_xdefn_use'
  ... in function '_mojo_classattr_read'
```

Reproduced 3/3 in fresh processes, one case each.

**Process-state sensitive**: the same shape COMPILES when run after another
compile of the same module earlier in the same process (a prior compile's
registered struct/import state changes the outcome — measured: a preceding
local-only compile made the colliding shape pass). The repro MUST be a fresh
process with the single case.

Narrower triggers measured (same fresh-process discipline):

- The local method never has to be CALLED: local `class A` + `from xdefn
  import B` + only `b.cm(...)` → same gcc error.
- No name collision (xdefn defines only `B`) → compiles.
- Local class only, no import → compiles.

## What the generated C shows (two symbol vocabularies for one class)

Dumped from `compile_to_gimple` for the shape above (1864 lines):

- The local struct's cname IS rename-aware on the collision: the typedef is
  `xdefn_use_A`, the definition emits `double xdefn_use_A_m (xdefn_use_A *
  self, double a, double b)`, and the call site calls `xdefn_use_A_m (o,
  1.5, 2.5)` — all correct.
- The class-registration ctor still composes the BARE symbol:
  `mojo_class_register(65LL, 0, "A");` then
  `mojo_class_setattr(65LL, "m", (int64_t)(intptr_t)A_m);` — `A_m` is
  declared nowhere → the gcc error. (The imported `B`'s row is correct:
  `mojo_class_setattr(66LL, "cm", ... xdefn_B_cm)`.)
- `_mojo_classattr_read` carries BOTH vocabularies for method `m`:
  `tag == 2118912843 → xdefn_use_A_m` (rename-aware, from one emitter) and
  `tag == 65 → A_m` (bare, from the registration-side emitter). So two
  emitters write the local class's method pointer through different symbol
  composers, and only the bare one is wrong here.
- Side facet to check while in there: tag 65 is the LOCAL A's tag in this
  TU, while in a no-collision compile of the importer tag 65 was the
  IMPORTED module's A — whether the tags themselves can collide across the
  two registrations is unmeasured.

## Expected

CPython runs this shape fine (the local `A` and `xdefn.A` are distinct
classes; the caller imports only `B`). The compiled path must emit ONE
consistent symbol vocabulary: the registration ctor / classattr reader must
compose the same rename-aware method symbol (`_struct_method_csym` over the
renamed cname → `xdefn_use_A_m` here) that the definition and call sites use.

## Cause (read, not yet measured)

`_struct_method_qualifier` (mojo/middle/funcs_shared.py:3860) checks the
imported case first ("an imported name is by definition not locally
defined") — here the bare name `A` is BOTH locally defined and present in
the imported module's statements, and the collision machinery
(`_struct_qualified_cnames`, per that docstring "a same-bare-name collision
loser's") renames the local struct's cname to `xdefn_use_A`. The
definition/call-site path reads the renamed cname; the emitter of the
`mojo_class_register`/`mojo_class_setattr` rows and the bare `tag == 65`
line of `_mojo_classattr_read` appears to compose `<Struct>_<method>` from
the ORIGINAL name without the rename. Which emitter writes those rows is
the first thing to measure.

## Next step

1. Find the emitter of the `mojo_class_setattr(<tag>, "m", <fnptr>)` rows
   and the bare-tag line of `_mojo_classattr_read` (search
   `mojo_class_setattr` and `mojo_class_register` under
   `mojo/backend_gimple/`), and trace which symbol composer it uses for the
   method pointer; make it read the same rename-aware `_struct_method_csym`
   vocabulary `_gen_struct_method`'s definition and `_emit_call` use.
2. Repro harness: fresh process, single case, `compile_two_files` (the shape
   is process-state sensitive — see Measured). Compare stdout AND exit code
   against CPython.
3. Check the tag facet (local A vs imported A tags in one dispatch table).
4. Regression test: the shape as a two-file program next to
   `XMOD_PROGRAMS` in `test_gir_spread_static_literal_args.py` (or a new
   `test_*` file registered per the estate rules); it must match CPython.

## Done when

The shape above compiles and prints CPython's `4.0` / `1.0` under the named
test from step 4, and this doc's deletion happens in that same commit (with
`python3 tools/dangling_doc_refs.py --ratchet`).