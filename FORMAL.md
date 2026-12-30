# FORMAL: making the formal backend a first-class target

**Status: programme, not a bug.** No single defect is closed by this document and
none should be filed as one. It exists because the goal — *one runtime, two code
generators, one proof* — spans `formal/`, `mojo/`, `runtime/` and the proof
library, and because the honest state of that goal is currently spread across five
bug documents that each know one piece of it. Per-phase evidence belongs in that
phase's commit and, where a phase produces a standing fact, in the `bugs/FORMAL_*`
documents this one defers to. What lives *here* is the thesis, the measured current
state, the decisions taken, and the order. **Recent (2026-11-02):** the semantic model and arm64 proof generator were strengthened (frame canonicalization via split-form lemmas in `lib/ProofLib.lean`, interprocedural call following, struct/array/list improvements), and many previously expected-failing cases now pass and were removed from `test_formal.py`'s `EXPECTED_FAILURES` (calls, loops/CFG, recursion, division/multi-arg, lists/strings/structs among them); `wide_recv` remains a known gap.

Read with: `doc/ABI.md` (the boundary contract this must not contradict),
`FORMAL_known_limits` (the audited codegen residue),
`FORMAL_arm64_known_proof_gaps` (the proof census),
`CODEGEN_bootstrap_resource_blowup` (the upstream cause of the
self-host divergence), and `bugs/OPEN_WORK.md` A1 (the x86-64 `call_rel32`,
which [3] needs). **§11 is the operating contract** — the five agents, their
exclusive write sets, the isolation rules, the interface-request mechanism and
the merge order all live here now; `FORMAL-PARALLEL.md` is folded in and
deleted.

**Citations.** Line numbers were verified against **`7604105`**; §2.2, §7 and
§11 were re-measured against **`21a82d6`** + the sqlite work on 2026-09-28, and
§2.2's figures are corrected there. The tree
moves — `a5b8ceb` landed the same day this was written and shifted
`formal/model.py` and `formal/arm64_codegen.py` under an in-progress read — so
each citation names the function or construct first and the line second. A line
number that disagrees is stale, not wrong; the name is the claim.

---

## 1. The thesis

`fire.py` has two machine-code backends. The gimple backend emits C, links
`runtime/fire_runtime.c` (1538 KB) plus the other runtime translation units, and
hands the result to a system linker. The formal backend emits Mach-O or ELF
itself, links **libSystem, and — since phase 2 landed — the per-architecture
runtime dylib when and only when the image names something in it**, and carries
a Lean model of the machine it emitted.

They are treated as two languages with two runtimes. They should be **one language
with one runtime, and a proof about it.** Concretely:

- The system-module surface — everything `ast_rewriter.py` and the dispatch arms in
  `mojo/backend_gimple/emit_{methods,exprs}.py` currently hardcode — should be
  *the runtime*, called identically from both backends, rather than a
  target-specific reimplementation of it in each.
- The runtime should be **provable in the same sense the compiled code is**. A
  runtime function is a `.o`/`.dylib` with a proof attached; the caller's proof
  consumes the callee's contract. That is what "combined with the other proof bits,
  the total proof works" means concretely.
- **The runtime is written in Mojo, not C.** Mojo is a C superset, so this is
  possible; and writing it in Mojo is strictly better than shipping C, because the
  runtime's own source then passes through the same frontend as everything else. A
  bug fixed on the formal path is then a bug fixed on both. C is retained only
  where bootstrapping requires it.

The bug-reduction property is the point, not a side effect. Today a formal refusal
is a fact about a *separate* implementation, so fixing it teaches us nothing about
gimple. Under this programme they are the same code and the proof is about both.

---

## 2. What exists today

### 2.1 The call machinery is real

The formal codegen already lowers a call to an external symbol, emits a `BL` to a
`__TEXT,__stubs` slot, patches the GOT, and writes an import table (LC_DYLD_CHAINED_FIXUPS):

| what | where |
|---|---|
| `emit_extern_bl` — the placeholder `BL` | `formal/arm64.py:638` |
| `resolve_extern` — stub patching against a target map | `formal/arm64.py:720` |
| `LIBSYSTEM_PATH`, the one hardcoded load command | `formal/macho_linker.py:92` |
| stubs + GOT + chained imports; ordinal 1 libSystem, `dylibs[k]` → `k+2` | `build_macho_executable_extern`, `formal/macho_linker.py` (imports at `_chained_fixups_info`) |
| `load_dylib_manifests` — a dylib's export spellings rewrite the caller's callee mangling | `formal/build.py:3507` |

`test_formal_dylib.py` covers cross-dylib calls end to end (it builds a
two-module pair, calls across, and checks the answer), so **"you can already
handle a function with a function call in it; it is just wiring" is correct
about the call half.** Its case count is not published here on purpose: a tally
is a claim about a run, and this document's job is to be a claim about the tree.
`python3 tools/suite.py --list` has the current figure.

### 2.2 A minority of the runtime surface is word-shaped

**Re-measured 2026-11-12; the census below is the live one.** This section's
figures have moved repeatedly and the move is always the same direction: the
runtime has grown. `formal.model`'s
`runtime_abi()` is the authority and it reads **every** header in `runtime/`,
not just `fire_runtime.h`:

| | count | note |
|---|---|---|
| entry points across **14** headers | **1343** | `fire_runtime.h` 1222, `fire_sqlite3.h` 22, `fire_ncurses.h` 18, `fire_python.h` 15, `fire_async_runtime.h` 19, `fire_ssl.h` 13, `fire_coro.h` 12, `fire_cuda.h` 6, `fire_metal.h` 6, `fire_zlib.h` 6, `fire_alloc_census.h` 4, `fire_coro_ctx.h` 3, `fire_compiler_rt.h` 1; `fire_wd.h` scans to **zero** |
| **word in, word out** | **664** | every parameter and the return value is one 64-bit word |
| not word-shaped | **679** | a box crosses the boundary — in an argument, in the return, or both |
So **664 of 1343 (49.4%)** is the reachable-surface ceiling. The previous revision of this section published 418 of 920 (45.4%), and before that 402 of 863 (46.6%) and 389 of 455 (77%) — the word *share* has been stable across recent censuses. Three headers have been added since (`fire_coro.h`, `fire_metal.h`, `fire_cuda.h`), `fire_runtime.h` alone grew by 115 entry points, and `fire_coro.h` going from zero to 7 is why the header count was 13 rather than 12; `fire_compiler_rt.h` makes it 14.

**Every figure in that table is read out of the document by
`test_formal_doc_truth.py`, in both directions**, because a census published in
prose is a census with two copies. That test is also what found the two errors
this paragraph used to carry, below.

**The word/box split is over parameters AND return, and never was only the
return.** The old table split by return type alone, which is why it read
389/101; `mojo_list_get_int(MojoList *, int64_t) -> int64_t` returns a single
word and is in neither column, because the box is in the *parameter*. Phase 2's
table filters both, and `runtime_abi()`'s per-entry `word` flag is that filter —
`word: True` means every type crossing the boundary is one word, so an entry
with a word return and a boxed argument is `word: False`.

`runtime/fire_sqlite3.c` — 22 functions, header and source in exact 1:1
agreement:

- **20 of 22 are pure word-in/word-out** (`runtime/fire_sqlite3.h`, measured via
  `runtime_abi` and `runtime_abi_entry`). The word flag is about SHAPE, and a
  `void *` is one 64-bit slot in either direction, so the four entry points that
  RETURN one — `mojo_sqlite3_open`, `mojo_sqlite3_prepare`, `mojo_sqlite3_query`
  and `mojo_sqlite3_query_dict` — are word-shaped. This section said 16 of 22
  until 2026-12-01 because it counted those returns as exceptions; that was a
  rule about READABILITY (the caller is handed an address and the header does
  not say what is behind it), and readability is the `void *`-PARAMETER gap §6
  phase 2 accounts for, not a different answer about the shape. What a pointer
  return cannot do is give the caller the bytes behind it, and that refusal is
  separate and still fires where the callee does not declare them.
  `mojo_sqlite3_query_dict` is the sharpest case: its `void *` return is one
  slot, but the `MojoList *` behind it holds boxed `MojoDict *` values, each
  stored as the `int64_t` bit-pattern of its pointer
  (`runtime/fire_sqlite3.c:156-157`) — which is exactly why the RETURN is
  word-shaped and READING it is a separate refusal.
  - **The two exceptions are named here, not counted**, because a count a reader
  cannot act on is a number and a list is a census. Both are a `double`, and in
  the two positions a `double` can occupy:
  - **A `double` ARGUMENT** — `mojo_sqlite3_bind_double`.
  - **A `double` RETURN** — `mojo_sqlite3_column_double`.
  A `double` is one 64-bit slot but is not a WORD: every value on this path is
  an integer, so a callee that writes a `double` to the return register hands
  back a bit pattern that reads as an unrelated integer (the float arm of
  `_box_why` quotes the measurement: `2.5` returned `2`). That is why these two
  are `word: False` while a `void *` is not.
  `mojo_sqlite3_close` is **not** an exception, for the same one-sentence
  reason: it takes the handle as a `void *` argument and returns `void`, and a
  `void *` PARAMETER is one word — an address the program hands back to the
  library that made it, never interpreting it.

So **564 of 1161 (48.6%)** is the reachable-surface ceiling. The previous
revision of this section published 418 of 920 (45.4%), and before that 402 of
863 (46.6%) and 389 of 455 (77%) — the word *share* has been stable across recent censuses. Three headers have been added
since (`fire_coro.h`, `fire_metal.h`, `fire_cuda.h`), `fire_runtime.h` alone
grew by 115 entry points, and `fire_coro.h` going from zero to 7 is why the header
count is 13 rather than 12.

**Every figure in that table is read out of the document by
`test_formal_doc_truth.py`, in both directions**, because a census published in
prose is a census with two copies. That test is also what found the two errors
this paragraph used to carry, below.

`runtime/fire_python.c` — 15 functions, **12 of them word-shaped**, with CPython
behind `#if USE_PYTHON` whose default is **0** (`runtime/fire_python.c:7`). At
the default the file compiles to 15 stubs with no `<Python.h>` include at all.
This section called all 15 word-shaped, which was never measured and is false;
it then corrected to 6 by counting a `void *` RETURN as non-word, which is the
readability rule again rather than the shape. The three non-word entries are the
`double` pair — `mojo_python_from_double` (a `double` argument) and
`mojo_python_to_double` (a `double` return) — plus `mojo_python_call_func`,
whose four fixed words are followed by a variadic `...` the model cannot count.
The eight that return `void *` are one slot and are word-shaped. The consequence
is the same as §6 phase 0's: this surface is `gimple`-only in practice whatever
the header's arity suggests.

### 2.3 A runtime dylib already exists — and the formal path now links it

`runtime_dylib()` (`build_stdlib_dylib.py`) builds exactly the artifact this
programme needs: a `-dynamiclib` exporting the `mojo_*` namespace, with an
`@rpath` install name, **per architecture** (`-arch arm64` / `-arch x86_64`,
`build_stdlib_dylib.py::_arch_flags`, verified back with `lipo -archs`).

This section used to end "it is used today only by the gimple path, and the
formal linker simply is not told about it", and that was true when it was
written. It is not true now: phase 1 and phase 2 have both landed, the formal
link line carries this library **when and only when the image names an entry
point of it**, and the measurement is in §6's phase-2 paragraph.

### 2.4 The export table can already be read — and the formal linker reads the DYLIB'S

`collect_runtime_exports_h` (`reflect.py`) scans a runtime header for exported
functions, and `build_stdlib_dylib.py` already uses it to populate the stdlib
dylib's reflection table. That was the scanner phase 1 needed and needed no new
parsing.

What phase 1 actually built is one step better than this section's proposal,
and it is worth stating because the proposal would have been wrong: the
formal-side provider registry is **the dylib's own export trie**, read out of
the finished image, and *not* a second copy of what the headers declare. The two
differ in both directions on this tree, so a map built from the headers would
have passed every "the call works" check and still offered a client a name the
library does not define. `test_formal_runtime_link.py` asserts both directions.

### 2.5 The refusal is no longer half shape-aware — it is fully shape-aware

`gimple_runtime_refusal` (`formal/model.py`) is a single function shared by
both backends — deliberately, so the two architectures cannot drift in their
refusals — and it used to special-case `GIMPLE_LIST_PREFIX` with the correct
reason: those take a `MojoList *`, a heap box the gimple runtime owns, "while a
list on a formal path is a frame blob whose first word IS its count".

**That constant is gone**, and its docstring says why in the present tense: "a
hand-kept list of prefixes is a list that rots". The diagnosis is now made per
type by `_box_why` from `runtime_abi()`'s own `boxes` field, so it covers all
696 entry points rather than the 40-odd names one prefix happened to cover.
`is_gimple_runtime_builtin` still answers "is this name the gimple runtime's",
but the question that now gates a call is `gimple_runtime_callable`, and it asks
the two questions phase 2 named: is every type crossing the boundary one word,
and is the symbol on the link line.

---

## 3. What does not exist

### 3.1 The proof side: three of the four stubs below are CLOSED, and the fourth is named

At an extern call site, **as of round 1 of §11.1 (2026-09-28)**:

