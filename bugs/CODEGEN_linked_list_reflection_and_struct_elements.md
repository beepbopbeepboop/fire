# LinkedList[T]: off-path methods still stubbed; no end-to-end run

Split from the (now fixed) `LinkedList[Int]` local-typed-`int64_t` bug: `var l =
LinkedList[Int](1, 2, 3)`, `l.__iter__()` and `it.__next__()` lower to the
materialized structs and real calls (pin `test_generic_struct_local_linked_list.py`).

## Status

### 2026-12-12 partial fix (decision B recorded; Item 3 e2e landed)

**Decision on Item 1: B.** The user delegated the call ("I trust you, you
got the wheel", 2026-12-12): monomorphize `Some[Hasher]` to the concrete
hasher type (real `AHasher`) rather than keeping reading A. A is NOT
removed this round -- the `mojo_hasher_update_int` FNV-1a arm stays as the
interim lowering, so compiled hash VALUES still differ from Mojo's AHash
and no test may compare them with real Mojo output. B's implementation
(the 2026-11-01 plan below) is unchanged and still owed, together with
Item 2 (`Some[Writer]` needs the same `Some[Trait]` instantiation).

**Item 3 (e2e) is done.** Three defects blocked any compiled run; all
fixed this round (uncommitted at time of writing, master `ab8dfb538`):

1. `Node.__init__` infinite recursion -> SIGBUS (exit 138). Root cause:
   `Self._PointerType()` / `Self._NodePointer()` -- zero-arg calls of
   erased `Optional[Pointer[...]]` comptime aliases -- were rewritten by
   `elab_intu.py` to the mangled pointee name, becoming constructions
   (`_alloc_Node` + recursive `Node.__init__`). Fix: erased-pointer alias
   calls become `0`, the NULL word of the collapsed `Pointee *`
   representation (a `None` literal would lower to the boxed-None word,
   which every `ptr != 0` test reads as present). Same pattern verified
   clean in `IntervalTree.__init__` (`_root` = NULL, no recursion).
2. `Pointer(to=addr[].value)` answered the honest NULL from the generic
   `to=` arm, so `append`'s `unsafe_write` wrote through address 0.
   `emit_calls.py` now lowers `Pointer(to=recv.field)` to `&recv->field`.
3. Assignments through ref accessors (`addr[].next() = x`) fell through
   the whole `AssignStmt` chain: RHS lowered, store dropped, links left
   at calloc zeros. `emit_stmts.py` stores to the referenced field;
   `module_gen.py` records `ref_field` on the method candidate at
   registration (the parser strips `ref[...]` from `ret_ann`; a
   `return_origin` + single `return self.<field>` body is the recoverable
   shape).
4. `elements^.consume_elements(init_elt)` stubbed to a silent 0 (the
   variadic receiver collapses to `MojoList *`, so dispatch found no
   `VariadicList` method): the variadic ctor built EMPTY lists.
   `emit_methods.py` lowers it as its own body shape -- counted loop,
   `mojo_list_get_*` by the handler's element ctype, call to the lifted
   closure with its env; declines to the old path for other shapes.

Measured e2e (`fire.py build`, link mode, both probes): `1 2 3`, len 3,
`hash(a)==hash(b)` True, `hash(a)==hash(c)` False, nonzero hash (same
value via variadic and manual-append paths, under interim A). Pins:
15/15 in `test_generic_struct_local_linked_list.py` (3 new: Node-init
NULL/no-recursion, append link stores + `&->value`, variadic init
consumes elements); `test_linked_list_hash_step1.py`,
`test_linked_list_link_symbols.py`, struct-element step4 a/b/c pass.

Verification (before = stashed master, after = this round, same
commands): `compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected) both
ways; `build_stdlib_dylib.py --no-cache` skip lines 0 both ways (the
suite's `stdlib-dylib` job itself is disabled under
`bugs/gate-stdlib-dylib.md`, hence the direct runs).

**Remaining:** Item 1 B and Item 2 (below) -- one shared
`Some[Trait]`-instantiation program; `AHasher[key: U256]`
materialization with its SIMD value parameter is still unmeasured, and
the 3 `write_to` reflection stubs remain. Separately, the INTERPRETER
path is wrong-but-exit-0 (`fire.py run` on the manual probe prints
`0 0 0`, len 0, hash 0): `myinterpreter.py` lane, not codegen; recorded
here because it masquerades as the same symptom.

### 2026-12-09 verdict on master (7c1eb3a24)

Rescued from the dead branch `work/bug-codegen-linked-list-reflection-and-s-4444`
(its worktree was `work-3707`). The branch's root-cause commits `f219e1d80`
(struct-valued element gate, multi-line `where` alias regex) and `5fe8da2d6`
(bracketless comptime alias, foreign alias mentions) are NOT on master as
commits, but master already behaves that way: each pin in
`test_generic_struct_local_linked_list.py` passes on master, including
`test_struct_valued_element_refused_by_gate_fixed`,
`test_iterowned_alias_where_clause_matched` and
`test_foreign_alias_mention_resolved`. Re-applying the branch's two commits on
top of master conflicts with master's own versions of the same code and would
add nothing, so they were not cherry-picked.

The one pin that FAILED on master,
`test_owning_iter_is_real_and_names_the_owned_iterator`, failed on its
`__GIMPLE` tag, not on codegen: the owning `__iter__` and the owned `__next__`
are top-level functions, which are emitted untagged by design
(`gen._emitting_plain_func`, `emit_funcs.py` `_sig_kw`). Their bodies are real
(`_alloc__LinkedListIterOwned_1_T_3_Int ()`, no `stubbed`). The test now finds
the definitions by signature with the tag optional (`_fn_definition`). Pinned
state: 12/12 pin functions pass on master.

The dead branch also carries unrelated commits that must NOT be rebased in:
`845493afa` and `91fc56ef4` (generator files), `bc4eb8d42` (removes a
str-encode bug doc), `c1ed9c170` (parser
bracket-default EOF) and `f4a4c7d15` (memcap phys_footprint). They belong to
other lanes.

### Item 1 (`LinkedList.__hash__(hasher)`): landed on master, decision B (2026-12-12), B not yet implemented

Master's `mojo/backend_gimple/emit_methods.py` (~2516) lowers a scalar
`.__hash__(hasher)` to `mojo_hasher_update_int(hasher, value)`, a fixed C hash
state. That is reading A below. The 2026-11-01 guide said A is a semantic
shortcut that must not be taken without explicit sign-off, and it is not
recorded as signed off. The `__hash__() stubbed` line is gone from the probe.

**Decision (2026-12-12): B** -- monomorphize `Some[Hasher]` to the concrete
argument type, so `Int.__hash__(hasher)` calls the real `AHasher` `update`.
Until B lands, A remains the interim lowering: the hash values differ
from Mojo's, so no test may compare them with real Mojo output. See the
2026-12-12 entry above.

### Item 2 (`std.format` reflection): open, feature-sized

The probe's remaining stubs (`_t7 = _t5; /* int64_t._write_self_to() stubbed */`,
`int64_t.params() stubbed`, `int64_t.fields() stubbed`) are all in the
`write_to`/`write_repr_to` path, which `main` does not reach. They need the
`std.format` builder over `TypeNames[T]()` (`FormatStruct(...).params(...)`,
`fields`, `_write_self_to`). `Some[Writer]` erases to the same word, so this
needs the same `Some[Trait]` instantiation as decision B. Plan it after the
decision; do not start it before.

### Item 3 (end-to-end run): DONE 2026-12-12

Built and ran in link mode (`fire.py build`): correct iteration,
`hash(a)==hash(b)` True, `hash(a)==hash(c)` False, nonzero hash. The
`stdlib-syntax` `U` count (0 before and after) and the `stdlib-dylib`
skip count (0 before and after) were compared this round; see the
2026-12-12 entry above.

## Earlier status (2026-11-01, branch history)

- f219e1d80: struct-valued elements (`LinkedList[CopyCounter]`) pass the ctor
  gate (`elab_intu._positional_bracket_ctor_args`), and the parametrized-alias
  regex skips a multi-line `where` clause.
- 5fe8da2d6: the owning `__iter__` (`var self`) and the owned iterator are real
  code: bracketless `comptime IteratorOwnedType: Iterator where ... = ...` is
  evaluated, bare `Self.<alias>` mentions are rewritten, and
  `LinkedList[Self.T]._NodePointer()` is resolved by
  `_eval_foreign_alias_mentions`.
- The doc was deleted in e7b177a4b on the claim the bug was fixed, and restored
  in bc4eb8d42 because the Remaining list was still open.

## Planning guide (2026-11-01): item 1 design

### Measurements

- Probe (the pin's SRC, `build_stdlib_dylib.compile_module_to_c`,
  `linkable=False`) emitted `_t11 = _t9; /* int64_t.__hash__() stubbed */`.
  That stub is gone on master (see Item 1 above).
- Stdlib source: `std/collections/linked_list.mojo:798-809`,
  `def __hash__(self, mut hasher: Some[Hasher]) where conforms_to(Self.ElementType, Hashable)`.
  `trait Hasher` is in `std/hashlib/hasher.mojo`.
- `Some[...]` parameters are NOT monomorphized: `emit_methods.py` documents that
  `mut writer: Some[Writer]` erases to the same `int64_t` word as a scalar
  receiver; `emit_resolve.py` (~3375) mangles but does not instantiate the
  `Some[def[T:Writer]...]` spelling.

### Plan under B (exact files and order)

1. `mojo/middle/` (`exprtypes.py`, `types.py`): give `Some[Trait]` parameters a
   concrete type when the call site supplies one; keep the erased word only when
   no concrete type is known (report, do not guess).
2. `mojo/backend_gimple/emit_methods.py`: scalar `__hash__` with one argument
   lowers to `<hasher>.update(<self>)` on the monomorphized hasher struct; the
   no-argument PythonObject box arm is untouched. Replace the A arm (~2516) in
   the same commit.
3. `mojo/backend_gimple/emit_resolve.py` (~3375): resolve the hasher's `update`
   through the normal method table, not a name match.
4. Tests (new file `test_linked_list_hash.py`, next to the pin):
   - `hash(LinkedList[Int](1,2,3))` compiles to a call of the monomorphized
     `update`, not `mojo_hasher_update_int`;
   - the hash value is stable within a run and differs for different elements
     (run the compiled binary, not only grep);
   - `test_repro_path_has_no_stub` keeps passing.
5. Item 2 reuses step 1 for `Some[Writer]`; plan it after B lands.

### Next step

Decision B is recorded (2026-12-12). Next: measure step 1's open question --
whether `AHasher[key: U256]` (SIMD value parameter) materializes through
the existing generic-instantiation path when a `Some[Hasher]` argument is
given the concrete type -- then steps 1-4. Item 2 reuses step 1 for
`Some[Writer]`.
