# LinkedList[T]: off-path methods still stubbed; no end-to-end run

Split from the (now fixed) `LinkedList[Int]` local-typed-`int64_t` bug: `var l =
LinkedList[Int](1, 2, 3)`, `l.__iter__()` and `it.__next__()` lower to the
materialized structs and real calls (pin `test_generic_struct_local_linked_list.py`).

## Status

### 2026-12-13 partial fix (`reversed(LinkedList)` iterates backward)

**`for x in reversed(ll)` now iterates backward for Int/Float64/String
(values, sum, iterator-variable loop, empty list all correct); forward
iteration intact.** Four defects, all stash-verified pre-existing:

1. **No dispatch.** `_lower_builtin_reversed` fell through unchanged for
   struct arguments, so the consuming `for` drove `__iter__` and printed
   FORWARD (`1 2 3`). Fix (`emit_calls._lower_builtin_reversed`): a struct
   arm dispatches `__reversed__` through `_struct_method_signatures`,
   preferring `self_owned=False`, gated on a materialized different-struct
   return (the bare `func_return_types` alias points at the wrong overload).
2. **No instantiation.** `__reversed__`'s return annotation
   (`_LinkedListIter[..., forward=False,]`) is a DIRECT mention, never
   enqueued (measured pre-fix: 0 `forward_4_False` in the linked C), so the
   signature erased to `int64_t`. Fix: `elab_intu.
   _eval_direct_annotation_mentions` materializes direct mentions
   (positional via `_struct_bind_args` plus `name=value` overlays by
   declaration position; `_IN_TU_LIST_BASES` skipped like the sibling
   helpers). Gates measured this round: only TOP-LEVEL LEAF mentions are
   rewritten -- rewriting an inner component split test_map into two
   spellings of one instantiation (emit route mangled the raw
   `_ListIterOwned[CopyCounter[NoneType]]` to a typedef-less name; the
   nested shape stays with the `_rewrite_annotations` mangled_raw bridge);
   struct-header mentions stay raw (constraint atoms are matched textually
   by `check_copy_move_synthesis` -- test_drop/test_take).
3. **Brace-init.** `__reversed__`'s body `return {Pointer(to=self)}`
   lowered as a SET literal. Fix (`emit_stmts._gen_stmt_ReturnStmt`):
   return-position brace-init with a declared materialized-struct return
   lowers as the elided constructor call.
4. **Drive-self.** Driving the returned iterator through
   `_LinkedListIter.__iter__` (`return self.copy()`) crashed: `copy()`
   deep-copies pointer fields with no NULL guard and walks `curr._prev`
   past the head. Fix (`emit_loops._gen_for_struct_iter`): a self-iterator
   (or the unresolved-`int64_t`-annotation spelling) with compiled
   `__next__`/`__has_next__` is driven directly. Accepted divergence,
   deliberately not pinned: re-looping one exhausted iterator variable
   continues exhausted instead of copy-restarting (Python semantics; the
   general cure is `copy()`'s pointer handling).

**Observed, not fixed here:** `copy()`'s NULL-guard gap above (general
cure, out of scope); a parallel implementation of this same fix exists on
`origin/work/a20c-1-codegen` (`4d7a35a9d` eager-copy arm, `fdbd89d32`
direct) -- not on master at time of writing; consolidation is the
integrator's call.

**Pin:** `test_linked_list_reversed.py` (suite `linked-list-reversed`,
`tiny`, measured 0.7 GB, `check` bucket). Fails pre-fix (forward output),
passes post-fix. Verification: `compile_stdlib.py` FAILED 0 (610 passed);
`build_stdlib_dylib.py` skip 0; `test_gimple.py` 503 PASS with the same 10
pre-existing failures (fail set identical, stash-baseline diff clean,
incl. `next_on_a_user_struct...` and `flagged_re_compile...` PASS); suite
LinkedList battery 11/12 (`reg-linked-list-hash-equality` hit its inner
300 s memslot timeout under other-lane contention -- direct run prints
`True` in 0.5 s).

**Remaining:** true `Some[Hasher]` monomorphization, Item 2
(`std.format`), the interpreter path, the `pop(0)`/`insert`/`pop(1)`
anomaly, and `copy()`'s NULL guard. `reversed()` leaves Remaining.

### 2026-12-12 partial fix (`check_bounds` emitted at the call site)