| what | where | what it asserted then | what it asserts now |
|---|---|---|---|
| the call step | `_gen_extern_test`, `formal/arm64_proof_gen.py` | `theorem extern_<sym>_step : True := by trivial` — the trivial proposition | a real obligation: `arm64_step <pre> <code> = some ({<pre> with x30 := …, pc := …} : Arm64State)`, discharged by the file's own per-instruction step lemma at the concrete pre-call state |
| the post-call state | `formal/arm64_proof_gen.py` | **fabricated** as `{pre with pc := bl+4}`, under the name `…_post_extern`, which read as though the model had followed the call | **still fabricated, and named for it**: `…_post_extern_given_callee_returns`, whose docstring states the premise — the callee is outside the image, so the model cannot execute it |
| `DylibExport.Semantics` | `lib/ProofLib.lean` | `∀ o, o ∈ [] → True` — vacuously true of *any* export in *any* image, because `formal/arm64_proof_gen.py::dylib_observables` was `[]` | **split into `Total` and `Functional`**, and the observable list is `[id]`, the minimum that makes the clause bite: two runs to the same result agree on the result word |
| `dylib_export_contract_stub` | `lib/Refine.lean` | `by sorry`, invoked with `obs := fun n => n` — the contract claimed every export is the **identity function** | **deleted**; replaced by an `export_result_spec` obligation plus a proved `dylib_export_contract_of_spec`. The false claim was measured before removal: `export_result dylib_image triple 7 = 21`, a shape the stub could not have distinguished from `7` |

**The root cause is mechanical and it is STILL the one open item**: `lib/ProofLib.lean`
gives `BL` a bare `x30`/pc transfer with no callee, and a dylib/libc branch target
is a stub address *outside the image*, so `arm64_go_exit` returns `none` and the
model halts. **To make a call provable, the machine model needs call and return
semantics: a call frame, a callee entry, and return-to-`x30`.** What the four
rows above changed is that the *consequences* are now either discharged or named,
which is what makes the remaining cause visible rather than buried under three
stubs that read like proofs. A named premise is a thing phase 4 can discharge; a
`True` is not.

The x86-64 side is coarser and **has not moved**: it emits **no run tests at all**
for any program with externs (`formal/x86_64_proof_gen.py::_run_tests_section`'s
`externs` guard, which explains that the model has no memory for a `__TEXT,__stubs`
trampoline), and both its end-to-end theorem (`…_compiles_correctly`) and its
AST⟷bytes theorem `_compile_correct` (`_compile_correct_section`) are still
unconditional `sorry`. Its `none` branch used to be `True` and is now `False`,
which is not a proof but is at least no longer a hole shaped like one.

`formal/x86_64_proof_gen.py:26-31` says this itself: *"A `sorry` in Lean makes the
theorem ACCEPTED, so a `sorry` here is a claim of trust, not a proof."* The project
already knows. The programme is to stop needing the claim.

**Consequence for sequencing.** `generate_dylib_proof`
(`formal/arm64_proof_gen.py`) genuinely produces real content — the code memory
function, per-instruction decode lemmas, per-instruction step and step-result
lemmas, and two cardinality theorems — and it typechecks. Its per-export
*semantic* theorems now rest on `total_of_halts` (proved for an acyclic,
call-free export) and on a spec obligation, rather than on the stubs above; the
named `sorry` that remains for a **looping** export is a recorded open item
(`OPUS.md` §4.1), not a stub. Building the runtime before the model has call
semantics would still produce exactly that artifact, one level up — which is why
phase 3 is the gate it is.

### 3.2 The ABI is not unified, and today is incompatible

| | layout | storage |
|---|---|---|
| gimple `MojoList` (`runtime/fire_runtime.h`) | `{ int64_t *data; int64_t len; int64_t cap; }` | **heap**, two-level indirection, resizable |
| formal list (`formal/model.py`, `BLOB_HEADER_BYTES = 8`) | `[count:i64][elem0][elem1]…` | **frame blob**, contiguous, the address is a stack address |

Word 0 is a data pointer on one side and a count on the other.
`formal/model.py::_box_why` names this precisely: reading offset 0 of a
`MojoList *` "would be a plausible-looking wrong number rather than a crash."

The formal model also has **no allocator at all**. Blobs are frame-resident and
bounded: arm64 against a scratch region (`_SCRATCH = ARM64_CONTAINER_BUDGET =
131072`, declared in `formal/model.py` and read by
`formal/arm64_codegen.py`; over-capacity raises in `_blob_cap`'s callers) and
x86-64 against `_BLOB_BYTES = X86_64_CONTAINER_BUDGET = 16384` the same way.
So the **679** non-word entry points of §2.2 are not merely unwired — they have
no representation.

### 3.3 The gimple premise — ESTABLISHED by phase 0, with one latent failure left

The premise is that sqlite works from gimple and formal should match. **It did
not when this section was written, and the reason it did not is fixed.** What
this section found, and the state of each finding:

- ~~**No build rule compiles `runtime/fire_sqlite3.c`.**~~ **CLOSED.** The four
  optional units — `fire_sqlite3.c`, `fire_zlib.c`, `fire_ssl.c`,
  `fire_ncurses.c` — are declared in `build_config._OPTIONAL_RUNTIME_UNITS`
  and compiled **on demand**, so a program that names one of their symbols gets
  it. `tools/suite.py`'s `sqliteruntime` job runs `test_sqlite3_runtime.py`,
  which builds, links **and runs** `test_sqlite3*.mojo` on both pipelines, so
  this is a gate step and not a script.
- ~~**No driver builds `test_sqlite3*.mojo`, and `rg sqlite tools/suite.py
  Makefile` returns nothing.**~~ **CLOSED**, by that same job.
- **`fire_python.c` is deliberately still not compiled**, and the asymmetry is
  the decision rather than an omission: its whole surface is `#if USE_PYTHON 0`
  stubs, so linking it would convert a loud link error into a silent NULL. Its
  header is not `#include`d either, so the failure stays loud.
- **The unconditional `#include`s are still there.** `mojo/backend_gimple/
  module_gen.py` `#include`s `fire_sqlite3.h`, `fire_zlib.h`, `fire_ssl.h` and
  `fire_ncurses.h` into every generated translation unit, and
  `gimple_codegen.py::_KNOWN_SIGS` carries the sqlite signatures. So the
  declarations are visible in every translation unit while the definitions are
  in a build path only when something names them. That is a **latent** link
  failure rather than a live one, and what keeps it latent is phase 0's second
  half: a link audit that fails when a program calls a declared-but-undefined
  runtime symbol. The audit is the load-bearing part; the `#include` is a
  cosmetic leftover.
- ~~**`test_sqlite3_min_proof.lean` proves nothing.**~~ **WITHDRAWN as
  unanswerable, not as false.** Every `*_proof.lean` is a gitignored build
  artifact (`.gitignore`), rewritten by any formal build, so a claim about its
  contents is a claim about a file that does not exist in the tree. The finding
  lives in `test_sqlite3_runtime.py` instead, which is a file that does.

### 3.4 ~~The provider notion is a hardcoded 19-name set~~ — FIXED, with a caveat

`_is_libsystem` was a 19-element literal set: a *name* guess rather than a check of
anything, and the audit using it ran only on the dylib path. Both halves are
closed — the provider is now a real `dlsym` probe of the C library
(`formal/build.py::_is_libsystem`), and the executable path is audited too
(`formal/build.py`'s `_unaccounted_report`, pinned by
`test_formal_link_accounting.py`).

**The caveat, and it is the reason this is not simply struck.** The audit can
only say *nothing on this link line defines these names*; it cannot say **why**.
`info` carries `external_syms` and nothing recording a construct the codegen
failed to lower, so no code in the backend can distinguish a dangling emitted
call from a bare reference with no call site behind it. The message says so
rather than guessing. Distinguishing them is a real, small piece of work and it
is not in §11.2's five.

**A second caveat, and it is a live one: the audit's "provided" set grew by 478
names when the runtime dylib came onto a formal link line.** That is a lot of
new green, and a lot of names nobody has audited one at a time.
`test_formal_runtime_link.py` holds the line from the other side — the map must
be the dylib's own export trie rather than the headers, and the audit must still
fire on a name outside it — but "the audit is still strict" and "every one of
those 478 was checked by a human" are different claims and only the first is
true.

---

## 4. Decisions taken

1. **Phase 0 first.** Make gimple's sqlite real, and measure it. Everything after
   is compared against it.
2. **ABI: option (c) now, converging on (a).** Keep `doc/ABI.md`'s documented ABI
   (`List → MojoList *` and friends) exactly as it is, and write the runtime against
   an abstract container interface so each target picks its own layout. This does
   **not** fork the road; see §5.
3. **A dynamic allocator is written in Mojo against a slab, and carries its own
   proof.** A bump allocator over a region is provable without libc `malloc`:
   allocation returns a pointer inside the region, no two live allocations overlap,
   exhaustion is detectable. That is a tractable Lean target, and it is what lets
   the formal target's containers become genuinely heap-backed, which is what makes
   the documented ABI true on both sides.
4. **The runtime is written in Mojo.** C is retained only for bootstrapping.
5. **There is deliberately no logical-shift operator on this target, and `>>`
   is arithmetic even on a signed value.** `formal/model.py`'s
   `shift_signedness` reads the LEFT operand alone, because the right operand of
   a shift is a COUNT and how far to move says nothing about what to move in —
   `common_type`'s signed-wins rule is right for `/` and `%`, where the operands
   genuinely combine, and wrong here. A program that wants zeros shifted in says
   so with an unsigned type. Pinned by `test_formal_run.py`'s
   `ushift_u64_by_typed_int_amount`, `ushift_u64_by_typed_u64_amount`,
   `ushift_u64_by_literal_amount`, `ushift_u64_by_variable_amount` and
   `signed_shift_by_unsigned_amount_stays_arithmetic` - **spelled out in full
   rather than abbreviated after the first**, because
   `test_formal_doc_truth.py` checks each of these names in both directions and
   `…_typed_u64_amount` is not a name anything can grep.

   **Do not add `>>>`.** It is not a way to spell this, and the reason is
   measured rather than remembered: `fire_compiler.py`'s `_PREC` has `<<` and
   `>>` and no `>>>`, and **CPython 3.14.7 rejects it too** — checked through
   `ast.parse`, through `exec`, and through `eval` of a string built at run time
   (`op = ">>" + ">"`), so it is the grammar and not the shell. Adding it would
   make this compiler accept a program its own oracle refuses. The bug doc that
   worked this out is deleted with its fix; this line is what is left of it,
   because "add the missing operator" is exactly the fix a future reader will
   propose.

6. **`with EXPR as TARGET:` is the context-manager PROTOCOL, and a value that is
   not enterable is REFUSED rather than bound.** `formal/build.py`'s
   `_rewrite_with_statements` lowers every `with` to `__enter__` (which produces
   the name the body sees) plus `__exit__` in a `finally`, and
   `formal/model.py`'s `struct_is_context_manager` says which values can be: a
   FRAMED struct declaring both dunders, whose receiver is the frame's address —
   which is the by-reference receiver, so no part of the value model moves. Every
   other `with` is refused by name, which is what CPython does with a value that
   has no `__enter__`. Pinned by `test_formal_run.py`'s
   `with_on_a_word_is_the_context_manager_protocol_or_a_refusal` and
   `with_enter_binds_the_alias_before_the_body` - the first for the refusal, the
   second for the half that must still work, since a decision that refused
   everything would pass a check that only looked for a refusal.

   **The lowering this replaced bound the name to the expression's value and ran
   the body, and that is a wrong-but-exit-0 answer with nothing on the link line
   to catch it**: `with tempfile.TemporaryDirectory() as d:` printed every right
   answer and left the tree behind, and `with closing(7) as v:` printed `v=7`
   where CPython raises `AttributeError`. Both emitters' `_emit_with` docstrings
   said so at the time, which is how it stayed true for so long.

   **Do not add a `with` lowering to a backend.** One implementation, in the pass
   that owns statement rewriting; a `WithStmt` reaching an emitter is an internal
   invariant and is refused as one.

7. **A `finally`'s fall-through copy is emitted even when an exit edge inside the
   body already flushed it.** The old rule read "the frame was flushed, so the
   end of the block is unreachable" and dropped the copy, which is true only of an
   unconditional `return`. A conditional `return`, and a `continue`/`break` in a
   loop, are different paths through the same block and are still reachable —
   measured on both machines: `try: if n > 0: return 1 … finally: print()`
   printed nothing at all when `n` was 0. `formal/arm64_codegen.py`'s
   `_emit_try` and its x86-64 twin, pinned on both architectures by
   `test_formal_run.py`'s `with_exit_runs_on_an_early_return` (the conditional
   `return`) and `with_exit_runs_on_a_continue_inside_a_loop` (the back edge) -
   two shapes, because the defect was that both were being treated as the
   unconditional one.

   **Do not restore the suppression to save bytes.** The copy is dead code in the
   unconditional case, and dead code costs bytes; the suppression costs a cleanup
   that does not run, which is the failure this project refuses everywhere else.

---

## 5. The ABI arc: (c) is a phase of (a), not an alternative to it

This is stated separately because it is the load-bearing consequence of decision 3.

Under (c) alone, the formal target's containers stay frame blobs and the 679
box-crossing entry points of §2.2 stay gimple-only, permanently. That is a real
ceiling, and it is why (c) cannot be the destination.

A slab allocator removes the ceiling. Once the formal target has a *proved* bump
allocator, its `MojoList` can be a real pointer into a region rather than a stack
blob; `doc/ABI.md`'s `List → MojoList *` becomes literally true on both backends;
and the 679 become callable **incrementally, one entry point at a time, each with
its own proof** — rather than in one change to the value model that would disturb
a proof library which is currently **hole-free**: zero `sorry`, zero `axiom` and
zero vacuous declarations across all five `lib/` modules, measured by
`test_formal_admitted.py`'s `LIBRARY_TRUST` and asserted in both directions.

This paragraph used to say "34 of 40 clean", which was a figure with no
instrument behind it in this tree and no way for a reader to check it. The
load-bearing property is not a ratio — it is that the library admits nothing —
and that one is a test.

So the sequence is: **(c) for the word surface → proved slab allocator → heap-backed
formal containers → (a) reached without a big bang.** The cost of (c) is bounded,
because (c) is where the work has to start anyway.

**One honest constraint on decision 3.** A bump allocator with no reclamation is the
tractable proved target; free is much harder than bump. An arena without
reclamation means long-running loops exhaust it, which is a real constraint on what
the formal runtime may do and belongs in a contract rather than in a discovery. A
per-size-class free list is the obvious next step and is proportionally harder.

---

## 6. Phases

Dependency-ordered. **Phase 3 gates 4, 5 and 6; nothing after it is worth building
before it.** Each phase's exit criterion is checkable and each names the trust it
removes.

### Phase 0 — make gimple's sqlite real — **LANDED**

Add `fire_sqlite3.c` to the runtime build. Add a registered suite entry that builds
**and runs** `test_sqlite3.mojo`. Decide the other four translation units: compile
them, or stop `#include`ing their headers unconditionally — a declaration with no
definition is a latent link failure either way. **The decision, as it stands:**
the optional units are rows of `build_config`'s registry (`_OPTIONAL_RUNTIME_UNITS`,
read through `optional_unit_names()`, which answers `sqlite3`, `zlib`, `ssl`,
`ncurses` and `metal`) and are compiled on demand;
`fire_python.c` is deliberately NOT, because its whole surface is
`#if USE_PYTHON 0` stubs and linking it would convert a loud link error into a
silent NULL. Its header was never `#include`d either, so the failure stays loud.

`test_sqlite3_min_proof.lean` **cannot** be annotated, which the original version
of this phase assumed: every `*_proof.lean` is a gitignored build artifact
(`.gitignore:64`), untracked, rewritten by any formal build. Editing it is
possible and pointless — the next `fire.py build --formal` clobbers it. The
finding therefore lives here and in `test_sqlite3_runtime.py`, not in the file
whose name was the problem.

Add a **link audit** that fails when a program calls a declared-but-undefined
runtime symbol. This is the test that would have caught §3.3, and it stops it
recurring as the runtime grows.

*Exit:* `test_sqlite3.mojo` builds, links, runs, and produces the expected rows.
**Met** — `tools/suite.py`'s `sqliteruntime` job runs
`test_sqlite3_runtime.py`, which builds, links and runs `test_sqlite3*.mojo` on
both pipelines, and the link audit is `test_formal_link_accounting.py`.
*Removes:* a live gimple link defect. No proof content.

### Phase 1 — per-arch runtime dylibs and a real provider registry — **LANDED**

`runtime_dylib()` already produces the artifact; add `-arch arm64` / `-arch x86_64`
to it. ~~**No build rule in the tree has an `-arch` flag today**~~ — **this was
the state when the phase was written and it is false now**: `build_stdlib_dylib.
py` builds per-architecture runtime dylibs (`arch_flags`, `normalize_arch`,
verified back with `lipo -archs`) and the sweep runs both, so both are built. The
formal linker reads the dylib's *actual* export table (its export trie, §2.4) in
place of `_is_libsystem`'s 19 names, and the bind audit covers the **executable**
path as well as the dylib path.

*Exit:* a formal image links a clang-built runtime dylib and dyld resolves every
name in its bind stream; the executable path is audited. **Met** —
`test_formal_runtime_link.py` reads the finished image's dependencies back with
`otool -L` and runs it, on both architectures.
*Removes:* the hardcoded provider guess, and a real class of silent link failures.

### Phase 2 — lift the `mojo_*` refusal, shaped by ABI — **LANDED**

`is_gimple_runtime_builtin` (`formal/model.py`) used to refuse any callee whose
name starts with `mojo_` (`GIMPLE_RUNTIME_PREFIX`), raised at the call site in
both `formal/arm64_codegen.py` and `formal/x86_64_codegen.py`. The
refusal text is already correct about *why* it is currently right and wrong only in
being prefix-based.

Replace it with: **callable iff every parameter type and the return type in
`fire_runtime.h` are word-shaped, and the symbol is on the link line.** One table,
generated from the header by the existing scanner, so it cannot drift from the
runtime — a second hand-kept list would be exactly the rot phase 2 exists to
remove. This is a generalisation of the `GIMPLE_LIST_PREFIX` special case that
used to exist, not a new idea.

*Exit:* the word-only surface is callable from formal; the box surface is still
refused, and the refusal now names the *type* mismatch rather than a prefix.
**Met** — `formal/model.py::gimple_runtime_callable` is the rule whole,
`runtime_abi()` is the table (and it reads *every* header, not only
`fire_runtime.h`), and `test_formal_runtime_link.py` measures the result:

| | arm64 | x86_64 |
|---|---|---|
| word-shaped entry points (`runtime_abi`) | 664 | 664 |
| …of which the runtime dylib actually **exports** | 564 | 565 |
| …reachable with no heap handle the formal path cannot obtain | **482** | **482** |

So the honest statement of the surface is **482 word-shaped calls are callable
from a formal image today**, not the "0" this document published when the phase
was written, and not the 664 of §2.2. The two gaps between the
664 of the row above and 482 are
both deliberate and both named:

- **82 of the 564** the library exports take a `void *` parameter the
  frame-resident value model cannot obtain — a `MojoList *` or `MojoDict *` that
  only the heap could have produced. (One of them,
  `KGEN_CompilerRT_GetArgV`, takes the address of a two-word frame and is
  callable; the count is by signature.) That is phase 6's work, not a bug.
- **100 of the 664** the dylib does not export at all, because
  `runtime_dylib` links `runtime_units(arch, None)` — the core runtime, the
  coroutine runtime and the async scheduler — and not the OPTIONAL units
  (sqlite 20, ncurses 18, ssl 13, zlib 6, metal 5, cuda 5 of their word-shaped
  headers' entry points, which the gimple path links on demand), nor the twelve
  word-shaped `mojo_python_*` entry points, whose `fire_python.c` is
  deliberately never linked. Those are header counts, not `.c` counts: the
  optional `.c` units hold more functions than the word-shaped subset of each
  header. So `mojo_strlen` is exported and
  `mojo_sqlite3_step` is not, and both are word-shaped.

**The `void *` RETURN is a word, and that is what moved this table on
2026-12-10.** `_ctype_is_word` used to admit `char *` and refuse `void *` in
return position — the ceiling-3 shape of the runtime-library landing, whose own
argument was that a returned address the caller may read is not a value this
path can give — which is why an earlier revision of this table counted the four
`void *`-returning sqlite3 entry points — `mojo_sqlite3_open`, `_prepare`,
`_query`, `_query_dict` — as box-shaped. They are one 64-bit slot in either
direction and §2.2 has said so since 2026-12-01; the model now agrees, and the
value model classifies such a return as `OPAQUE_HANDLE_KIND`
(`formal/model/cfg.py`): a bare address that can be held, compared against
NULL, used as a condition, and handed back to the library that made it, but
never treated as text or a container. That is measured, not asserted: a
program that does `var db = mojo_sqlite3_open(":memory:")`, tests `db != 0`,
hands it back to `mojo_sqlite3_close` — builds, links and runs on both architectures
(`test_formal_runtime_link.py`), and the previous refusal's own
argument — that `void *mojo_sqlite3_query` and `void *mojo_sqlite3_open` are the
same declaration type — is the reason the admission is paired with the
handle KIND rather than with a per-name list.

The two architectures agree exactly, which is the property phase 2 was for.

**The twenty-two this table gained since it was first published are named, not
counted**, because a count that moves is a row nobody can check and an export
nobody reaches is a promise the runtime makes and the link line does not keep.
All twenty-two are declared in `runtime/fire_runtime.h`, defined in
`runtime/fire_runtime.c`, word-shaped, and **none of them takes a `void *`** —
so each one landed in all three rows at once, which is why the deltas are the
same 22 and not three different numbers:

| entry point | signature | landed |
|---|---|---|
| `mojo_cstr_cmp_word` | `int mojo_cstr_cmp_word(char *s, int64_t w)` | word-shaped, exported, reachable |
| `mojo_dict_kind_byte` | `char mojo_dict_kind_byte(int64_t dict_kind)` | ″ |
| `mojo_dict_slot_repr` | `char *mojo_dict_slot_repr(int64_t v, int64_t kind)` | ″ |
| `mojo_id` | `int64_t mojo_id(int64_t x)` | ″ |
| `mojo_is_registered_bytes` | `int mojo_is_registered_bytes(int64_t addr)` | ″ |
| `mojo_repr_slot_kind` | `char *mojo_repr_slot_kind(char kind, int64_t v)` | ″ |
| `mojo_str_count_from` | `int64_t mojo_str_count_from(char *s, char *sub, int64_t start, int64_t stop)` | ″ |
| `mojo_str_endswith_from` | `int mojo_str_endswith_from(char *s, char *suffix, int64_t start, int64_t stop)` | ″ |
| `mojo_str_register` | `void mojo_str_register(char *s)` | ″ |
| `mojo_str_rfind_from` | `int64_t mojo_str_rfind_from(char *s, char *needle, int64_t start, int64_t stop)` | ″ |
| `mojo_str_startswith_from` | `int mojo_str_startswith_from(char *s, char *prefix, int64_t start, int64_t stop)` | ″ |
| `mojo_struct_tag_register` | `void mojo_struct_tag_register(int64_t tag)` | ″ |
| `mojo_word_eq` | `int mojo_word_eq(int64_t a, int64_t b)` | ″ |
| `int_normpath` | `int64_t int_normpath(int64_t marker, int64_t path)` | ″ |
| `mojo_word_slice` | `int64_t mojo_word_slice(int64_t w, int64_t start, int64_t stop)` | ″ |
| `mojo_str_startswith_word` | `int mojo_str_startswith_word(char *s, int64_t p)` | ″ |
| `mojo_str_endswith_word` | `int mojo_str_endswith_word(char *s, int64_t p)` | ″ |
| `mojo_box_word` | `int64_t mojo_box_word(int64_t v)` | ″ |
| `mojo_truthy_word` | `int mojo_truthy_word(int64_t w)` | ″ |
| `int_samefile` | `int int_samefile(char *a, char *b)` | ″ |
| `mojo_make_int_base` | `int64_t mojo_make_int_base(char *s, int64_t base)` | ″ |
| `int_relpath` | `char *int_relpath(char *path, char *start)` | ″ |

**The `40` gap did not move, and the `56` moved to `65`, and both are facts
rather than coincidences**: the eleven above added no `void *` parameter, so
none of them joined the heap-handle set, and all eleven are in
`fire_runtime.c`, which the dylib links on every path — so the *unexported*
remainder moved from 56 of a larger total (263 → 274) to 65. Part 4's eleven
(`mojo_list_slice_step` and the `mojo_pyobject_*` box primitives, measured
2026-10-22) were declared and defined the same way but were, at that
measurement, **not in the runtime dylib's curated export manifest** —
`test_formal_runtime_link.py` reads the dylib's real export table, and its
word-shaped exported count was 218 then — so the nine word-shaped ones of the
eleven sat in the *unexported* remainder alone (56 → 65), not in the exported
or reachable rows. Measured 2026-10-23 (part 6, family S): the manifest has
since absorbed all eleven (all eleven are on the export table; the nine
word-shaped ones return the unexported remainder to 56), and
`mojo_str_first_codepoint` — the family-S `Codepoint.ord` helper, word-shaped
like the eleven — added 1 to the word and exported rows at once (283 → 284,
218 → 228, 178 → 188; the 40 heap-handle set still gains nothing). A reader
who checks the arithmetic (`297 − 241 = 56`, `241 − 201 = 40`) is checking the
two claims this table makes about WHY the surface stops where it does, not
just the numbers.

Re-censused 2026-10-24 (after the `mojo-reference2` merge added
`int_normpath` to `fire_runtime.h`): the header row above is the live
`runtime_abi()` census, read off the headers on every run (285 then; 297
since the 2026-10-27 gate fixups), while the exported/reachable rows are
`runtime_abi() ∩ the dylib's export table`, and they move only when the
dylib is rebuilt and `test_formal_runtime_link.py` re-measures them —
re-measured 2026-10-28: 241 / 201 (228 / 188 at the 2026-10-23 measurement,
and the 56 / 40 gaps did not move), re-measured 2026-11-13: 375 / 328 —
the rows had sat at 369 / 323 in the meantime while the header census grew to
433, so the rebuilt dylib exports six word-shaped entry points more than the
rows said and five more are reachable; the unexported gap is 56 as at every
measurement since 2026-10-23 (now the five optional units' 50 names plus the
six word-shaped `mojo_python_*` the dylib never links), and the heap-handle
set grew 40 → 47.

Re-measured again 2026-12-01, on the same rebuilt dylib: **501 / 427 / 370**.
The word census is 501 because `void *` returns are one slot (§2.2), the export
table carries 427 of them, and 57 of those take a `void *` PARAMETER the frame
cannot obtain, which leaves 370 reachable. The unexported gap is now 74: the
five optional units' 62 names (sqlite 20, ncurses 18, ssl 13, zlib 6, metal 5)
plus the twelve word-shaped `mojo_python_*` the dylib never links.

Re-measured 2026-12-10, after the model admitted the `void *` RETURN (see the
paragraph above the table) and the lazy-range family landed on master:
**575 / 496 / 426**. The header census grew 501 →
575 (the runtime gained entry points, `void *`-returning ones stopped being
counted as box-shaped, `heap_malloc` — the formal backend's own allocator,
declared with a leading `__attribute__` the scanner used to drop — is scanned
now, and the seven lazy-range declarations added six word-shaped entry
points); the export table carries 496 of them; and 70 take a
`void *` PARAMETER the frame cannot obtain, which leaves 426 reachable. The
unexported gap is 80: the six optional units' 67 word-shaped names (sqlite 20,
ncurses 18, ssl 13, zlib 6, metal 5, cuda 5) plus the twelve word-shaped
`mojo_python_*` the dylib never links.