**Indexed access is now silent AND actually checked.**
`_get_node_ptr`/`insert` (and List/Span/Array/Deque indexing) call stdlib
`check_bounds` -- generic `@inline` whose body is one
`debug_assert[assert_mode=_AssertMode[cpu_default]]` over
`UInt(index(idx)) < UInt(size)`. Neither the generic instantiation nor
the comptime-conditional mode is elaborated into an importing TU (the
`links_out` gap of `CODEGEN_prelude_sort_is_not_resolved`), so every site
bound to the weak stub printing `check_bounds: unavailable in compiled
mode` (stdout, no newline) and checking nothing -- valid and wild indices
behaved identically. Fix: `emit_calls._lower_check_bounds_call` (value
path) plus its statement-level twin in `emit_stmts._gen_stmt_ExprStmt`
(bare statements never reach `_lower_call` -- measured: that is exactly
the shape in `_get_node_ptr`/`insert`). Arguments are always evaluated;
with the check on, both words cast to `uint64_t` and compared (a negative
index fails, as `UInt(-1)` huge does in Mojo), and the trap block prints
`Assert Error: index X is out of bounds, valid range is 0 to Y` to stderr
and traps, mirroring `_gen_stmt_AssertStmt`. `cpu_default=False` sites
evaluate their arguments and emit nothing. Guard: decline on positive
evidence the name is the program's own (top-level `def check_bounds`,
local/global binding, non-`std.collections` import record or tier-3
home); accept otherwise -- measured: inst TUs carry the import record,
while a stdlib struct body inlined into the client TU carries none in
any table. Side benefit, measured: a direct user call to `check_bounds`
previously could fail the LINK with a duplicate
`_check_bounds_16_cpu_default_4_True` symbol (inst object vs module
object); the intercept keeps that elaboration from happening at all.

**Pin:** `test_linked_list_check_bounds.py` (suite
`linked-list-check-bounds`, `tiny`, measured 0.2 GB, `check` bucket):
`maybe_pop(1)`/`pop(0)`/`insert`/`pop()`/`pop(1)` silent with exact
stdout, direct `check_bounds(1, 3)` silent, `pop(5)` on a 1-element list
traps (SIGTRAP, exact stderr), and a user-defined `check_bounds` still
runs its own body. Verification: the 11 LinkedList suite jobs pass
(`reg-linked-list-hash-equality` timed out once at 300 s under machine
contention -- 96 GB held by other lanes -- and passes solo in 10 s of
work); stdlib FAILED 0 / skip 0; `test_gimple.py` failure set identical
(503 passed, same 10 pre-existing, Counter pin PASS).

**Observed, not fixed here:** `pop(0)` then `insert(1, x)` then `pop(1)`
on `LinkedList[String]` raises `Invalid index for pop` (attribution not
isolated -- the check branch is pure and insert's linking is untouched;
needs its own diagnosis). The erased-Optional empty `maybe_pop()` print
and `reversed(LinkedList)` remain (entries below).

### 2026-12-12 partial fix (`pop`/`maybe_pop` return values)

**`pop()`/`maybe_pop()` (no-arg) now return the popped value for every
element type.** `unsafe_take_pointee` on a struct element lowered to the
pointee's own address in all three arms (`emit_methods`' erased-pointer
guard, `_lmc_pointer_word`, `_lower_pointer_method`) -- "the address IS
the value" -- but take is a move OUT: `pop`/`maybe_pop` do
`var node = nn.unsafe_take_pointee()`, `dealloc(nn)`, then
`return node^._into_value()`, reading freed storage. Measured garbage:
Float64 tail 2.5 printed `5.06e-321` (freed chunk's first word 1024 as
double bits), Int/String tails printed `1024`/`534`. (Not link-mode
specific -- the single-TU C has the identical shape; attribution here
corrects the earlier entries' "in link mode" framing.) Fix: the struct
arm bit-copies the pointee into fresh storage (malloc + memcpy, size via
`_c_sizeof_helper` -- `sizeof` is an invalid GIMPLE operand), as the
scalar arm already loaded a copy. The copy leaks one node allocation per
take (the taken value is consumed by `_into_value`/`deinit` paths that do
not free it in this codegen) -- benign here, noted for honesty.

**Pin:** `test_linked_list_pop_values.py` (suite
`linked-list-pop-values`, `tiny`, measured 0.8 GB, `check` bucket).
Fails pre-fix (garbage above), passes post-fix. Stdlib before/after
counts unchanged (FAILED 0, skip 0 -- measured with the fix; baseline
0/0 was established last round and the pull in between did not move
`test_gimple.py`'s failure set: 503 passed, the same 10 pre-existing
failures, Counter pin still PASS).

**Observed, not fixed here:** the `check_bounds` stub noise on indexed
paths (fixed in the entry above). Empty-list `maybe_pop()` prints the erased
Optional word `0` where real Mojo prints `None` (Optional-of-scalar
erasure drops `has_value`; pre-existing semantics, pinned as-is).
`reversed(LinkedList)` iterates FORWARD: `_lower_builtin_reversed` falls
through unchanged for struct arguments, `__reversed__`'s body
(`return {Pointer(to=self)}`) lowers the struct literal as a set
literal, and the `forward=False` `_LinkedListIter` instantiation is not
materialized. Next round.

### 2026-12-12 partial fix (link-mode iteration `for x in l` works)

**`for x in l` in link mode now iterates `LinkedList[T]` for String,
Float64, Bool, UInt64 and Int (values, empty list, sum, break/continue,
re-iteration all correct).** Four defects, all stash-verified pre-existing:

1. **Routing.** The for-loop dispatch gate in `emit_loops._gen_for_iter`
   keyed on `__has_next__`/`__next__` (or the bare `__iter__`) being in
   `func_return_types`; for a generic container the bare alias is absent --
   only the overload-suffixed symbols exist -- so every loop hit
   `mojo_unsupported_iter` and ran zero times. Fix: the gate also accepts
   the signature table, and `_gen_for_struct_iter` resolves the overloaded
   `__iter__`, preferring the ref overload (`self_owned=False`), confined
   to a different iterator struct whose `__next__`/`__has_next__` is
   compiled.
2. **Return-position generic ctor.** `LinkedList.__iter__`'s body returns
   `_LinkedListIter(self)` (the generic BASE name); the ctor gate resolves
   only materialized names, so the call fell to the weak "unavailable in
   compiled mode" stub, returned NULL, and `__next__` segfaulted on
   `self->curr`. Fix (`emit_calls._lower_call`): resolve the called name
   against the enclosing function's signature-table `ret_type` (the bare
   `func_return_types` alias points at the WRONG overload), trusting only
   a candidate whose composed symbol round-trips to the current function.
   (With a `for` in the program this fired only for String; loop-free
   programs elaborated the body correctly -- measured.)
3. **`-> Self.Element` return erasure.** `_LinkedListIter[T].__next__` is
   annotated `-> Self.Element`; elaboration substitutes type PARAMETERS
   but not comptime MEMBER aliases, so the annotation reached every
   resolver literally and all erased it to `int64_t` -- declaration,
   definition and caller agreed on the wrong word, so it linked, and a
   Float64 list iterated as `1`, `2` for `1.5`, `2.5` (Int/String/Bool
   masked it: word-preserving casts). Fix: resolve `Self.<alias>` (and
   `<own name>.<alias>`) through the struct's `comptime_aliases` at all
   three registration/emission sites (`module_gen` Pass-2b-bis and
   `_gmp_register_method_sigs`, `emit_funcs._gen_struct_method`,
   `elaborate._struct_layout_anns`).
4. **Latent invalid GIMPLE in the no-condition fallback.**
   `_gen_for_struct_iter`'s refusal path emitted `_t = 0;` into a `_Bool`
   temp; GCC's verifier rejects the unconverted `int` constant
   ("non-trivial conversion in 'integer_cst'"). Unreachable for
   gcc-checked TUs until defect 1's widening routed loops whose iterator
   cannot be resolved (e.g. `List[String]`'s in-TU `__eq__`, whose
   `_ListIter` is unmaterialized) into this fallback -- stdlib syntax went
   to 5 unexpected failures and dylib skipped 3 modules. Fix: emit
   `(_Bool)0`. (Materializing `_ListIter` in the inst TU is a separate,
   pre-existing gap; baseline behaviour there was the gate-level refusal,
   which the fixed fallback now reproduces.)