Re-measured 2026-12-12, for the `gate-formal-doc-truth` census repair:
**584 / 505 / 434** (identically on both architectures, per
`test_formal_runtime_link.py`'s report lines). The header census grew
575 → 584 word-shaped (11 word-shaped declarations added in the core
runtime, 2 removed from it — see the 1054 → 1080 rung in
`test_runtime_header_scan.py`); the export table carries 505 of them; and
71 take a `void *` PARAMETER the frame cannot obtain, which leaves 434
reachable. The unexported gap is unchanged at 80: the same six optional
units' 67 plus the twelve word-shaped `mojo_python_*`. `--fix` wrote the
word row from the header scan; the exported/reachable rows are read from
the built dylib, as before.

Re-measured 2026-12-13, for the `gate-rthdrscan`/`gate-formal-doc-truth`
census repair (one drift episode, two jobs):
**599 / 520 / 444** (identically on both architectures, per
`test_formal_runtime_link.py`'s report lines). The header census grew
584 -> 599 word-shaped (21 declarations added to `fire_runtime.h`, none
removed -- fifteen in the core runtime, five of them taking a `void *`
parameter (`mojo_register_module_global`, `mojo_register_struct_alloc`,
`mojo_struct_set_data_field`, `mojo_dc_construct_words` and
`mojo_register_dc_construct`); see the 1080 -> 1101 rung in
`test_runtime_header_scan.py`); the export table carries 520 of them; and
76 take a `void *` PARAMETER the frame cannot obtain, which leaves 444
reachable. The unexported gap is unchanged at 80: the same six optional
units' 67 plus the twelve word-shaped `mojo_python_*`. `--fix` wrote the
word row from the header scan; the exported/reachable rows are read from
the built dylib, as before.

Re-measured 2026-12-26, for the `formal-runtime-link` census repair:
**645 / 564 / 482**
(identically on both architectures, per `test_formal_runtime_link.py`'s
report lines). The word row had already reached 643, but the export rows
had been left at 522 / 444: the dylib exports 565 of the 645 word-shaped
entry points, 82 of those take a `void *` PARAMETER the frame cannot
obtain, and 482 are reachable. The unexported gap is 80, the same six
optional units' 67 plus the twelve word-shaped `mojo_python_*`; the
`void *`-handle set moved 76 -> 82. The eleven exports the dylib carries
outside `runtime_abi()` that `test_formal_runtime_link.py` did not yet
classify are internal-only and are listed with their classes there:
the five `_thread` lock and three `_contextvars` bound-method targets,
the runtime-internal `mojo_exc_class_name` helper, and the two dead
a20n427 sig-registry helpers superseded by
`mojo_bound_method_is_vararg` / `_has_sig` + `mojo_bound_method_call_kw`.
*Removes:* `gimple_runtime_refusal`'s over-broad claim. No proof content yet —
and that last clause is the honest boundary: a call that *builds, links and
runs* is not a call a *proof* can yet follow, which is phase 3.

### Phase 3 — the proof model: call and return semantics. **THE GATE** — **PARTIAL: the three consequences are closed, the cause is not**

Extend `arm64_step`'s `BL` (`lib/ProofLib.lean`) with a call frame, a
callee entry, and return-to-`x30`. **This is the part that is still open.**
`arm64_step`'s `BL` arm is still a bare transfer — `{ s with x30 := …, pc := … }`
— and the consequence is still visible in the generated file as the named
premise `…_post_extern_given_callee_returns`.

**The x86-64 half of this phase is DONE and this paragraph used to say it was
not.** `call_rel32` is wired: `x86_step_call_rel32` in `lib/X86.lean` is named by
`_FORMS` and reached through the successor expression and the literal-address
substitution in `formal/x86_64_endtoend_test.py`, `lib/X86.lean` grew the
call/return pairing section (`x86_call_post`, `x86_ret_post`, `x86_at_target`
and the stack round-trip theorem), and `bugs/OPEN_WORK.md` A1 records it as
wired with `call_rel32` named as a missing lemma by **0 of 45** examples. What
A1 still asks for is a verification run, and A1 also records that its own
mechanism claim was stale — the trio lives in `x86_64_endtoend_test.py`, not in
the generator — which is the correction §11.2's [1] entry carries.

Then, in this order — **all three are DONE**, and §3.1's table is the
before/after:

1. ~~Replace `theorem extern_<sym>_step : True := by trivial` with a real
   obligation.~~ **DONE** — a real `arm64_step` equality, discharged by the
   file's own per-instruction step lemma.
2. ~~Give `DylibExport.Semantics` a non-vacuous definition, with real
   observables rather than the hardcoded `[]`.~~ **DONE** — split into `Total`
   and `Functional`; `dylib_observables` is `[id]`.
3. ~~Either prove `dylib_export_contract_stub` or **delete it**.~~ **DELETED**,
   replaced by `export_result_spec` plus a proved
   `dylib_export_contract_of_spec`.

*Exit:* a dylib export has a semantics that is not vacuously true, and a caller can
discharge an obligation against it. **Met** for the dylib half. **Not met** for
a call out of the image: that is what the call frame is for, and a caller can
currently discharge its obligation only against the premise the generated file
names.
*Removes:* the two `sorry`s that were in `lib/ProofLib.lean` and the one that was
in `lib/Refine.lean`; and the vacuous extern step theorem. All three `lib/` holes
are gone — `lib/` now has zero `sorry`, zero `axiom` and zero vacuous
declarations, which is the standing fact §5 now rests on.

### Phase 4 — per-export contracts

With phase 3 done, a runtime object is provable. Emit one contract per export from
the header plus a spec, and have the caller's proof consume it. This is where "a
`.o` with a proof with it" stops being a name.

*Exit:* a runtime dylib proof contains no `sorry` **including the ones in `lib/`**,
and a caller proves its obligation against a real contract.

### Phase 5 — the Mojo runtime, in Mojo, bootstrapped separately

Order matters: the **gimple** Mojo runtime first, since it can compile the existing
C runtime and so cannot regress. Then the formal runtime, once phase 3 gives it
call semantics.

*Exit:* the gimple path runs on a Mojo-written runtime with no behavioural
regression; the formal path links the same source through the same ABI.

### Phase 6 — the proved slab allocator

Written in Mojo, proved in Lean: allocation returns a pointer within the region, no
two live allocations overlap, exhaustion is detectable. Per §5 this is what converts
option (c) into a route to option (a).

*Exit:* the formal target has a proved heap, and `doc/ABI.md`'s `List → MojoList *`
is true on both backends.

### Phase 7 — frontend breadth

Containers, floats (the model is int-only; floats truncate toward zero on emit,
`formal/type_vocab.py:166`), generics / Stage 5 monomorphization, `try`/`except`,
classes. This is where the formal sweep's codegen families shrink, and it is last
because each of these compounds with the above rather than preceding it.

---

## 7. The trust inventory

What a proof currently rests on, so that removing an item is visible. The project
has **no Lean `axiom` and no `opaque`** anywhere; everything is assumed in the
`sorry` sense, which is the harder habit to see.

**That sentence is about the SOURCE TEXT, and a theorem's transitive closure is a
different question.** `native_decide` and `bv_decide` close a goal by compiling
and running a decision procedure rather than by producing a term the kernel
checks, so every theorem proved with one depends on a GENERATED AXIOM and
`#print axioms` reports it — which `OPUS.md` §1 already says about a generated
theorem.  **What that axiom is called is the one thing this paragraph got wrong
twice.**  It said `Lean.ofReduceBool`, and on the pinned toolchain
(`leanprover/lean4:v4.32.2`) `ofReduceBool` is DEPRECATED — "in-kernel native
reduction is deprecated; assert native evaluations with axioms instead" — and
each USE of a reflection tactic elaborates to a fresh axiom named after the
declaration that used it: `'work_step_mov._native.native_decide.ax_1_1'`, with
`_1_7` counting reflection uses in the whole MODULE.  A census that grepped for
`ofReduceBool` would therefore have called a library that reaches an axiom at
every one of its sites clean.  The instrument that matches what Lean prints is
`formal/lean.py::GENERATED_AXIOM_RE`, and the measurement is
`test_formal_axioms.py`.

There are no `axiom` declarations and no `sorry` in any of the five `lib/`
modules, and 688 proof sites go through one of those two tactics — 751 before
2026-10-04, and the 749 this section published until then was an UNDER-count
of its own scanner (`lean_code_regions` read an identifier's apostrophe as a
character literal, blanked 97 real declaration headers as prose, and so missed
two sites).  Both halves are counted by `test_formal_admitted.py`
(`LIBRARY_TRUST`, a hard 0 for the first two and a ceiling for the third,
because that number is a debt being paid down in a file several branches edit).
Neither tactic can prove a FALSE
statement — it evaluates and answers — so this is row 10 below about where the
trust SITS, not about whether it holds, and
`test_formal_admitted.py` carries the replacement plan and what is left of it, as
`REPLACEABLE_THEOREMS` (0) and `NATIVE_DECIDE_ALLOWED` (the named exceptions).

**And the axiom is NOT `Lean.ofReduceBool`, which is what this section used to
say.**  Lean 4.32.2 gives each use its own axiom, named after the declaration and
the tactic — `t32s_t8s._native.bv_decide.ax_1_5` — and a `#print axioms` census over
all 375 theorems in `lib/` reports `Lean.ofReduceBool` for **none** of them
(`AXIOM_CLOSURE`, measured 2026-10-04).  So the number the SITE census cannot give
is now measured: of 375 theorems, **53 reach a decide axiom and 304 are
kernel-checked**, the 751 sites belong to those 53, five theorems name a decide
tactic in their own text and reach no axiom at all, and thirteen reach one through
another theorem and name none.  A reader grepping a proof's axiom list for
`Lean.ofReduceBool` finds nothing and concludes the proof is kernel-checked, which
is how a wrong name becomes a wrong conclusion.

| # | where | what is trusted |
|---|---|---|
| 1 | ~~`lib/ProofLib.lean` `in_image_stub`~~ | **CLOSED 2026-09-28** (round 1, §11.1). Was: a dylib export is in the image. Now a decidable `in_image_decide` check, and the caller discharges it as a hypothesis. `lib/ProofLib.lean` carries no `sorry` at all |
| 2 | ~~`lib/ProofLib.lean` `semantics_stub`~~ | **CLOSED 2026-09-28** (round 1). Was: an export has a semantics, vacuously. Now `DylibExport.Semantics` is split into `Total` and `Functional`, and the observable list is `[id]` rather than `[]` |
| 3 | ~~`lib/Refine.lean` `dylib_export_contract_stub`~~ | **CLOSED 2026-09-28** (round 1) — **DELETED, not proved.** Was: an export computes its observable, with the contract claiming every export is the *identity function*. Replaced by an `export_result_spec` obligation plus a proved `dylib_export_contract_of_spec` |
| 4 | `formal/x86_64_proof_gen.py::_compile_correct_section` | the AST compiles to the emitted bytes (x86-64) — still `sorry`. Its `none` branch used to be `True` and is now `False` |
| 5 | `formal/x86_64_proof_gen.py`'s `…_compiles_correctly` | the x86-64 end-to-end theorem — still `sorry` |
| 6 | ~~`formal/arm64_proof_gen.py::_gen_extern_test`'s `extern_<sym>_step`~~ | **CLOSED.** Was: every extern call step, as `True := by trivial`. Now a real `arm64_step` equality discharged by the file's own per-instruction step lemma. **What is still trusted is the premise it cannot remove**: `…_post_extern_given_callee_returns` continues from `{pre with pc := bl+4}` because the callee is outside the image — a NAMED hypothesis, which is phase 3's remaining item rather than a hole |
| 7 | `formal/arm64_proof_gen.py`'s `CFG_LEAF_SITES` | every CFG leaf that admits — **seventeen named sites**, each stamping its name into the generated Lean (the walk/`runs` terminal and value-flow leaves, the range-loop and loop-contract closers, the trap stop, and the no-contract loop back edge). Owned by `CODEGEN_arm64_cmp_flags_and_loop_signedness`. Named rather than counted by line number because this row and the trust audit's table had already disagreed about how many there were (seven here, eight there), and `cfg_leaf_census` / `no_admission_fallback` turn "which of them admits" into a measurement |
| 8 | FORMAL.md §7a | **the ADMITTED HOST CONTRACTS**: one `sorry` per `@admitted(...)` in a `formal/hostmods/` module, counted by the same census as every other hole, named per file by a `trust:` line, and classified by `tools/formal_sweep.py` as `built-with-admitted-contracts`. 106 of them across `asyncio`, `concurrent.futures`, `ctypes`, `heap`, `runtime_helpers`, `sqlite3`, `strings`, `subprocess`, `threading` and `types`. `fcntl` admits nothing and is not among them. The audit of 2026-10-04 covered the 19 contracts that existed then, in the first four of those modules; the figure was 15 and the list did name `fcntl`, until it found both stale. The other 87 were declared and scoped with no truth row until 2026-12-11, when the round that closed `bugs/gate-formal-admitted` landed one probe per contract against CPython, the OS, or the C library the contract names; `test_formal_admitted.py`'s `truth` group now runs 106 probes, one per contract, and `PRE_AUDIT_TEXT` pins the text each probe had to replace. This is the FIRST row here that is about the HOST rather than about this compiler's own code: it is a claim about a second process, a thread and a dynamic loader, declared in the Mojo source and checked for scope AND checked for TRUTH — every contract is probed against CPython or the OS, and fifteen of the nineteen were found asserting something the host does not do. The policy is §7a; the per-contract assumptions are in each module's own `@admitted` text, and `test_formal_admitted.py`'s `truth` group is the probe per contract that corrected them — `PRE_AUDIT_TEXT` is the text the audit found false and `test_the_truth_probes_reject_the_pre_audit_text` puts every one of those sentences back through its own probe, so a probe that has stopped complaining is the failure that row asserts on. The audit's own doc is deleted with the corrections it made |
| 10 | `lib/ProofLib.lean`, `lib/Contracts.lean`, `lib/X86.lean`, `lib/IEEE754.lean`, `lib/Refine.lean`, `lib/work.lean`, `lib/Peephole.lean` | `native_decide`/`bv_decide` sites, whose proofs reach a GENERATED AXIOM rather than the kernel — the largest admitted assumption in the model, and the one §7's preamble used to leave out of the inventory entirely. Counted as of 2026-11-06: total **4327**, replaced **67**, remaining **4260** (re-measured 2026-12-13; ProofLibSteps8 +1677 bv_decide sites arriving with the 18 extended-register `work_step_*_ext_*` lemmas, rows 86-103, checkpoint 24a119ba0 -- arrivals counted in total per the ledger protocol above; previously re-measured 2026-11-28; ProofLib +4, one more elsewhere) (the work-step lemmas now live in `lib/ProofLibSteps1..8.lean`; the count dropped from 2941 because the regenerated lemmas share their `hne_*` facts, not because sites were proved). **The total is a LEDGER, not a running figure, and that is the point**: 751 sites when the pay-down started, **63 replaced** on 2026-10-03, **67 replaced** with the four closed-proposition `bv_decide` lemmas that followed on 2026-10-04, and arrivals recorded by the ledger; the identity `total - replaced == remaining` holds against the census actually measures. `NATIVE_DECIDE_REPLACED` is still 67 and `REPLACEABLE_THEOREMS` is still 0. The 63 were CLOSED propositions over literals (`¬ (0xd65f03c0 &&& 0xffe00000 = 0x2a00fa00)`, `(1 : UInt64).toNat = 1`), which `decide` discharges in microseconds and the KERNEL checks, and the **4** more that went on 2026-10-04 were the same shape; what remains is `bv_decide` over a quantified word in `ProofLib`, `X86`, `IEEE754`, `Peephole` and none in `Contracts`/`Refine`/`work` — the census's per-module `native_decide`/`bv_decide` figures together, of which 22 `native_decide` evaluate the model at a ground value (`Float.ofBits` arithmetic, `runExport … = none`, `InImage …`). `NATIVE_DECIDE_ALLOWED` in `test_formal_admitted.py` names all 22 of those by declaration, so a `native_decide` added anywhere else fails by name rather than as a module that grew, and the one-site `native_decide` work list `REPLACEABLE_THEOREMS` is at **0**. The plan and the per-shape timings are `test_formal_admitted.py`'s `REPLACEABLE_THEOREMS` / `NATIVE_DECIDE_ALLOWED` / `AXIOM_CLOSURE` and `test_formal_axioms.py`'s per-declaration arithmetic, all pinned in both directions; what they establish is that the remaining sites are the shape `decide` cannot take. **The site census is attributed PER THEOREM and separately, the CLOSURE census (`AXIOM_CLOSURE`) asks Lean what a proof term actually reaches: of `lib/`'s askable declarations, those rest on one of these axioms and others are kernel-checked** (`formal/admitted.py::theorem_axiom_census`). Those 67 were published as replacements until 2026-10-04, and BOTH instruments were wrong before being corrected; the axiom is PER USE — so a census that grepped for one axiom name would call a library that reaches an axiom at every site clean |
| 11 | `lib/Scaffold.lean` | **scaffold holes** — `lib/Scaffold.lean`, counted by `test_formal_proof_gaps.py`, ledger `formal/proof_gaps.py`. The only file in `lib/` allowed to contain `sorry`; holes there are enumerated explicitly and must match the ledger exactly. Promotion moves a proved theorem into its home module and deletes its ledger row. |
| 9 | ~~`lib/ProofLib.lean:895`~~ | **REMOVED 2026-09-28.** This row said "All per-node lemmas currently admit". Read, they do not: all seven `evalExpr_*` lemmas are `rfl`, which is the whole content of each statement, and `lib/ProofLib.lean` contains no `sorry` or `admit` at all. The section comment above them said the same false thing and said so in the present tense; both are corrected. The trust that remains is row 4 — `rfl` proves the unfolding of `evalExpr`, not that `evalExpr` is what the machine runs. |

**Scaffold holes (row 11).** Scaffold holes live only in `lib/Scaffold.lean` and are ledgered in `formal/proof_gaps.py::SCAFFOLD_HOLES`, counted by `test_formal_proof_gaps.py` using `formal.lean::library_census`. Every `by sorry` in any library module must appear only there (if at all) and must be in the ledger; holes in other library modules are not permitted. |

**The two holes in the mechanism that checks this** were both closed in the
five-agent round of 2026-09-27, by that round's [5] (`formal/lean.py`) and the
integration that followed it. What they were, and what they are now:

- ~~`check_proof_cached` returns `n_sorries` and **nobody reads it**.~~ Now
  `fire.py` prints the admitted count next to `Proof:` ([4]), `test_formal.py`
  prints the figure per proof **and** the `lib/` halves ([5] + integration), and
  the number is Lean-reported rather than a text count, so it does not move for
  a losing `first | … | sorry` tactic alternative.
- ~~**Vacuity is invisible to the census.**~~ `vacuous_declarations` finds both
  vacuous shapes, and `proof_census` returns a `Census` carrying generated-file
  sorries, library holes and vacuous declarations together. The first thing the
  new census found, on a tree where nothing had reported it:
  `lib/ProofLib.lean:4617` `Semantics`, which states `∀ …, … → True` — vacuous
  by construction, so it carries no information and emits no `sorry` to count.
  `test_formal_dylib.py` now asks the census for the library holes beside its
  text grep, because the grep cannot see them.

**And one thing the census made visible that was not previously written down**,
which is the reason the inventory above is a table and not a paragraph: the
`dylib_export_contract_stub` hole (row 3) is invoked from
`formal/arm64_proof_gen.py:8338` with `obs := fun n => n`, which asserts that
**every** dylib export's behaviour is the identity map. That is not a vacuous
proof; it is an admitted `sorry` over a claim that is false, and it is the
sharpest entry in this table. `lib/` is out of scope for the parallel round, so
nothing was changed — but the figure is now *read* on every run rather than
merely known.

**What the five-agent round did to phase 2, measured — and then what landed
after it.** The round made the refusal ABI-shaped ([3]: a call is refused for
its type, and a word-in/word-out call is explicitly named as one a formal image
**could** make), made the library exist ([2]: a per-architecture runtime dylib),
and made the optional units link on the gimple path ([1]: a program calling
`mojo_strlen` builds, links and prints `5`).

**The step that was still missing then has since landed, so the "0" this
paragraph used to publish is wrong.** The formal path is now opted into the
dylib: a formal image that names a word-shaped runtime entry point carries the
per-architecture library on its link line, and the measured surface is **482
callable entry points, identically on both architectures** (§6 phase 2 has the
three-row table and where the other 161 go). `test_formal_runtime_link.py` is
what measures it, and it goes further than "is not refused": it builds, links
and **runs** the image on both architectures and checks the answer, because a
refusal replaced by an image that builds and computes the wrong number is the
failure this whole programme is about.

**The one thing that has NOT moved is the honest boundary between "callable"
and "provable".** 482 calls build and run; none of them is yet a call a *proof*
can follow, because `arm64_step`'s `BL` still has no callee (§3.1, phase 3). A
number that conflated the two would be the more comfortable one and the less
true one.

Under this programme a proof will be asked to carry real weight, so the honesty
mechanism has to see vacuity and not only holes. That is part of phase 3's exit
criterion, not a separate cleanup.

---

## 7a. ADMITTED HOST CONTRACTS — the one place the policy lives

A module can be **unreachable** on this target and still be answerable. `subprocess`
needs a second process, `ctypes` needs a dynamic loader for foreign code,
`threading` and `concurrent.futures` need a thread, `fcntl` needs a kernel-held
lock — none of which a freestanding image linking libSystem and nothing else has.
`formal/imports.py` refused every file importing one, which is a true statement
about the TARGET standing where a statement about the FILE belongs, and it is why
30 files of the arm64 sweep were reported for a fact no work in this tree can
change.

The question this adds is the one the `HOST_MODELLED`/`HOST_UNREACHABLE` split was
missing: **what would a proof have to ASSUME about the host to accept the file?**

Each such module gets a Mojo-side model of its **API shape** in
`formal/hostmods/`, and each operation whose answer is an external fact is
declared an **admitted contract**:

```mojo
@admitted("the child's exit status, an integer in 0..255, and the captured "
          "output bytes are an arbitrary byte string")
def run(request: str) -> int:
    ...
```

Five rules, each of which is enforced somewhere other than this paragraph, because
a rule stated only here is a rule that rots.

**1. The declaration is written once, in the Mojo source.** `formal/admitted.py`
is the only reader and the only place the text is shaped; the `trust:` line, the
generated Lean docstring and the sweep's class reason are all rendered from it. A
reader of `formal/hostmods/subprocess.mojo` reads the same sentence a reader of
the `trust:` line does.

**2. An admission may constrain the host's ANSWER and nothing else.**
`formal/admitted.py`'s `contract_text_is_scoped` refuses any contract text
containing "always", "never", "deterministic", "empty" or "no other". A claim
about what the host *does* is not an admission — it is an unproved assertion with a
proof attached to it, which is exactly what the deleted
`dylib_export_contract_stub`'s `fun n => n` was.

**3. It is `sorry`, not `axiom`, because `sorry` is countable.** §7's position is
that this project has no `axiom` and no `opaque` anywhere, and that is load-bearing
rather than stylistic: `formal/lean.py`'s census counts what Lean reports as
`declaration uses 'sorry'`, so an admission written as an `axiom` would be a claim
of trust that no count ever reports. Each contract is emitted as

```lean
def admitted_subprocess_run (req : UInt64) : UInt64 := by sorry
```

`def` and not `theorem`, because a `theorem`'s type must be a `Prop` and this
declaration's type is the contract's **value**; measured, `theorem` is refused
with `type of theorem … is not a proposition`. The `sorry` is counted all the
same — Lean's warning fires for any declaration reaching `sorryAx`.

**4. The contract IS the model, and only what depends on it is admitted.**
`formal/arm64_proof_gen.py`'s `_call_go` refuses any callee it has no `_go` for,
which is right for an extern (an extern's return value is not a term the model can
invent) and wrong for a callee whose return value *is* a declared contract. An
admitted call renders as the `sorry`-proved `admitted_*` applied to its argument,
so the model's value is the contract's. Then `native_decide` cannot close a
theorem about that value — it *executes* the model — so those theorems are
emitted as named `sorry`s by `_decide_or_admit`, and **everything else in the file
keeps its normal proof**. The condition is about CALLS, not about contracts being
present: a file that imports `subprocess` and never calls it links a library with
seven contracts in it and its own proof is decidable.

**5. An admitted call REFUSES at run time, and the refusal is identified by the
diagnostic, not by the number.** `subprocess.run` prints which contract stopped
it and exits **125**.  A refusal that RETURNED a plausible number would be a
fabricated answer wearing a diagnostic's clothes, so what makes the mistake
impossible is that it exits at all; the number then says only that the image did
not answer, and it says that by being nonzero and reserved by this tree.

This rule used to claim something false, and the correction is the kind of thing
an audit exists to find: it said 125 was *outside 0..255* and therefore could not
be read as a child's exit status.  125 is inside it (`sh -c 'exit 125'` is
reported as 125), and **no exit code can be outside it at all** — the kernel
masks one, so `sh -c 'exit 300'` is reported as 44.  The diagnostic on stdout is
the channel that distinguishes a refusal from an answer;
`test_formal_admitted.py`'s `truth` group re-measures both halves every run so the
claim cannot rot back.

### What each contract assumes

The counts in the next table are **checked against the declarations** —
`test_formal_admitted.py`'s `test_the_formal_md_inventory_agrees` reads this file
and fails in both directions.  A census published in prose is a census with two
copies, and until this row was added the second copy was free to describe a trust
boundary that no longer existed: it said `subprocess` admits 7 and `fcntl` 1,
against 12 and 0.  The ASSUMPTION column is a summary; each module's own
`@admitted` text is the text, and `test_formal_admitted.py`'s `SCOPE_PROBES`
carry
the audit of it against CPython.

| module | contracts | assumes |
|---|---|---|
| `concurrent.futures` | 2 | `submit` runs the callable on a thread of this process or in a process of this machine and answers one word; `shutdown(wait=True)` has joined the pool's OWN workers |
| `ctypes` | 2 | `CDLL` returns 0 when `dlopen(3)` failed — the file may be absent, may not be a loadable image, or a symbol may be unresolvable — or a non-zero word this target's loader owns; a call through a handle answers one word under the default `restype`, unconstrained in value |
| `subprocess` | 12 | the child's status word: `0..255` for a normal exit or `-N` for a death by signal N; output answers stop at the first NUL byte, because a `str` here is a NUL-terminated `char *`; `poll`'s "not collected" marker is the model's own `-65`, outside every answer the host gives; `kill`/`terminate` deliver only while the child is still running |
| `threading` | 3 | `Thread.start` begins running the target; `Thread.join` with no timeout, it has stopped; `Lock.acquire` is a per-object userspace mutex inside this process, naming no descriptor |
| `asyncio` | 3 | `run` answers the child coroutine's exit status (CPython answers the coroutine's VALUE, so the text is open -- see the bug doc); `sleep` sleeps the given delay; `create_task` answers a handle (CPython answers a `Task` object, not an int) |
| `heap` | 12 | the libc allocator and string/memory calls (`malloc`, `free`, `calloc`, `realloc`, `memset`, `memcpy`) behave as C specifies, and the byte-pointer and count-pointer casts answer the address they are given |
| `runtime_helpers` | 8 | the formal replacements for the heap-list runtime (`mojo_list_*`) answer what a list of that name answers, over the layout `heap` gives them |
| `sqlite3` | 21 | the SQLite C API answers as its documentation states, for each of the 21 entry points the model reaches |
| `strings` | 10 | the string-builder buffer get/set operations and the `qsort` string sorts answer what their names say over the byte layout `strings` gives them |
| `types` | 33 | each `types.<Name>` type object is the CPython type of that name, and the four class-construction functions create and resolve classes as CPython does |