**Pin:** `test_linked_list_iteration.py` (registered as
`linked-list-iteration`, `mem='tiny'`, measured peak 0.5 GB, `check`
bucket) builds one combined program through `driver.compile_program`.
Fails on the clean tree (body never runs), passes with the fix. Stdlib
before/after (stash): `compile_stdlib.py` FAILED 0 (0 unexpected) and
`build_stdlib_dylib.py` skip 0 both ways; `test_gimple.py` failure set
identical (503 passed, 10 pre-existing failures) before/after, including
the pinned user-struct refusal
`next_on_a_user_struct_lowers_and_its_for_loop_says_why_not` (a user
`class Counter` is not in `_intu_prereg_structs`, so its loop still
refuses loudly).

**Remaining:** true `Some[Hasher]` monomorphization, Item 2
(`std.format` reflection stubs), the interpreter path, `reversed()`,
and the defects noted in the entry above.

### 2026-12-12 partial fix (link-mode builds for non-Int element types)

**Link mode (`fire.py build`) now builds `LinkedList[T]` for String,
Float64, Float32, Bool, Int8, UInt64 and Int32 (and Int as before), and the
hashes print the same real-Mojo values the single-TU oracle pins.** Two
defects, both verified pre-existing by rebuilding on the clean tree:

1. **Duplicate `Node[T]` symbols.** A nested struct elaborated in the client
   TU (`Node[String]` inside an in-TU `LinkedList[String]`) had its bodies
   defined there, yet `_register_generic_struct`
   (`mojo/backend_gimple/emit_resolve.py`) unconditionally appended the
   `monomorphize.instantiate` object for the same instance to the link line --
   five `duplicate symbol '_Node_1_T_6_String_*'` errors (inst `.o` vs client
   `.o`). (`Node[Int]` linked only because the two routes spell the type
   argument differently: `T_3_Int` in-TU vs `T_5_Int64` in the object.) Fix:
   the object appends happen only when that call performed the registration
   (`name not in gen.struct_field_types` at entry).