**Fifteen of the nineteen were FALSE of the real host**, three more were true only
under a reading the audit had to guess at, and one was true and is unchanged:

| what was claimed | what the host does |
|---|---|
| six `subprocess` contracts: "the exit status, an integer in 0..255" | CPython reports `-N` for a death by signal, and `subprocess.run(["sh","-c","kill -9 $$"]).returncode` is `-9` |
| three `subprocess` contracts: the output is "an arbitrary byte string" | a `str` on this path is a NUL-terminated `char *`, and CPython's answer really does contain NULs: `check_output(["sh","-c","printf 'a\0b'"])` is three bytes |
| `popen_poll`: `-1` while the child has not been collected | `-1` is an answer CPython gives -- a child killed by `SIGHUP` -- so the model's "not collected" marker and a real answer were one word |
| `popen_kill`/`popen_terminate`: "the signal reaches the child this handle names" | once the child has been collected CPython sends **nothing** and raises nothing: `Popen.send_signal` polls and returns |
| `ctypes.CDLL`: "0, meaning no library of that name is on this target" | `dlopen` fails on files that EXIST and are not loadable images, so handle 0 does not mean the library is absent |
| a call through a `ctypes` handle: "the value the foreign function returns is one word" | true of `ctypes`' default `restype` of `c_int` and of nothing else: `restype = None` answers `None` |
| `threading.Lock.acquire`: "the lock is held by the kernel on a descriptor" | CPython's `threading.Lock` is a userspace semaphore with no `fileno`, no `_handle` and no descriptor, and a CHILD PROCESS took `fcntl.flock(LOCK_EX)` on a file while this process held one |
| `Executor.submit`: "the callable runs on some thread" | a `ProcessPoolExecutor` runs it in another PROCESS, measured by having the callable report its own pid |