2. **UInt64 `var_decl` conversion.** `maybe_pop` returns
   `Optional[UInt64](...)` through an `int64_t` word temp; the copy
   `uint64_t -> int64_t` was emitted bare because `copy_needs_cast`
   (`mojo/middle/rt_call.py`) reused the call-argument rule ("same width,
   different signedness = same bits"), but a copy IS verified: GCC rejects
   `int64_t_dst = uint64_t_src;` with "non-trivial conversion in 'var_decl'"
   (build died at linked_list.mojo's `deinit_with` line). Fix: every
   scalar-to-scalar copy between different declared spellings takes the
   bit-preserving cast.

**Pin:** `test_linked_list_link_mode_builds.py` (registered as
`linked-list-link-mode-builds`, `mem='tiny'`, measured peak 0.4 GB) builds
one combined program through `driver.compile_program` and checks len+hash
for seven element types. Fails on the clean tree (duplicate symbols /
`var_decl` error), passes with the fix. Stdlib before/after (stash):
`compile_stdlib.py` FAILED 0 (0 unexpected) and `build_stdlib_dylib.py`
skip 0 both ways; `test_gimple.py` failure set identical (485 passed,
11 pre-existing failures) before/after.

**Observed, not fixed here:** the `check_bounds` stub noise and the
erased-Optional empty print (both in the entry above this one, which
also fixes the `maybe_pop` value itself). Iteration (`for x in l`),
also observed broken here for every element type, is fixed in the entry
above those.

**Remaining:** true `Some[Hasher]` monomorphization (custom `HasherType`
still cannot be honoured), Item 2 (`std.format` reflection stubs), the
`check_bounds`/`reversed()` defects above, and the separately-broken
interpreter path (`fire.py run` prints zeros for this program shape).

### 2026-12-12 partial fix (decision B runtime replication landed)

**Decision B is now implemented as a runtime replication, not as true
`Some[Hasher]` monomorphization.** The hasher word in
`runtime/fire_runtime.c` (signatures in `mojo/middle/rt_sigs.py`, declarations
in `runtime/fire_runtime.h`) now replicates Mojo's default
`AHasher[SIMD[.uint64, 4](0)]` bit-for-bit: zero-key seed constants,
`mojo_hasher_update_int` = `_update`, new `mojo_hasher_update_double` /
`mojo_hasher_update_float` (bit pattern, `-0.0` folded to `0.0`), new
`mojo_hasher_update_bytes` = `AHasher.update(span)`, and
`mojo_hasher_finish` = `finish`. Scalar `__hash__(hasher)` lowering in
`mojo/backend_gimple/emit_methods.py` now dispatches by element type:
doubles/floats use the float updates, `char *` receivers fold their bytes
(the `_lower_method_call` degrade block no longer retags a `char *` receiver
to opaque `int64_t`, and `_lower_str_method` gained a `__hash__` arm), and
integer/`_Bool`/`unsigned int` receivers truncate to the element's own width
then zero-extend (verified against real Mojo: `Int8(-1)` hashes as 255).
Variadic float elements now pack through `mojo_list_append_double`
(bit-pattern slots) in `mojo/backend_gimple/emit_calls.py`
(`_lower_varargs_pack`) instead of truncating to `int64_t`, which had turned
`LinkedList[Float64](1.5)` into the lane 1.

**Oracle pin:** `test_linked_list_hash_values.py` (registered in
`tools/suite.py` as `linked-list-hash-values`, `mem='tiny'`, measured peak
0.3 GB) compiles a 10-element-type program through the single-TU path
(`compile_module_to_c` + `gcc -fgimple` + `runtime/fire_runtime.c` + wrapper
`main`) and compares every printed hash against values measured from real
Mojo (`tools/mojo`, Mojo 1.3.0.dev2026110405), converted to the signed
`int64_t` spelling the compiled binary prints. All 20 values plus the two
equality probes match bit-for-bit.

**New finding (pre-existing, not this round's change):** link mode
(`fire.py build`) still cannot build non-`Int` `LinkedList` instantiations.
Verified by stashing this round's changes and rebuilding on the clean tree:
every non-`Int` element type failed identically before and after -- duplicate
`Node_1_T_*` symbols (instantiation `.o` vs module `.o`) for
String/Float64/Float32/Bool/Int8/Int16/UInt8/Int32, and a
`non-trivial conversion in 'var_decl'` error at `linked_list.mojo:362`
(`def deinit_with(`) for UInt64. Only `Int` links. The oracle test therefore
uses the single-TU harness, which exercises the identical codegen arms and
runtime; fixing link-mode instantiation is separate work.

**Remaining:** true `Some[Hasher]` monomorphization (a custom `HasherType`
still cannot be honoured -- the hasher travels as a heap word replicated in
the runtime), Item 2 (`std.format` reflection stubs:
`int64_t._write_self_to()`, `int64_t.params()`, `int64_t.fields()`; needs the
same `Some[Trait]` instantiation for `Some[Writer]`), and the link-mode
failures above (fixed in the entry above this one). The `_lc_hash` int/str arms (`hash(42)` identity,
`mojo_hash_str`) are deliberately unchanged -- that is the Python-model
builtin lane; decision B's scope is hasher-protocol folding only, so bare
`hash(42)` still differs from Mojo.

Verification this round (before = stashed clean tree, after = this tree):
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected) both ways;
`build_stdlib_dylib.py --no-cache` skip count 0 both ways; pins
`test_linked_list_hash_step1.py`, `test_linked_list_hash_equality.py`,
`test_linked_list_link_symbols.py`,
`test_linked_list_struct_element_step4{,b,c}.py` and
`test_generic_struct_local_linked_list.py` (15 pins) pass;
`test_linked_list_hash_values.py` passes (via the suite runner too).
`test_suite.py` still reports its pre-existing disabled-marker reds
(unrelated to this round; the new test is recognised by the estate check).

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

### Item 1 (`LinkedList.__hash__(hasher)`): decision B landed as runtime replication (2026-12-12), monomorphization remainder open

Master's `mojo/backend_gimple/emit_methods.py` lowers a scalar
`.__hash__(hasher)` through the hasher-word runtime entry points. Reading A
(the FNV-1a `mojo_hasher_update_int` interim) is gone: the hasher word now
replicates Mojo's default `AHasher[SIMD[.uint64, 4](0)]` bit-for-bit, and
`test_linked_list_hash_values.py` pins compiled `LinkedList` hashes against
real-Mojo measurements for ten element types. What remains of B is true
`Some[Hasher]` monomorphization: a custom `HasherType` cannot yet be
honoured, because the hasher travels as a heap word whose behaviour is
replicated in the runtime rather than dispatched on the concrete hasher
type. See the 2026-12-12 entry at the top of Status.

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