True only under a reading the audit had to choose, and now said out loud:
`Thread.start` "has run the target callable" (it has BEGUN -- `start()` returns
before a sleeping callable finishes), `Thread.join` "the thread has stopped" (true
of `join()` with no timeout, false of `join(timeout)`), and
`Executor.shutdown(wait=True)` "every thread the pool started has stopped" (true
of the pool's OWN workers -- a thread a submitted callable started itself is
still running when it returns).

Every one of them now has a `truth` row in `test_formal_admitted.py` that
re-measures it, a contract that lands without one fails the
`every admitted contract has a truth row` check, and every row is checked in the
other direction too: `every truth probe rejects the pre-audit text` puts the old
sentence back through its own probe, so a probe that stopped testing what it was
written for fails as well.

Everything a hostmod **decides** rather than admits is checked against CPython's
own answer by `test_formal_admitted.py` — `subprocess`'s argument shapes and
constants, `ctypes`'s thirteen sizes and five conversions and three buffer
refusals, `fcntl`'s eleven flags, `Future`'s five states against a live `Future`,
`threading`'s `TIMEOUT_MAX` against CPython's own `Lock`. That half is what stops
the trust from growing to cover something CPython can simply be asked about, and it
has already earned its keep: it caught `TIMEOUT_MAX` written as 2^63−1 when
CPython's answer is 9223372036, and a timeout check that refused `-1` — the value
`Lock.acquire` passes itself.

### Where the trust is visible

| surface | what it shows |
|---|---|
| `fire.py build --formal` | a `trust:` line naming each contract and its assumption — on its OWN line, not appended to `Proof:`, because the sweep builds with `--no-prove` and a note attached there would vanish for exactly the files whose class depends on it |
| `result["admitted"]` | the same list as plain dicts, computed once, computed ALWAYS, handed to the proof generator so the proof and the verdict cannot describe different admissions |
| the generated Lean | one `def admitted_<module>_<name> … := by sorry` per contract, each with its assumption in its docstring, under a `/- ADMITTED HOST CONTRACTS -/` header naming all of them |
| `formal/lean.py`'s census | the count, as Lean reports it — the same instrument that counts every other hole in this project |
| `tools/formal_sweep.py` | the class `built-with-admitted-contracts`: in the answerable denominator, NOT in the numerator |
| `test_formal_admitted.py` | `ADMITTED_COUNTS`, pinned per module, failing in BOTH directions |
| `test_formal_admitted.py`'s `truth` group | every contract's ASSUMPTION against CPython or the OS, and this file's own inventory against `counts_by_module()` — the instrument that found the eight false contracts |

The sweep class is the one that matters for a coverage report. A `pass` is this
tool's claim that the image built and every symbol it binds is on its own link
line; a file that also asked a second process to answer a question has not had
that claim made for it. It is deliberately in the denominator and not the
numerator, so the headline rate can only go **down** as more of the tree is
admitted against — which is the direction a rate about provability has to move in.

### Two limits worth knowing, both stated rather than hidden

- **One word per admitted call.** `MojoExpr.call` in `lib/ProofLib.lean` carries a
  single `UInt64`, so the AST layer of a proof can only evaluate a one-argument
  call. An admission applied to two arguments in the source model and one in the
  AST model would make `eval_eq_mojo` — the statement that the two layers are the
  same function — *false* rather than merely unproved. So a call with any other
  arity is refused by `_call_go`, naming the call. `fcntl.flock(fd, operation)`
  keeps CPython's real two-argument signature anyway: the task is to model the API
  shape, and a one-parameter `flock` would be a signature CPython does not have.
- **A cross-dylib call whose value is used still has no machine half.** Admitting
  the model is what lets the proof be *generated and typechecked*; the end-to-end
  theorem about a program that calls into a dylib is a separate, pre-existing gap
  (`“[3] The Lean model — what landed, and what did not”`), and the generated file says so at
  the call boundary rather than pretending.

---

## 8. What this does not fix

Stated so no reader infers otherwise.

- **The host-process sweep tier stays out of reach.** `subprocess`, `ctypes`,
  `asyncio`, `threading`, `socket` need a host process or an embedded interpreter.
  `fork`/`exec` exist in libSystem, but a *proved* model of them is a separate
  programme, and `ctypes` needs libpython, which by construction cannot be in a
  proved image. What `subprocess`, `ctypes` and `threading` do have now is a
  Mojo-side model in `formal/hostmods/` whose *external facts* are admitted
  contracts (§7a) — a file that only imports them and calls nothing links and
  proves today. Calling into them still stops at the refusal, which is the
  honest answer.
- **The host-import problem is a repository problem.** Phases 0-6 move repository
  files; the stdlib scope is untouched by them, and its residue is the MLIR /
  generics / one-word families in `FORMAL_known_limits`.
- **Stage 5 monomorphization is still the largest lever on the sweep headline**
  and it is **not** in this programme. It is phase 7, and it is weeks, not an
  afternoon. `formal/monomorph.py` now does per-EDGE monomorphization for module
  dylibs, which is a different mechanism solving a different problem: it makes a
  *known* instantiation publishable, not a call to an unknown one answerable.
- **The sweep's coverage numbers are not published here, deliberately.** This
  section used to carry a per-file census — "288 repo files, 190 with a host
  import, 108 in this tier, 56 needing an engine, 24 importing nothing outside
  `{os, sys, math, struct, time}`", and "108/416 = 26.0% on arm64". Every one of
  those figures is a claim about a *run*, over a *scope* that has since grown by
  several hundred files, and `CLAUDE.md`'s own rule is the reason they are gone:
  a tally is not a property of the tree, and a file that states one goes stale
  underneath a change made in none of the files that state it. The current
  census lives in `FORMAL_sweep_work_map` §1, which supersedes every
  per-round map this tree grew — and a fresh one is
  `python3 tools/formal_sweep.py`. Read the headline there.

  What survives from the old paragraph is the lesson, which is the part that was
  never a number: **a coverage number is only as good as the classification under
  it.** The cheapest large win in this programme was a truthfulness fix, not a
  capability — `CLASS_HOST`'s "not fixable" was wrong of `os`, `sys`, `re`,
  `json` and 10 more, and the relative-import bug was falsely classifying 9 stdlib
  files. The b10 map records the modern version of the same failure: a 166-file
  refusal row emptied not because the backend got better but because a gate in
  front of it changed, and **170 files moved out of a NAMED row into the
  unclassified bucket** — a row emptying because the wall behind it was removed
  is `FILES BLOCKED IS AN UPPER BOUND` catching a planner.

---

## 9. Verification obligations

- Anything touching `fire_compiler.py`, `gimple_codegen.py`, `module_loader.py`,
  `mojo/backend_gimple/*` or `mojo/middle/*` owes a full `make gate` per
  `CLAUDE.md` — including the two verdicts that need judgement rather than a zero
  exit: `stdlib-dylib`'s skip count must not increase, and `stdlib-syntax`'s `U`
  must not increase.
- For a change that is supposed to be behaviour-preserving, the standard is
  **byte-identical generated C** on a large succeeding case, compared before and
  after. Phases 1 and 2 are in that category.
- Phases 1 and 2 are the two most at risk from a provider-registry change, because
  it touches symbol resolution, and those are the same two that need the
  byte-identical-C comparison.
- A phase-0 link audit is a new test and must be registered in `tools/suite.py`,
  not left as a script.

---

## 10. Open

- **Reclamation.** Decision 3 proves a bump allocator. Free is harder, and an arena
  without it constrains what the formal runtime may do. The contract must say so
  rather than discover it at phase 6.
- **How far the phase-3 model goes.** A call frame in the Lean model is one thing; a
  *stack* discipline, reentrancy and unwinding are others. The exit criterion above
  is deliberately the minimum that makes phase 4 meaningful.
- ~~**`doc/ABI.md` has two stale names.**~~ **CLOSED.** `runtime/mojo_runtime.h`
  and `mojo_compiler.py` were renamed to `fire_runtime.h` and `fire_compiler.py`
  and `doc/ABI.md` was corrected in the same revision that recorded it — it now
  names both renames in its own header. Nothing is outstanding here; it is left
  struck because a bullet that silently disappears is indistinguishable from one
  that was never filed.
- ~~**A duplicated block in `formal/arm64_proof_gen.py`.**~~ **CLOSED.** The file
  used to define `generate_arm64_proof` twice, `_gen_extern_test` twice and
  `_find_extern_call` twice, with byte-identical copies, so Python bound the
  second and every citation above referred to the wrong one. It no longer does:
  there is exactly one `def` of each, and `test_formal_doc_truth.py` asserts that
  for every top-level `def` in both `formal/model.py` and
  `formal/arm64_proof_gen.py`, because "the proof generator is the wrong place to
  be carrying two copies of anything" is a rule and not a one-off cleanup.
- **Whether the two hand-kept module tables in `mojo/middle/` should be folded in
  during this programme.** `_MODULE_ATTR_CTYPES` (`mojo/middle/types.py:722`) and
  `_STRUCT_MODULE_FN_RETVALS` (`:360`) exist only to keep a type estimator and a
  lowering in sync by hand. Phases 2 and 5 add a third consumer, which is the point
  at which one table becomes cheaper than three.

---

## 11. Running this as concurrent work

This section used to be a pointer to `FORMAL-PARALLEL.md`, which held the `[1]`–`[5]`
scopes, the exclusive write sets, the isolation mechanics, the INTERFACE REQUEST
mechanism and the merge order. That document is now **folded in here** and
deleted. The separation was a mistake of bookkeeping, not of judgement: the
scopes are the phases, the write sets are the phases' files, and a round that
had to be looked up in a second file was one more thing to go stale. The
lifetime argument that justified the split has expired — the first round is
merged, so there is no longer a "this week" to be separate from.

### 11.1 What landed, measured

#### Round 1

Five agents, one tree, merged 2026-09-28 at `77c8b90`. Every number below was
measured after the merge, not carried over from a commit message.

| | before | after |
|---|---|---|
| `lib/` admitted holes | 3 modules, 4 sorries + 1 vacuous | **zero** (`lib/ProofLib.lean`, `lib/Refine.lean`, `lib/X86.lean` contain no `sorry` or `admit`; verified by reading) |
| a `mojo_*` call from a formal image | always refused, one reason | **three ways** — linked, refused for its TYPES, refused because the per-arch library does not export the name |
| proof generation on any program with a call | `ValueError: unsupported: recursion argument bound` | generates; `formal-run` **340/0** (was 338/2, then 339/1) |
| arm64 sweep codegen findings, named | 123 of 130 in one "other" bucket | **0** unclassified across 20 families |
| arm64 sweep coverage | 25.9% | 25.9% (595 files; the denominator moved, the rate did not) |
| `stdlib-syntax` unexpected failures | 0 | **0** — [1]'s compiled-path work regressed nothing |
| `test_formal_run.py` | 338/2 | **340/0** |

**The three holes in §7 are closed, and one of them was worse than recorded.**
`in_image_stub` is a decidable `in_image_decide` check; `Semantics` is split
into `Total` and `Functional`; and `dylib_export_contract_stub` — the admitted
`sorry` that asserted *every* dylib export computes the identity — is
**deleted**, replaced by an `export_result_spec` obligation plus a proved
`dylib_export_contract_of_spec`. The false claim was measured before it was
removed: `export_result dylib_image triple 7 = 21`, where the stub's shape
could not have distinguished that from `7`.

**§7 row 8 was itself wrong and is now struck.** It read "All per-node lemmas
currently admit" at `lib/ProofLib.lean:895`. Read, they do not: all seven
`evalExpr_*` lemmas are `rfl`, which is the whole content of each statement,
and the file contains no admitted hole. The section comment said the same false
thing in the present tense; both are corrected. The trust that remains is row 4
— `rfl` proves the unfolding of `evalExpr`, not that `evalExpr` is what the
machine runs.

**Nothing needed a `sorry` filling, and that is the finding rather than the
absence of one.** Every unproved obligation the round found is already encoded
honestly: as a decidable check (`in_image_decide`), as a hypothesis the caller
must discharge (`Total` is a `def … : Prop`, not an admitted theorem), or as a
deletion. [2] declined to assert a partial `x86-64` round-trip theorem that
stops at the register file, and recorded the missing induction in the
docstring instead — the right call, and the reason the old `Semantics` came to
state `True` is that a partial theorem can read like a whole one. **Adding
sorries here would have been a regression in exactly the property this
programme exists to improve.**

#### Round 2

Five agents, one tree, merged 2026-09-28. Every figure measured after the merge.

| | round 1 left it | round 2 |
|---|---|---|
| `lib/` admitted holes | 0 | **0** — and 0 `axiom`, 0 vacuous, across all five files |
| a dylib export's `Total` | stated, unproved | **proved**, and the statement was **false** before [2] looked |
| x86-64 call/return | stack pointer only | **both halves** — the `rip` half is a theorem |
| x86-64 `call_rel32` | wired, unverified | **verified on all 45 examples** |
| a `True` in a theorem statement | boundary 2 concluded `\| none => True` | **`False`**, with the completing as a hypothesis |
| silent wrong answers in the x86-64 model | 2, unmasked by a gap in the proof chain | **found and fixed** |
| test files run by a registered spec | 34 of 83 | **52 of 83**, 0 undeclared, 21 previously-red now reported |
| arm64 sweep codegen findings named | 0 of 130 in "other" | **0 of 131** |
| `stdlib-syntax` unexpected | 0 | **0** |

**[2] found that `Total` was not merely unproved but FALSE.**
`DylibExport.Total` was `∀ (n : UInt64) (s : Arm64State), runExport … n = some s`
— with `s` arbitrary that says the run returns *every* state, and it is refuted
by taking `s` to be a state that is not the result. Unprovable even for a
trivially total function. So the generator's `{ident}_semantics_total := by
sorry` was not standing on a hard theorem; it was standing on an impossibility,
and a named `sorry` is exactly what the hole census is trusted about. `Total` is
now `∀ n, ∃ s, …`, and the witness is the entire content of the step bound
[2] then proved. `Semantics_refutable` had to be restated accordingly, which is
the tell that the old shape was wrong.

**[1] found two silent wrong answers in the machine model, and a gap in a proof
chain is what hid them.** `x86_rm_read` with mod = 3 returns the whole register —
right for the 8-byte reads it also serves — and the movzx/movsx arm used
`x86_sign_extend32`, which extends **bit 31**, for the byte form too. So
`movzx rbx, bl` with `rbx = 0xff42` gave `0xff42`, and `movsx rbx, bl` with
`bl = 0xff` — that is, −1 — gave **255**. Confirmed by evaluating the model.
It was invisible because the only three examples emitting a byte `movsx` had no
step lemma wired, so the value test stopped at "no lemma" and never reached the
comparison. Correcting the model also broke `x86_step_movzx_rax_al`, which had
concluded `rax := s.rax` and been proved by `simp`: the theorem and the defect
had agreed with each other. And correcting it broke 14 examples until the
successor table in the test file — a second hand-written copy of the model's
semantics, correct only while the model was wrong — was corrected with it.

**[5]'s inventory is the round's quietest and most useful result.** 83 test
files; 50 were named by no registered spec and **21 of those exited non-zero**,
carrying known-failing assertions that no gate, tally or coverage number
reported. Between their measurement and the merge, three more had been added
and still ran by nothing — [4]'s `test_returned_frame_layout.py`, and my own two
instruments from the previous round, which I had flagged as integrator work and
then not done. 16 orphans are now registered, and the 11 red ones carry
`expect=` with a reason each: a declared red is a report and an unrun red is
silence, and the anti-rot now fails any of them that starts passing.

**And a green test that could never have failed.** `examples-parse` is
`cache=True` and its subject is the 45 files of `formal/examples/`, and its
cache key read 48 repo files and **none** of them under `formal/examples/`. A
`SyntaxError` in any of the 45 could not invalidate the key, so a recorded PASS
replayed — which is not hypothetical: `19bc0dd` took 4 of those files out of the
parser and the only symptom was a coverage number 4 points low.
`checked_run.py` now takes a **directory** in `--extra` and hashes its recursive
contents by relative path, so the 46th example is covered the day it is added
and a rename moves the key.

### 11.2 The five agents

The next round is the one this programme has been deferring: Lean, and the hard
part of it. Three of the five agents own a `lib/` file outright, which is what
makes them parallel — the round before could not assign `lib/` to anyone
because there was no honest way to split a model, and split it wrongly.

| agent | theme | exclusive write set |
|---|---|---|
| **[1]** | **x86-64, completed** — the `rip` half, `call_rel32`, and trust boundaries 2 and 3 | `lib/X86.lean`, `formal/x86_64_proof_gen.py`, `formal/x86_64_endtoend_test.py` |
| **[2]** | **the step bound** — what discharges `Total` | `lib/ProofLib.lean`, `formal/arm64_proof_gen.py` |
| **[3]** | **per-export contracts** — phase 4 proper, for the surface that is now callable | `lib/Refine.lean`, `lib/work.lean`, **new** `lib/Contracts.lean` |
| **[4]** | **the frame-address design** — ~45% of every remaining codegen finding | `formal/model.py`, `formal/arm64_codegen.py`, `formal/x86_64_codegen.py` |
| **[5]** | **the test estate** — what is not tested, and the machinery that would know | `test_suite.py`, `tools/checked_run.py`, `tools/memcap.py`, **new** test files |

**Lean running is now expected, not forbidden.** §11.3 still says nobody runs a
*gate* — that is unchanged and is about `build/suite.log`, not about Lean. An
agent running its own proofs is how [2] and [3] established that `Total` does
not evaluate and that `triple(7) = 21`; forbidding it would forbid the only
thing that distinguishes a proof from an assertion. `lib/*.olean` is shared but
safe (`ensure_library` takes an exclusive `flock` and writes via private temp +
`os.replace`), so eight agents proving at once queue rather than corrupt.

**[1] x86-64, completed.** The largest single gap and the most self-contained.
Three named pieces, in order:
* the `rip` half of the call/return round trip. `x86_call_ret_balances_stack`
  proves the stack-pointer half; that `ret` lands on `m + 5` additionally needs
  `mem_read_bytes (mem_write_bytes m a v n) a n = v &&& lowMask n`, which is
  **false as a general-width claim** (at width 0 the read is 0 whatever `v` is)
  and so needs the mask to induct on, and the induction needs the pointwise
  byte lemma because the tail of the step compares a `k`-write at `a+1` against
  a `k+1`-write at `a`. That is one medium induction in `mem` and it is the
  whole of what stands between this and a complete round trip.
* `call_rel32` wired into the tree. `bugs/OPEN_WORK.md` A1 is **stale about its
  mechanism** — `_FORMS`/`_SUCCEEDS`/`_resolve` are in
  `formal/x86_64_endtoend_test.py`, not the generator — but its substance
  holds: `call_rel32` is why 7 of the x86-64 examples have "no tree", and both
  successors and a separation fact now exist in `lib/X86.lean`.
* trust boundaries 2 and 3, which the generator's own header declares as `sorry`.

*Done when:* an x86-64 proof file contains no `sorry` in any of its three trust
boundaries, or each remaining one is a hypothesis a caller discharges — never a
`True`. **Trap:** asserting a theorem that stops at the register file. The old
`Semantics` did exactly that and read like a whole one.

**[2] the step bound.** `Total` is stated and not proved, and the reason is
measured: `arm64_go_exit` is structural recursion on fuel, so a symbolic `n`
means a symbolic number of steps and `native_decide` refuses outright
(`Expected type must not contain free variables`). Both directions were checked
— concrete `n` evaluates and is correct (`triple(7) = 21`), symbolic `n` does
not evaluate at all. So it cannot be discharged by evaluation, and this agent
must not pretend otherwise. Discharging it means proving a step bound: a run
confined to the image takes at most one step per instruction, and
`4 * codeSize + 8` is below the fuel. [2] called this "the next piece of phase
4" and "not a design question", and that assessment is the reason it is assigned
rather than filed.

*Done when:* `Total` is either proved for the exports it is stated for, or the
fuel is proved sufficient — and a theorem that assumes it says so at the call
site. **Trap:** proving it for a concrete `n` and generalising by hand.

**[3] per-export contracts.** Phase 4 proper. `export_result_spec` is an
obligation and `dylib_export_contract_of_spec` is proved, so a caller's theorem
now consumes a contract instead of asserting one — but no real *spec* exists
yet for any actual export. **664 of 1343** entry points are word-in/word-out
(§2.2) and **482** of them are callable from a formal image today (§6 phase 2),
so there is a callable surface with no contracts on it, which is the state phase
4 exists to end. Start with the
exports a caller can actually reach today.

*Done when:* at least one real export carries a spec that is not the identity
function, and a caller discharges its obligation against it. **Trap:** writing
`obs := fun n => n` again — that is the shape that made the old stub false, and
it typechecks.

**[4] the frame-address design.** The single biggest coverage lever left, and
not a patch. 45% of every remaining codegen finding is one design defect in five
costumes (`FORMAL_wide_receiver_by_reference.md` (deleted; fixed)): the receiver of a
multi-field struct is the address of a frame that dies when the function
returns, so returning it is a use-after-free and passing it where a value is
wanted hands the callee a pointer. Measured with the check removed, the same
shape returns 10 on arm64 and 0 on x86-64 where the source says 7. One of the
five families **segfaults** rather than computing a wrong number, so this is the
one item on the list where the current behaviour is loud as well as wrong.

*Done when:* a multi-field struct's receiver has a lifetime the analysis can
follow, and the 18 "returned by its creator" findings are gone rather than
renamed. **Trap:** making the refusals *louder* without changing what is
computed. That converts a wrong answer into a red test, which is worth something
but is not this item.

**[5] the test estate.** The one non-Lean agent, and the one this programme has
underinvested in: every finding in the last two rounds was found by *writing a
program and comparing*, not by a suite. The instruction is to find what is not
tested and say so with evidence — and the standing candidate is already known:
[1] could not construct an input that changes an outcome for one of its four
fixes and has no test pinning it, and said so rather than dressing it up.
`test_silent_noop_iter.py` (16) and `test_formal_call_proof_gen.py` (387) are
this round's precedent: an agent writing the test that would have caught its own
bug.

*Done when:* a written, evidence-backed list of what is untested, ordered by
what a silent wrong answer would cost, and at least the top item pinned. **Trap:**
writing tests that pass. A test that cannot fail is how
`test_formal_dylib.py`'s `lib/` grep stayed green through two rounds of
vacuous theorems.

**Deliberately unowned:** `gimple_codegen.py`, `myinterpreter.py`,
`tools/formal_sweep.py`, `fire_compiler.py`, `build_config.py`,
`build_stdlib_dylib.py`, `driver.py`, `mojo/backend_gimple/*`, `mojo/middle/*`.
Two known items sit there and are next round, not this one: the `comptime`
expression evaluator (`FORMAL_known_limits` §7) and the container-kind
unanimity rule in `mojo/middle/infra_infer.py`
(`INTERFACE_REQUEST_1_to_middle_infra_infer`, which [2] repointed at
`module_gen.py` so it is [1]'s own follow-up rather than an orphan).

### 11.3 The operating rules

- **The partition is file ownership, not task dependency.** One writer per file
  at every moment. Needing a file you do not own is an INTERFACE REQUEST, never
  an edit.
- **Never `git checkout <path>` or `git restore <path>`.** Not to "reset" a
  file, not to clean up a merge, not to drop a stash. It destroys uncommitted
  work with no recovery, and it has destroyed about ten hours of work in this
  project already, in more than one session. `git checkout <branch>` is safe —
  the hazard is path-scoped. Before ANY checkout, run `git status --short` and
  look at what you are about to discard. If you need a file back, `git stash
  push -- <paths>` is recoverable and `git merge --abort` is safe; reach for
  those first.
- **Nobody runs a gate.** Each agent verifies with its own tests, run directly —
  not even `tools/suite.py <one-test>`, which writes the `build/suite.log` the
  integrator needs. The integrator registers the new tests, applies held
  requests, and runs the gate once at the end.
- **Do not add an `expect=` marker to make something green.** That is silencing
  a test, and `tools/suite.py` is set up to report an `expect`-marked test that
  *passes* as a failure precisely so a stale marker cannot survive.
- **Structure first, soundness later (user directive, 2026-10-29).** Land the
  full STRUCTURE of a proof mechanism — the theorems, their statements, the
  induction shape, the wiring in the generators — even with `sorry`/`admit` at
  the leaves; the sorries are the holes to close, and they are closed only once
  the structure is in place. A named `sorry` surrounded by pinned, type-checking
  structure is forward progress, not a silencing: the goal is the whole machine,
  and a discharge that lands before its structure has nowhere to sit. This
  orders the work, it does not waive the discharge: every landed `sorry` stays
  named and tracked until a later round closes it.
- **Take the 80/20 and leave a note.** A precise "this costs weeks, and here is
  why" is a **deliverable**; a half-finished attempt is not.
  `FORMAL_known_limits` has the table shape for that — measured count,
  whether the refusal is *true*, what closing it takes.
- **`GMOJO_HOME` is per-agent, always.** One environment variable, and it removes
  every CAS contention, torn cache entry and dylib overwrite question. Set it
  on **every** command, no exceptions: `export GMOJO_HOME="$HOME/.gmojo-agent-N"`.
- **The one repo-root collision that matters is building the same basename**
  (`fire.ci` from `fire.py build fire.py`, `./mojoc` from `make mojoc`). Every
  other artifact is named after the test that produced it, so two agents running
  different tests in one directory do not collide.
- `lib/*.olean` is shared but **safe**: `ensure_library` (`formal/lean.py`) builds
  it under an exclusive `flock` and writes via a private temp + `os.replace`, so
  concurrent callers queue rather than corrupt. The hazard is staleness, not
  corruption. Do not `rm` anyone's `.olean`/`.srcsha256`/`.buildlock`, and do
  not `rm -rf lib/`. To work against your own copy, copy `lib/*.lean` into your
  own directory and pass it as `repo_root` — `formal/lean.py` derives `lib_dir`
  from it.
- **In a shared tree, leave alone:** `build/`, `__pycache__`, `*.o`. Do not
  rename, reformat or "tidy" anything outside your write set, however ugly it
  looks — that is how two agents end up fighting over a diff neither intended.
  Do not edit `FORMAL.md` or `tools/suite.py`; they are integrator-owned.

### 11.4 The easy/hard line, so nobody grinds

| take it | leave it, and write it down |
|---|---|
| anything in your write set that a test can pin | Stage 5 monomorphization (`FORMAL.md` phase 7 — "weeks, not an afternoon"; `FORMAL_known_limits` §1.2) |
| a refusal made **true** rather than more capable | MLIR attribute templates (46 files, a **permanent** limit, `FORMAL_known_limits` §2) |
| a number that is wrong, fixed by measurement | anything needing a heap or allocator — the slab allocator, phase 6, gated behind [4]'s frame-address work |
| a silent wrong answer turned into a loud one | a `mojo_*` call returning a heap box (needs the ABI decision, not a codegen patch) |
| a `sorry` that is a *discharged* hole, replaced by a check or a hypothesis | the `comptime` expression evaluator (`FORMAL_known_limits` §7) — a feature, and `gimple_codegen.py` is unowned |
| | adding a **capability** whose value model does not exist yet |

If you hit the wall, the deliverable is a bug doc with a repro and a cost, or an
INTERFACE REQUEST — not a grind.

### 11.5 INTERFACE REQUEST

For anything crossing an ownership boundary:

```
INTERFACE REQUEST  from=[N]  to=[M]  file=<one path>
WHAT:   the exact change, as a diff if you have written it somewhere legal
WHY:    one line
BLOCKS: what of yours cannot land without it
```

Writing the diff in a scratch file and handing it over is encouraged. Keep
working on everything that does not depend on it; most requests are
non-blocking by design.

**An INTERFACE REQUEST file is deleted in the merge that answers it.** A file
whose sections are all resolved is indistinguishable from an open one to whoever
opens the queue next, and the sections reading `OPEN, to=[4],
file=formal/build.py:629` are the actively misleading part — the line number no
longer means what it meant. Each request's content is expected to have landed as
a commit, a test, or a row in this document; none of it lives only in the
request file. To restate the rule the bug docs already follow: **if the answer
is in the tree, the request is not.**

### 11.6 Merging

**Round 1's order, and why it is recorded though that round is merged:** [1] and
[2] first because their fixes changed what the gate measures, then [4] because
it made the instruments stricter, then [3], then [5]. It worked, and the
part that mattered was not the order but the *ownership* — no two agents shared
a writable file, and the one collision (both [3] and [5] editing
`FORMAL_known_limits`, because the plan partitioned code files and left
docs unassigned) auto-merged and cost nothing.

**This round:**

1. **[2]** first. It is the only agent whose work *unblocks* another's claim
   rather than merely landing beside it: `Total` is what a per-export contract
   is stated against, so [3] can write its specs while [2] proves the bound,
   but [3]'s theorems are only sound once [2] lands.
2. **[1]** next. It is the largest single change and the one most likely to need
   a second pass once the others are in.
3. **[4]** with it. Independent file set, and it is the biggest coverage lever,
   so the sweep should be re-measured against a corrected backend.
4. **[3]** when [2] has landed.
5. **[5]** whenever it is ready; it is independent of all of them and its output
   is a list, which is worth having early rather than late.

The integrator, and only the integrator: applies held requests, registers all new
test files in `tools/suite.py`, resolves any overlap that turns out to be real,
updates this document with what actually landed, deletes the bug doc for any bug
that is now **fixed** (a doc for a fixed bug is a doc that lies), and then
**runs the gate once**.

---

## 12. Every Lean run is bounded — the launch policy

`formal/lean.py::run_lean` is the **only** way this tree starts Lean 4, and
every run it makes carries an upper bound on wall time, on total CPU across the
whole process tree, and in Lean's own `maxHeartbeats`. The numbers and the
measurements behind them are in that module's docstring; this section is the
policy, and it is here rather than only there because a bound nobody can find is
not a policy.

**Why it exists.** On 2026-10-02 the user killed ten `lean` processes on this
machine by hand, some of them hundreds of CPU-hours old. A valid inductive proof
here checks in seconds to minutes, so those were non-terminating elaborations,
and nothing would have stopped them: the launch sites that had a bound at all
had a **wall** bound (`subprocess.run(timeout=1200)`), three of them had none,
and `maxHeartbeats` does not meter the thing that spins (`native_decide`, kernel
reduction, and `simp`'s congruence recursion — three separate budgets measured
FAILING to fire on the one case ever diagnosed; the numbers are in §12 below and
in `FORMAL_dylib_export_loops_and_frame_bounds` §1).

| what | bound | why that size |
|---|---|---|
| one generated proof | `PROOF_WALL_S` / `PROOF_CPU_S` = 1500 s | 5x the slowest legitimate proof measured (`formal/examples/udivmod.mojo`, 297.8 s wall / 219.2 s CPU) |
| one `lib/*.olean` build or census | `LIBRARY_WALL_S` = 10800 s / `LIBRARY_CPU_S` = 30000 s | ~2x the full `ProofLib` build measured 2026-11-06 (~85 min wall; the 112 s figure this row used to cite described a file a fraction of the size) |
| memory | `-M 6144` = 6.0 GB (proof), `-M 12288` = 12.0 GB (library) | above the measured peak of the largest of each — 3.00 GB and 7.82 GB, so **2.0x** and **1.53x**. **Not** the project's 4 GB line: with `-M 4096` the `ProofLib` build fails outright ("(kernel) excessive memory consumption detected"), so that ceiling is a red suite, not a policy. The over-4 GB fact is `prooflib`'s `memwhy`. This row used to say "2x the measured peak of the largest of each", which is right of the proof ceiling and a 30% overstatement of the library one — it is one ratio per ceiling, and a table row that gives one number for two is a row that cannot be checked |
| threads | `-j 4` | one file is elaborated sequentially; the threads only decide how fast a runaway burns the machine |

**The escape hatch is the library build and nothing else**
(`FORMAL_LEAN_LIBRARY_WALL_S`, `FORMAL_LEAN_LIBRARY_CPU_S`). A proof bound the
environment can lift is not a bound: the thing that needs lifting during a
runaway is exactly the thing somebody would lift it for.

**A breach is a verdict of its own.** `LeanRun.exceeded` says which bound was
broken, `proof_census` refuses to publish it to the verdict cache (a bound is a
fact about this machine at that moment, and a cached timeout is a permanent red),
and the hole census for a killed elaboration is `None` — UNMEASURED — rather than
`0`. Re-measure any of the numbers above with `FORMAL_LEAN_TRACE=1`, which makes
the launcher print wall/CPU/peak for every run it makes.

**What was switched off, and what switched it back on.** From `3b9bb56e` to
`7d0ac990` the eight gate tests that typecheck generated Lean — `formal`,
`formal-call-proofgen`, `formal-dylib`, `formal-imports`, `formal-sweep`,
`formal-x86`, `formal-x86-endtoend`, `formal-x86-model` — were `disabled=` in
`tools/suite.py` against
`“The formal Lean proof checks in the gate have no time bound”`, which said plainly
that `formal7-lean-bound` owned the fix and that the doc was the switch: deleting
it re-enabled the tests, and `tools/suite.py` refused to load the registry while
a disabled test's doc was gone.

Both halves are now in, and the doc is deleted:

1. the launcher, above — `formal/lean.py::run_lean`, one bounded path for every
   Lean run in the tree, sized from the measured slowest legitimate proof;
2. the looping obligation, which was the per-export dylib contract in
   `formal/arm64_proof_gen.py::_dylib_contract_proof`. It emitted the runner's
   own pc bump as a **fourteen-fold nest** of `if <pc of the whole composed
   state> = <pc of the whole composed state> then .. else ..`, and `bv_decide`'s
   internal normalisation of that nest is what does not terminate — a case split
   per level, in a `simp` the emitted file has no way to configure, with
   `maxHeartbeats`, `maxSteps` and `maxRecDepth` all measured failing to fire.

   The emitter already knows statically which steps move the pc — `_step_rhs`
   writes the `pc` field exactly when the instruction does — so it emits the
   `if` **resolved** for every one of them, which is the same function, because
   `(st_i s).pc = s.pc` holds by `rfl` for a step whose effect is a record
   update on `sp`. One `if` survives, at the closing `ret`, where `BlockCert`
   quantifies over every state at the entry and the answer is genuinely
   data-dependent; it never reaches `bv_decide` (`arm64_reg_pc` projects a
   register read through both branches) and is decided for the start state by
   `ret_ne`. Measured on the generated proof of `def triple(n): return n * 3`:
   **9.0 s wall / 14.4 s CPU / 1.63 GB peak, rc 0, 0 holes**, against "did not
   finish" (177.1 s CPU in 79.9 s wall before `RLIMIT_CPU` fired; and 79.7 s
   wall / 296 s CPU even with `bv_decide` replaced by `sorry`, because
   `noEarly`'s fifteen `simp only [S15…, st0…]` blocks were a second cost
   centre — they are now one `omega` per step off a per-step `pc` lemma).

   **What that fix was NOT.** The contract had never been checked, and checking
   it found that it was wrong: `st_i` composed *itself* while `S_{i+1}` feeds it
   the running state, so every step ran once per earlier step again and the
   composed effect of `triple` was `n * 243` where the machine computes `n * 3`
   — a `sorry` over a false claim, which is what `OPUS.md` §4.1a is about
   (`DylibExport.total_refuted_backward_branch`). Also
   wrong and also never elaborated: `body.step` was one step short of the block
   it certifies, the `BlockCert` was an `instance` of a `structure … : Prop`
   that is not a class, `runsTo0` was used but never emitted, and `noEarly`
   split its `u` with `interval_cases`, a Mathlib tactic this toolchain does not
   have. `test_formal_dylib.py`'s `a wrong spec is rejected, not believed` is
   what keeps any of that from coming back: a proof that merely elaborates says
   nothing, and `n * 243` elaborated.

The per-unit costs behind the bound, all on an idle box with
`FORMAL_LEAN_TRACE=1`:

* `prooflib` — 112 s wall, 7.82 GB peak on a cold CAS, and **0.3 s** on a warm
  one (five CAS hits).
* one generated proof — 8.6 s (`const2`) … 297.8 s (`udivmod`), 1.5-3.0 GB peak.
  Eleven of the **94** `formal/examples/*.mojo` are measured (the corpus has grown
  from the 45 this paragraph used to name; the eleven are the ones in
  `formal/lean.py`'s own table), and the largest by SIZE are not the slowest.
  Those sizes are of the **generated proof file**, not the `.mojo` — `wide_recv`
  is 296 bytes of source and 703 KB of generated Lean, and it checks in 93.4 s
  while `udivmod` is 45 bytes of source, 437 KB generated, and takes 297.8 s. So
  size is not a usable proxy, and neither is source size.
* `formal-x86-endtoend` and `formal-x86-model` — **still not measured**, and
  named as such rather than left to be discovered: their Lean runs are
  `formal/x86_64_endtoend_test.py`'s and
  `formal/x86_64_model_coverage_test.py`'s, bounded at `PROOF_WALL_S`/3600 s.
  One `make gate` replaces that sentence with a number, the same way it replaces
  `prooflib`'s `module` class.
