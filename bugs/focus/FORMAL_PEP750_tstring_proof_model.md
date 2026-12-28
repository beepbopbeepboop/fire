SPLIT: FORMAL_PEP750_tstring_proof_model-part5 (fixed 2026-12-10, doc deleted), FORMAL_PEP750_tstring_proof_model-part6 (landed, doc deleted), FORMAL_PEP750_tstring_proof_model-part7 (landed, doc deleted)

# FORMAL: PEP 750 t-strings — proof model lacks Template/Interpolation types

Filed 2026-12-04 after initial PEP 750/765 implementation.

## Symptom

The formal proof model (`formal/arm64_proof_gen.py`) recognizes `TstringLiteral` in:
- `_expr_go()` — models as string address (same as f-string)
- `_known_string_length()` — returns length of decoded template text

But it does NOT model:
- `Template` object with `strings` tuple and `interpolations` tuple
- `Interpolation` objects with `value`, `expression`, `conversion`, `format_spec`
- The semantic relationship between the template parts and the interpolation values

This means:
1. Programs using `t"..."` with interpolations can build with `--no-prove` but proof generation will fail or be incomplete
2. The Lean model has no `Template` or `Interpolation` types
3. Theorems about template string behavior cannot be stated or proven

## Root Cause

The Lean library (`lib/ProofLib.lean`) and the proof generator (`formal/arm64_proof_gen.py`) only have:
- String literals → modeled as `UInt64` (address)
- f-strings → modeled as string address (no structured representation)

No `Template`/`Interpolation` types exist in Lean, and the proof generator emits a simple string address term for `TstringLiteral`.

## Required Work (as filed; see Status for what has since landed)

### Lean Library (`lib/ProofLib.lean`):
1. Define `Template` structure:
   ```lean
   structure Template :=
     (strings : List String)
     (interpolations : List Interpolation)
   ```
2. Define `Interpolation` structure:
   ```lean
   structure Interpolation :=
     (value : UInt64)
     (expression : String)
     (conversion : Option Conversion)  -- 'r', 's', 'a'
     (format_spec : String)
   ```
3. Add `mojo_template_new` and `mojo_interpolation_new` specifications
4. Add lemmas about Template construction and field access

### Proof Generator (`formal/arm64_proof_gen.py`):
1. Update `_expr_go` for `TstringLiteral` to emit Template construction:
   - Evaluate each interpolation expression
   - Build list of string terms and interpolation terms
   - Emit call to `mojo_template_new`
2. Update formal codegen to emit proper Template construction (not just string address)

## Status

### 2026-12-04: Filed
- Proof model: ⚠️ partial (models as string address only)
- Lean types: ❌ missing
- Proof generator: ⚠️ partial

### 2026-12-04: Progress
- Runtime support: ✅ `mojo_template_build_simple()` implemented
- Gimple lowering: ✅ implemented
- Parser/Interpreter: ✅ complete with full self-documenting support
- Stdlib rebuild: ⚠️ stdlib dylib build has errors

### Depends On
- the PEP 750 t-string gimple-lowering bug (deleted with its fix) — runtime Template support needed first
- Stdlib rebuild to include template functions

### Next Steps
1. Fix stdlib rebuild
2. Test gimple backend with t-strings once stdlib is fixed
3. Add Template/Interpolation types to Lean library
4. Update proof generator to emit Template construction
5. Add Template/Interpolation to formal codegen
### 2026-12-08: Partial fix — the proof model refuses t-strings

What the code actually does, measured before the change: `_expr_go` answered a
`TstringLiteral` with `(UInt64.ofNat <address of "n={k}">)`. The address came
from the intern table, which holds the PLACEHOLDER text the formal codegen
emits for a t-string (`_lower_TstringLiteral` in `formal/arm64_codegen.py` and
`formal/x86_64_codegen.py` interns `n={k}` as a plain `char *`). So the proof
was a theorem about that placeholder, not about a `Template` — the same
false-proof class `_str_addr_term`'s docstring forbids. `_known_string_length`
answered `len("n={k}")` for the same reason.

Landed (partial, behaviour-changing):
- `formal/arm64_proof_gen.py::_expr_go` now REFUSES a `TstringLiteral` by name
  (NotImplementedError saying its value is a Template).
- `formal/arm64_proof_gen.py::_known_string_length` returns None for a
  `TstringLiteral` (no fabricated length).
- Regression test `test_a_tstring_is_refused_not_modelled_as_its_placeholder_address`
  in `test_formal_call_proof_gen.py::TestGeneratorSource`: FAILS before, passes
  after; a plain string with the same text still gets its address (control).

Correction to the Status above: the Lean `Template`/`Interpolation` structures
DID land (commit dd1cb2882, `lib/ProofLib.lean` ~L946-975). The Lean types are
not the blocker. Still missing: `mojo_template_new` / `mojo_interpolation_new`
specs, lemmas, and any Template value on the machine.

Not done (the real fix, in order):
1. Formal codegen (arm64 AND x86_64) must build a Template object for a
   `TstringLiteral` instead of interning the placeholder text. Needs the runtime
   struct/constructor for the PEP 750 Template type (the runtime's
   Template/Interpolation value does not exist in this tree yet).
2. Proof model: model that Template value (a term over `Template.mk strings
   interps`), and state `mojo_template_new` as its spec in `lib/ProofLib.lean`.
3. Then remove the refusal guard added above and replace its test with a
   proof-level one: a program `t"n={k}"` builds, its proof generates, and the
   model's term equals the machine's Template.

### 2026-12-08 (second round): placeholder killed — t-strings refused at build; Lean constructor specs landed

Measurement first, because it changed the shape of the work: the parser does
NOT spell a t-string as the interpolated `StringLiteral` an f-string keeps.
`fire_compiler` parses `t"n={n}"` into a `TstringLiteral` node with parsed
`parts`, and `formal/model/strings.py::is_interpolated_literal` asks only
about `StringLiteral` — so `refuse_interpolated_literals`, the shared
pipeline refusal both backends live by, walked past every t-string in every
program. Both emitters' synthetic-literal arms were therefore reachable from
real builds: `var t = t"n={n}"` built on both architectures, ran, and held
the placeholder text `n={n}` (measured via `compile_formal(..., prove=False)`;
`prove=True` refused on arm64 per the guard above and emitted the identity
fallback NOTE on x86_64). The corpus rows that pin the intended behaviour
already existed and were red: `test_formal_run.py::tstring_literal_refused`
and `tstring_refusal_says_its_field_is_a_template` both failed with "BUILT a
construct that has no representation", and the interpolated census in the
same file read the corpus through the same StringLiteral-only predicate and
reported 0 t-strings in a corpus holding them.

Landed (behaviour-changing, both architectures):
- `formal/model/strings.py`: `is_tstring_literal` names the node class, and
  `refuse_interpolated_literals` refuses a `TstringLiteral` with the shared
  `interpolated_literal_refusal` message (whose t-string kind and TEMPLATE
  sentence were written for this construct and simply never reached it).
  The pipeline position covers executable and dylib builds and parameter
  defaults on both front ends, before any emitter runs. A field-less
  t-string is refused too: it is a Template with zero interpolations, not
  the plain literal a field-less f-string folds into.
- `formal/arm64_codegen.py` / `formal/x86_64_codegen.py`: the placeholder
  arms (synthetic plain literal interned as `char *`) are replaced with the
  same refusal, for a caller that reaches an emitter without the pipeline.
  No image this path emits can now hold placeholder text for a t-string.
- `lib/ProofLib.lean`: the constructor structure step 2 needs, landed
  definitional (no `sorry`): `mojo_interpolation_new`,
  `mojo_template_new`, `conversionOfChar` (runtime byte → `Conversion`),
  field-access lemmas, `mojo_template_new_length_relation`
  (`strings.length = interpolations.length + 1` preserved) and
  `mojo_template_new_round_trip`.
- Tests: `test_formal_run.py` rows `tstring_used_as_a_value_is_refused`
  (value position) and `tstring_with_no_field_is_still_a_template` added
  beside the existing t-string rows — all four FAIL before, PASS after,
  with the f-string refusal/fold/guard rows unchanged; the census reader
  now admits `TstringLiteral` nodes and measures 59 t-strings in 24 files
  (section PASS=6 FAIL=0, was the pre-existing FAIL above). The proof-gen
  refusal test's wording updated to the present truth.

Not done (the real fix, renumbered):
1. Formal codegen builds a Template instead of refusing. The runtime
   constructors exist and ARE linked into formal Mach-O images
   (`mojo_template_new`/`mojo_interpolation_new` in the `fire_runtime_*.o`
   objects on the link line — `nm`-measured), so this is now an emitter
   program, not a runtime one: parse each part's expression text, evaluate
   it, build the strings/interpolations arrays in storage that survives
   the extern calls, call the constructors, on arm64 and x86_64 (Mach-O
   and ELF), plus `len`/member semantics for Template values, which today
   would read a Template pointer as a `char *`.
2. Proof model: model that Template value (extern contracts for the two
   constructors in `lib/Extern.lean` as hypotheses, since the machine
   model cannot step a `BL` out of the image; the `main_go` term cites
   `mojo_template_new`/`mojo_interpolation_new` from `lib/ProofLib.lean`).
3. Remove the three refusals (pipeline, both emitters, proof generator)
   and replace the refusal tests with the Done-when proof-level test.

Integrator note: 24 stdlib files contain t-strings (census above). Programs
importing them now refuse at build instead of building with placeholder
semantics; a formal-sweep ratchet keyed on build-vs-refuse counts may need
its baseline moved for exactly those files.

### 2026-12-09 (third round): both emitters BUILD a real Template — proof model still refuses

Step 1 of the renumbered work above is landed on Mach-O, both architectures:
a t-string in value position now builds the `MojoTStrTemplate` the runtime
ships, instead of refusing at the pipeline or interning placeholder text as
a `char *`.

Landed:
- `formal/model/strings.py`: `tstring_template_parts` normalises the
  parser's `parts` into PEP 750's split (empty strings inserted so
  `len(strings) == len(interpolations) + 1`; the self-documenting `=` folded
  into the preceding literal chunk with conversion `r`, as CPython folds
  it); `tstring_build_refusal` refuses the one unbuildable shape — a nested
  field inside a format spec (`t"{n:>{w}}"`, whose substituted text the
  constructors cannot be handed as written) and an undefined conversion
  character. `refuse_interpolated_literals` now refuses only those, so a
  Template in value position reaches the emitters.
- `formal/arm64_codegen.py` / `formal/x86_64_codegen.py`: `_emit_tstring`
  reserves the strings/interpolations arrays in the frame blob area BEFORE
  evaluating any field (the `_emit_list` discipline, so the arrays survive
  the extern calls), evaluates each field left-to-right, calls
  `mojo_interpolation_new(value, expression_text, conversion_byte, spec)`
  per field and `mojo_template_new(strings, interps, count)` once. The
  result word is the Template pointer. Direct constructors, not
  `mojo_template_build_simple`, so a literal chunk containing `{0}` text
  cannot be misread as a placeholder.
- `formal/build.py::_runtime_word_calls`: a `TstringLiteral` contributes
  `mojo_template_new` (+ `mojo_interpolation_new` when it has fields) via
  `model.tstring_runtime_helpers`. Without this the scan under-approximated
  (no source `CallExpr` names either symbol) and both architectures died at
  the bind audit — measured before the arm landed: "the image would bind 2
  symbol(s) that nothing provides". The `word` filter is deliberately not
  applied: these calls are made by the emitter itself over words it placed
  in registers, which is the printf-helpers' case.
- A distinct kind, `TEMPLATE_KIND` (`formal/model/cfg.py`), so a Template is
  never classified as `str`/int/`None`: `len(t)` refuses as a Template
  (CPython raises `TypeError`), `%s`/`%d` of a Template refuse by name,
  arithmetic/ordering/containment binary ops refuse (identity `==`/`!=`/`is`
  and truthiness still lower — the identity test is the word compare), unary
  `-`/`~` refuse, `print(t)` refuses (its repr walks the struct). Member
  access (`t.strings`, `t.interpolations[i].value`) and subscript refuse by
  name in both emitters and in the literal-base pass
  (`formal/model/module.py`, which grouped `TstringLiteral` with
  `StringLiteral` and called `.strings` a bound string method);
  `formal/diagnostics.py::spelled` now spells a t-string literal as written
  instead of naming its node type.
- Proof generator (`formal/arm64_proof_gen.py`): the refusal remains, now
  truthful about why — the codegen builds a Template, but the `UInt64`
  model cannot step the extern constructors. The two fabrication holes
  beside `_expr_go` are closed the same way: `_expr_go_t` no longer falls
  through to `(0 : UInt64)` and `_expr_ast` no longer falls through to
  `MojoExpr.int 0` for a `TstringLiteral`.

Measured (both architectures, Mach-O, `prove=False` unless stated):
`t = t"n={n}"` bound, aliased (`u = t`), passed as an argument, returned
from a helper, and self-documenting `t"{n=}"` all build and run;
`t"{n:>{w}}"` refuses at build on both; alias printf `%s`, `len(u)`,
`u.strings`, `u + t` refuse by name on both while `u == t` builds and runs.
Tests: `test_formal_run.py` t-string rows PASS (118 pass / 0 fail in the
filtered run, including the new `tstring_used_as_a_value_builds_and_
evaluates_its_field` — the field's side effect runs and the Template is
truthy — `tstring_with_no_field_builds`, and the number/member/len/literal-
member refusal rows; the four pre-existing `%s`-position rows now expect the
Template-words refusal), and
`test_formal_call_proof_gen.py::test_a_tstring_is_refused_not_modelled_as_
its_placeholder_address` PASS (now also asserting `_expr_go_t`/`_expr_ast`
refuse). The whole `test_formal_call_proof_gen.py` file was not run to
completion: under the 8 GB memslot ceiling it breaches on an unrelated Lean
test (`TestUnsignedOffsetAccess`), a resource verdict, not a failure.

ELF, measured: `fmt="elf"` builds refuse at the bind audit on both
architectures with the constructors dangling. That is the pre-existing
container gap, not this change: there is no ELF build of `runtime/`
(`formal/build.py::runtime_library` returns `None` for `fmt != "macho"`),
so EVERY `mojo_*` word-shaped call is unprovided on ELF today, the printf
runtime helpers included. Building an ELF runtime is a container program
of its own; until it exists an ELF t-string refuses honestly at audit
rather than placeholder-building, which is the failure direction this
backend prefers.

Not done (renumbered):
1. Proof model: extern contracts for `mojo_template_new` /
   `mojo_interpolation_new` in `lib/Extern.lean` (as hypotheses — the
   machine model cannot step a `BL` out of the image), a Template-valued
   term in the `UInt64` model (or a model extension that can name one),
   then remove the three proof-gen refusals and replace
   `test_a_tstring_is_refused_not_modelled_as_its_placeholder_address`
   with the Done-when proof-level test.
2. Template member/`len`/`print` semantics: a lowering for
   `.strings` / `.interpolations[i].value` / `.expression` / `.conversion`
   / `.format_spec` (heap arrays → frame blobs, or direct struct loads with
   the runtime layout stated), and `print`'s repr walk.
3. ELF runtime container (above) — blocks the constructors on ELF, and
   every other runtime word call with them.

Integrator note, updated: the 24 stdlib files with t-strings (59 literals,
census above) now BUILD on Mach-O where the t-string is used as a value, and
REFUSE only at the text/member/len/print positions named above — the
build-vs-refuse baseline moves the other way from the second round, for
exactly those files.

### 2026-12-09 (fourth round): planning guide for the proof model — the blocker is a heap-object term, not a contract

Measured this round (no code changed, no tests run beyond reading):

- The proof model's value domain is `UInt64` words (`_expr_go`, `_str_addr_term`,
  `_known_string_length` in `formal/arm64_proof_gen.py`). A Template is a heap
  pointer to a `MojoTStrTemplate` (`runtime/fire_runtime.h:3087`: `char **strings`,
  `MojoTStrInterpolation **interpolations`, `int64_t count`). A word cannot name
  that object, so the model has nowhere to put a Template term. This is the real
  blocker; the extern contract is the easy half of it.
- The C constructors (`runtime/fire_runtime.c:20216`, `:20226`) differ from the
  Lean spec `mojo_template_new` (`lib/ProofLib.lean` ~L1026) in three ways the
  bridge must state, not assume: (a) they take `count` and read `count+1` strings
  and `count` interpolation POINTERS from caller arrays; (b) every string and
  expression is `strdup`'d, and a NULL string becomes `""`; (c) the result is a
  fresh `malloc`. So "the machine's Template" is a heap-layout fact, not a word.
- Precedent for the extern half: `lib/Extern.lean` `StrlenReturns` (structure
  over `Arm64State`: `ExternReturn` + argument + memory + result), consumed by
  `formal/arm64_proof_gen.py` through `RESULT_BEARING_EXTERNS` (L36, used at
  L15233) and `_gen_strlen_post_extern` (L14783, emitted at L15363). The strlen
  path models the RESULT as a word (`UInt64.ofNat n`), which is exactly what a
  Template pointer cannot be.

Implementation plan (the next round executes this; in order):

1. **Heap predicate, `lib/Extern.lean`** (new, no `sorry`): `TemplateAt (mem : Nat → UInt8)
   (addr : Nat) (t : Template) : Prop` — the struct at `addr` holds `count` =
   `t.interpolations.length`, the strings pointer's `i`-th slot points at a
   `cstring_at mem _ (t.strings[i])` run for `i ≤ count`, the interpolation pointer
   array's `i`-th slot points at an `InterpolationAt` record (value word, expression
   and format-spec `cstring_at`, conversion byte `Conversion` ↔ `0/'r'/'s'/'a'` via
   `conversionOfChar`'s inverse). Mirror `cstring_at_unique` with a `TemplateAt_unique`
   (same `mem`, same `addr` → same `t`), so a contract cannot name two Templates.
2. **Two contracts, as hypotheses** (`TemplateNewReturns s s' strs interps`,
   `InterpolationNewReturns s s' value expr conv spec`), in the `StrlenReturns` shape:
   `ret : ExternReturn s s'`, argument words (`x0..x2` for template_new;
   `x0..x3` for interpolation_new) equal the caller's array/string addresses,
   `args : TemplateAt`-style memory facts over the caller's arrays, and
   `res : TemplateAt s'.mem s'.x0.toNat (mojo_template_new strs interps)`. The result is a
   PREDICATE over memory, so the term the model names is `mojo_template_new strs interps`
   and the machine is linked to it only through `TemplateAt`. Theorems: the
   `_returns` lemma (`res`) and `…_unique` (two returns agree).
3. **Proof generator: a result that is a heap object.** Add `mojo_template_new` and
   `mojo_interpolation_new` to `RESULT_BEARING_EXTERNS`'s sibling set for OBJECT
   results (not words), and a `_gen_template_post_extern` next to
   `_gen_strlen_post_extern` (L14783) that states `<name>_post_extern_template` from
   the contracts above. The `_expr_go` / `_expr_go_t` / `_expr_ast` refusals stay until
   step 4 lands; the refusal message is rewritten to name the heap-term gap, not
   "the codegen builds a Template".
4. **Model term.** A `Template`-valued term over the extern result: the proof's `main_go`
   cites `mojo_template_new` (ProofLib) and the post-extern theorem gives
   `TemplateAt`. The `len`/member/print refusals (`TEMPLATE_KIND`, `formal/model/cfg.py`)
   are NOT touched by this step; a Template value compared with `==`/`is` to itself is
   the first shape this round may prove.
5. **Test (the Done-when)**: in `test_formal_call_proof_gen.py`, replace
   `test_a_tstring_is_refused_not_modelled_as_its_placeholder_address` with
   `test_a_tstring_value_proof_states_the_built_template` for `def main(n) -> Int:
   t = t"n={n}"; return 0`-shape source, asserting the generated proof text cites
   `mojo_template_new` and a `TemplateAt` post-call fact (text check), plus the
   `lean` check of that generated file under `python3 tools/memslot.py --gb 8`.

Stopping point and why: step 1 is a Lean structure with no consumer until step 3, so
it is landed together with 2 and 3 (structure first, then the proof leaves). Nothing
in steps 1–4 is started on this branch yet; the refusals still hold.

### 2026-12-09 (fifth round): the proof model HAS a Template domain — contracts, terms, chains; the arm64 full file for the with-field shape is blocked by a framework gap filed separately

The planning round's steps 1–4 are landed, plus the test. What each piece is,
measured where the measurement changed the shape:

- **`lib/Extern.lean` (steps 1–2, no `sorry`, compiles)**: `utf8ByteLen`
  (the image stores decoded text as UTF-8 bytes, so the `cstring_at` run
  length is the byte size, not the character count), `byteToChar` +
  `conversionByte` and their round-trip/injectivity lemmas (the struct byte
  and the model's `Conversion` cannot drift), `InterpolationAt` and
  `TemplateAt` — the heap predicates over `Nat → UInt8` memory at the
  `offsetof`-measured C layout (Template: strings@0/interps@8/count@16;
  Interpolation: value@0/expression@8/conversion@16/format_spec@24) — with
  the pointer fields as `UInt64` witnesses read back out of memory, because
  the constructors `strdup` and the record's pointers are copies' addresses,
  not the caller's. `CtorReturn` (the ALLOCATING return shape: callee-saved
  registers, `sp`, return address — memory is NOT preserved, which is why
  `ExternReturn.mem_same` is the strlen callee's fact and not this one's),
  `InterpolationNewReturns`, `TemplateNewReturns` (argument registers, the
  caller-array memory facts, and `res : TemplateAt s'.mem s'.x0.toNat
  (mojo_template_new strs interps)`), their `_returns` consequences, and the
  agreement lemmas. **The plan's `TemplateAt_unique` is not provable as
  stated and is not landed as one**: `cstring_at` pins run LENGTHS, not
  bytes, so two Templates whose texts have equal byte lengths and differ in
  content are both witnesses at one address. What IS landed is
  `interpolation_at_agrees` (value word, conversion, both runs' byte
  lengths — all exact, via `cstring_at_unique` at the struct's own pointer
  words) and `template_at_count_agrees` (the count, under the in-range
  bounds the C `int64_t` field assumes). Full field equality needs the
  predicate to pin each string's UTF-8 bytes — a content-pinning extension,
  named here as the remainder, not smuggled in as a false uniqueness.
  **Landed since (part 1):** `TemplateAt` and `InterpolationAt` pin the bytes
  (`cstringBytes_at`, which takes `cstring_at` for its length), and
  `cstring_bytes_unique`, `interpolation_at_agrees` (now over bytes) and
  `template_at_agrees` are proved. `template_at_agrees` states the conclusion
  over the pinned range (`i ≤ count` strings, `i < count` interpolations), not
  as `t.strings = t'.strings`, because the predicate pins nothing past the count.
- **Model side (step 4)**: a DEAD top-level t-string binding (`t = t"..."`
  whose `t` is never read) binds nothing in the word flow and is stated as
  a `Template`-valued model term — `def <fn>_template_<i> ... : Template :=
  mojo_template_new [...] [...]` — beside `<fn>_go`. The rule lives in
  `_bind_one` (the one binder all four fold/collector sites read), tagged by
  `_tstring_dead_bindings`; the field terms render through the same
  renderer the model uses (typed functions get the `t8u`-style width
  rendering — measured: `def f(n: UInt8)` gives
  `mojo_interpolation_new (t8u n) ...`). The template terms are emitted
  AFTER `<fn>_go` in the chunk list because the file's section header is a
  docstring and must attach to the first declaration. A READ of the binding
  still refuses, a VALUE-position t-string still refuses (the messages now
  name the new state), `_known_string_length` still answers None, and the
  AST bridge is omitted for any function with a t-string — `_ast_model_cannot_state`
  now probes for the t-string node, because the refusal it used to hide
  behind (`_expr_go`'s, at `go_defs`) is gone and an unprobed `_expr_ast`
  refusal escapes the `ast_def` build site as a build failure (measured:
  the field-less program refused on exactly that leak before the probe).
- **Machine side (step 3)**: `_gen_template_post_extern_chains` emits
  `<fn>_post_extern_template_<k>` per `mojo_template_new` site in the ENTRY
  function (range bounded by the next FUNCTION's label — not the next label
  of any kind: `main_sf1_ok` sits INSIDE the entry's code and cut the
  range to zero sites, measured): each interpolation call's contract at the
  machinery's own `<fn>_pre_<i>` state or the previous step's result, one
  `arm64_exec_go_exit` stepping hypothesis per call (image instructions the
  model steps; a segment carrying any OTHER extern call is skipped with a
  NOTE), then the template contract, concluding
  `TemplateAt s_ret.mem s_ret.x0.toNat (<fn>_template_<k> ...)` by
  `exact h_T.res`. The site-to-term mapping is gated three ways (count
  equality, segment purity, intern table) because the emitter publishes no
  link from a `BL` to its t-string; a site that fails a gate is skipped,
  never mapped by guesswork. The two frame addresses stay theorem binders
  (X29-relative, emitter-internal offsets). `import Extern` is emitted
  whenever a chain is.
- **x86_64**: the shared model generator emits the same `Template` terms,
  the full proof generates for the exact Done-when source, and the file
  carries a NOTE: the machine-side tie is arm64-only until an X86State
  contract exists (named remainder).
- **Test**: `test_a_tstring_is_refused_not_modelled_as_its_placeholder_address`
  is REPLACED by `test_a_tstring_value_proof_states_the_built_template` in
  five layers (value-position refusals unchanged; the model's Template term
  + dropped word flow; the x86_64 full proof; the field-less arm64 full
  proof LEAN-CHECKED with 0 sorries; the with-field arm64 chain Lean-checked
  over stub pre-states). All five pass; the lean checks are content-cached.

Measured (all under `tools/memslot.py`, arm64 Mach-O):
- `lib/Extern.lean` compiles; every library olean builds (the build peaks
  9.6 GB — the suite's own `prooflib` class is `module`/24 GB; the task's
  8 GB ceiling kills it, which is a measurement about the ceiling, not the
  change).
- field-less `t = t"abc"`: full arm64 proof, 3289 lines, `import Extern`,
  `main_post_extern_template_0`, **Lean accepts it, 0 sorries**.
- with-field chain (the Done-when source): the chain theorem cites the
  interned addresses (`"n"`/`""` from `str_addrs`), the hypothesis chain
  (`h_i0` → `hstep0` → `h_T`), and **Lean accepts it over stub pre-states,
  0 sorries**.
- with-field x86_64: full proof generates, the `Template` terms are in it,
  Lean accepts it (its 2 sorries are the file's documented trust
  boundaries).
- typed `def f(n: UInt8)`: the `Template` term renders the field at the
  declared width.

**Not done — and why the doc stays**: the Done-when's arm64 half for the
exact with-field source was blocked by a PRE-EXISTING framework limit that
is not this bug's: two out-of-image calls in one entry were refused ("ONE
halt address cannot discharge them"), measured on master with two `print`s.
That refusal is lifted by commit 4bc6a8084 (one halt address at the first
out-of-image call; the later calls are stated as their own `BL` steps), so
the with-field FULL arm64 file now generates with its chain theorem and no
sorry in its text (its Lean typecheck is not yet run here). Remaining: the
x86_64 machine tie for the WITH-FIELD shape (the per-call steps between
`mojo_interpolation_new` calls over `X86State`; the X86State constructor
contracts and the field-less x86 chain landed in `-part2`), typed/nested-binding
breadth, and the round-3 list's ELF runtime container.

## Done when

A `def main(n) -> Int` program with `t"n={n}"` used as a value gets a proof
generated on both arm64 and x86_64 whose model term is the Template the machine
builds (not the placeholder address), and the t-string refusal test
`test_a_tstring_is_refused_not_modelled_as_its_placeholder_address` is replaced
by that test. Until then the refusal guard is the honest state.

**Status of the Done-when as of the fifth round**: x86_64 ✓ (full proof, the
model term is the Template); the test is replaced ✓; arm64 PARTIAL — the
field-less shape generates a full Lean-checked proof and the with-field
shape's chain theorem is Lean-checked, but the with-field FULL arm64 file is
blocked by the separately-filed two-out-of-image-calls limit, so the
refusal-guard-is-honest clause still governs that one shape's full file.

**Status of the Done-when as of the seventh round**: MET, on its own words.
The arm64 PARTIAL above is stale: the two-out-of-image-calls limit was lifted
(4bc6a8084), and layer 6 of
`test_a_tstring_value_proof_states_the_built_template` generates the
with-field FULL arm64 file and Lean-checks it with 0 sorries — both shapes
full-filed. x86_64 keeps ✓ as measured in the fifth round (full proof, the
model term is the Template); its with-field MACHINE-side tie is part5, breadth
beyond the Done-when's words, which ask for the generated proof and the model
term, not the machine tie on both architectures. The refusal test is replaced ✓.
The doc stays open for the remainder the parts do not carry (the seventh
round's Status entry lists them with their blockers), not for its Done-when.

### 2026-12-09 (sixth round): replanned into easy parts

This doc is at `hard`, which the pool cannot serve, so the remaining work is
split (see the SPLIT line at the top):

- `-part1`: pin each Template string's UTF-8 content in `TemplateAt` (Lean), so
  full field equality is provable.
- `-part2`: x86_64 machine-side constructor tie (X86State contract and the
  post-extern chain).
- `-part3`: arm64 `t.strings[i]` read (build and evaluate, no refusal).
- `-part4`: arm64 `t.interpolations[i].value` and `.expression` reads (depends on
  part 3's loader).

Deliberately NOT parted, and still open here: `print(t)` repr walk; arm64 and
x86_64 reads of `.conversion` and `.format_spec` (refused by name, honest);
the x86_64 mirror of part 3 and part 4's member reads. ELF runtime build is filed
on its own (ELF runtime library missing for `mojo_*` calls, fixed 2026-12-17), not as a part, because
it is a container program. The arm64 with-field full file was blocked by the straight-line two-call refusal,
which commit 4bc6a8084 lifted (see the Not done paragraph above).

### 2026-12-10: parts 3 and 4 landed (arm64 emitter)

- `t.strings[i]` (name-bound and literal base) lowers on arm64: Template pointer,
  then the `strings` word at 0, then element `i` at `8*i`. A name-bound literal
  index is checked at run time against the struct's `count` word (exit 1, the
  shared out-of-range message); a literal base past its own parts is refused at
  compile time (`template_index_refusal`).
- `t.interpolations[i].value` (offset 0) and `.expression` (offset 8) lower the
  same way. The offsets are the `MojoTStrInterpolation` layout in
  `runtime/fire_runtime.h` and `lib/Extern.lean` (`InterpolationAt`), which agree.
- Shared pass `refuse_member_reads_through_a_literal_base` (`formal/build.py`)
  now exempts only `(t"...").strings` / `.interpolations` when it is the object
  of a subscript; the bare literal member is still refused there, and the arm64
  emitter refuses every other Template field read by name.
- Tests: `test_formal_run.py` rows `tstring_strings_*`,
  `tstring_interpolation_value_and_expression_build_and_evaluate`, and the
  `tstring_member_*` refusals (`.conversion`, `.format_spec`, bare `.strings`,
  bare `.interpolations[i]`, literal index past count).

Still open here: the x86_64 mirror of these reads (x86_64 still refuses every
Template field read by name, with the same text, so the refusal rows agree);
`print(t)`; `.conversion` and `.format_spec` stay refused on both architectures.
The proof generator's member refusal is unchanged.

### 2026-12-10 (seventh round): replanned again — parts 5, 6, 7 carry the remaining work

Parts 1-4 all landed and their docs are deleted (1: UTF-8 byte pinning,
0c68f4f8c; 2: the field-less x86 tie, 3c6440635; 3+4: the arm64 member reads,
900a428c2). The previous SPLIT line said "none open" while naming the
with-field x86 tie as remaining; this round parts the rest of the open work
into three easy docs (see the SPLIT line at the top), each with its own
runnable Done-when test, and records the unparted remainder with the blockers
measured this round.

The parts:
- `-part5` (landed 2026-12-10, doc deleted): the x86_64 WITH-FIELD
  machine-side tie — the previous SPLIT line's remaining item. Measured at
  split time: every piece it needed existed — the `CtorReturnX86` /
  `InterpolationNewReturnsX86` / `TemplateNewReturnsX86` contracts
  (lib/X86.lean L3856-3888, System V `x86CallView`), `x86_exec_go_exit` and
  its step lemmas (L3560-3605), the `<fn>_code` def the x86 generator emits
  (formal/x86_64_proof_gen.py L97), and the shared site gating
  (`arm64_proof_gen._template_chain_sites`, L17890). What was missing was
  only the renderer: `_gen_template_post_extern_chains_x86` gave sites with
  interps a NOTE. The landed chain mirrors the arm64 `_template_chain_text`
  shape over `X86State` (states are binders because x86 emits no
  `<fn>_pre_<i>` defs); `TestX86TemplateTie::
  test_x86_with_field_template_is_tied_and_lean_checked` is its Done-when,
  Lean-checking the with-field x86 file at the field-less test's two
  trust-boundary sorries.
- `-part6`: the x86_64 MIRROR of the arm64 member reads (900a428c2):
  `t.strings[i]`, `t.interpolations[i].value`, `.expression`. x86 refuses
  every Template field read by name today (the two "arm64 twin" refusal arms,
  formal/x86_64_codegen.py L8070 and L10000); the part routes the five
  answered tstring rows through the both-arch runner and mirrors arm64's
  acceptance set exactly, in both directions.
- `-part7`: the `.format_spec` read on both architectures — the `char *` at
  offset 24, the same shape as `.expression` (arm64 extends the 900a428c2
  loader; x86 rides part6's mirrored loader, so part7 depends on part6 for its
  x86 half). Replaces the `tstring_member_format_spec_is_refused` row with a
  build row; `.conversion` stays refused (below).

NOT parted, with the blockers measured this round (host CPython 3.15.2, so
the next round does not re-derive them):
- `.conversion` reads: CPython gives `None` for `{n}` and the single-char
  string `'r'` for `{n!r}` (conversion is `!conv`; measured: `t"n={n:r}"`
  puts `'r'` in format_spec and leaves conversion `None`), and the
  interpreter matches (prints `None` / `r`). The C struct holds ONE char byte
  at offset 16 (0 = none) with no NUL-terminated string behind it, so a
  CPython-matching read is a run-time None-or-str choice the word flow cannot
  statically type — a semantics decision plus a small emitter program, not a
  field-read extension. Not easy-sized; a decision is needed first.
- `print(t)` repr walk: CPython renders
  `Template(strings=('n=', ''), interpolations=(Interpolation(10, 'n', None, ''),))`
  — per-type value reprs, quoted string chunks with escapes, the
  None-or-char conversion union. A rendering program on the emitters, not a
  field read; the sixth round left it unparted and this round agrees.
- The proof generator's member refusal: a proof stating `t.strings[0]` needs
  a heap-read model domain — the strings array holds `strdup` copies at
  run-time-allocated addresses, which `TemplateAt` pins as memory predicates,
  not static words, and the `UInt64` word flow has no heap-read term.
  Research-scale Lean work, not easy-sized.
- Typed/nested-binding breadth: the chain gates refuse non-dead-top-level
  bindings by design ("no chain is emitted rather than one mapped by
  guesswork", `_template_chain_sites`); widening them is the same breadth
  question, not a part.
- The ELF runtime container stays filed on its own at
  (ELF runtime library missing for `mojo_*` calls, fixed 2026-12-17), not as a part (container
  program), as the sixth round decided.

### 2026-12-12 (eighth round): `.conversion` reads as text on both architectures; the None-sensitive questions refuse by name

The seventh round left `.conversion` unparted as "a semantics decision
plus a small emitter program". Measured this round, the decision was
already taken by the compiled path and is now the formal path's too:
`mojo_interpolation_conversion_str` (`runtime/fire_runtime.c`:22998)
spells the byte at offset 16 as the literal text `None` or the
one-character string, and the gimple lowering routes this member
through it typed `char *` (`mojo/backend_gimple/emit_exprs.py`:4359).
CPython renders the same two values `None`/`r` for the same fields
(measured on this host), so the text reading is exact wherever the
value is RENDERED or compared as a string.

Landed, both architectures:
- `_emit_template_field` (arm64 and x86_64) gains the `conversion`
  arm: the record pointer goes to `mojo_interpolation_conversion_str`
  (`M.TSTRING_CONVERSION_HELPER`) and its `char *` is the read's word.
  No word is loaded at offset 16 (byte plus padding). `_template_field_kind`
  answers `STR_KIND` for it, as for `.expression`.
- The None-sensitive questions refuse by name instead of answering
  from the spelling, via the shared `template_conversion_refusal`
  (`formal/model/strings.py`): truthiness (any `if`/`while`/ternary/
  `not`/`and`/`or` site, through `_emit_truthy_word`), comparison
  against `None` (`is`/`is not`/`==`/`!=`) and against the string
  `"None"` (its own spelling, strcmp-equal only by accident), `len()`,
  and every non-`%s` printf conversion (new
  `printf_conversion_value_refusal` hook in `printf_format_refusal`).
  A name bound from a conversion read (or an alias, or a walrus)
  carries the same refusals via the `_conversion_vars` mark
  (`_note_binding`, both backends — the `_fd_vars` shape), while
  `%s`, `print` and string `==` still take it through `_expr_str_kind`.
- `_runtime_word_calls` (`formal/build.py`) gains the structural scan
  arm that puts the helper on the link line, the build shape's twin.
- `template_member_refusal` / `template_subscript_refusal` texts no
  longer claim the subscripted reads are unlowered.
- Tests: `tstring_member_conversion_is_refused` replaced by four
  both-arch answered rows (`_none_and_char` → `[None][r]`,
  `_on_literal` → `[s]`, `_via_name` → `[a]`, `_equals_its_char` →
  `10`, all in `both_arch_names`) and five refusal rows
  (`_number_conversion_`, `_truthiness_`, `_is_none_`, `_len_`,
  `_none_string_compare_is_refused`), beside the surviving bare-field
  and `%d`-of-Template refusal rows.

Measured this round and NOT changed (pre-existing, for triage):
`printf("%d", "ab")` and `%d` of `.expression` build on master and
print the pointer's low bits (arm64 and x86_64 answering different
numbers). `%d` of `.conversion` specifically is now refused above;
the general `%d`-of-a-string hole is a separate cluster.

Still open here, after parts 6/7 (code on master; their doc deletions
ride the sibling branches): `print(t)` — `mojo_template_repr` already
spells it as CPython does; the formal program is the `TEMPLATE_KIND` arm of `print_call_spelling`
(`formal/model/builtins.py`) answering a wrapper operand both
`_emit_expr` arms call the helper for (the `FloatPrintOperand`
precedent), plus a `_runtime_word_calls` arm; the proof generator's
member refusal (heap-read model domain, research-scale, above);
typed/nested-binding breadth; the intermediate-name conversion shape
(`i0 = t.interpolations[0]; i0.conversion` — the loader is the
direct shape only, as for `.value`/`.expression` today); conversion
values flowed through a call, a container or a frame field (provenance
lost, the `_fd_vars` boundary); string methods, subscript and
containment on conversion text; and the ELF container's own doc.

### 2026-12-12 (ninth round): `print(t)` renders through the runtime repr on both architectures

Measured first, both backends: `print(t)`, `print(literal)` refused
by name (`template_print_refusal`), and so did the neighbouring
doors — `printf("%s", t)` (Template text refusal), `print(str(t))`
(str type-constructor refusal), `print(f"{t}")` (%d-of-Template in
the f-string lowering), `print(repr(t))` (bind audit: `repr` nothing
provides). Only the first is this round's; the rest stay refused and
are named below.

Landed, both architectures:
- `print_call_spelling`'s `TEMPLATE_KIND` arm answers a
  `TemplatePrintOperand` (the `FloatPrintOperand` shape, minus
  index/position: the helper allocates its answer, so no caller
  buffer exists to number) instead of raising; `template_print_refusal`
  is deleted with its only caller.
- Both `_emit_expr` walks gain the wrapper arm beside the float one:
  evaluate the Template, call `mojo_template_repr`
  (`M.TSTRING_REPR_HELPER`), leave its fresh `char *` for the
  printf's `%s`.
- `_runtime_word_calls` gains the conjunction scan (`print` call
  somewhere AND a t-string literal somewhere → the helper on the
  link line), superset by the scan's stated design.
- Spelling: CPython's, from the runtime's one helper
  (`test_tstring_gimple.py`).
- Tests: five both-arch answered rows in `both_arch_names`
  (`tstring_print_template_builds_and_evaluates`,
  `_char_and_spec_…`, `_no_field_…`, `_on_literal_…`,
  `_mixed_operands_…` with `sep`/`end`), the `%s`-of-Template refusal
  pinned beside them (`tstring_printf_text_of_template_is_refused`),
  beside the eighth round's conversion rows and the surviving
  bare-field/`len`/`%d` refusals.

Still open here: the proof generator's member refusal (a proof
stating `t.strings[0]` or `print(t)` needs the heap-read model
domain — research-scale, above; `print(t)` at the proof level is
that same domain, not a new one); typed/nested-binding breadth;
the intermediate-name and flowed-provenance shapes for conversion
(eighth round list) and for print (a Template arriving with no
literal in the program — parameter, struct field — reaches no
scan arm and refuses at the bind audit until a provenance reader
exists); `str(t)`/`repr(t)`/`f"{t}"` spellings of a Template (each
refused today by a generic door, measured above, none widened
here); string methods/subscript/containment on conversion text;
and the ELF container's own doc. The doc's Done-when (fifth round)
remains met; it stays open for this remainder.

### 2026-12-12 (tenth round): proof-generator readback for gated member reads + print(t)

Measured first, proof level (both backends): a dead binding proves;
every read shape — `t.strings[0]` in a printf, `print(t)`,
interpolation `.value`/`.conversion` reads, an identity read —
refused at the binding fold with the value-position refusal, though
both folds skip an `ExprStmt` printf/print call whole and never
evaluate its arguments.  The heap-read domain the seventh round
called research-scale turns out to have a narrow, honest landing
through that skip:

Landed:
- `lib/Extern.lean`: `template_strings_read` and
  `template_interpolation_read` — sorry-free projections of
  `TemplateAt` (the strings-array pointer word, the slot word, the
  `cstringBytes_at` run; the interpolations-array pointer, the
  record word, the `InterpolationAt` record).
- Generator analysis `_tstring_readback_bindings`: a top-level
  t-string binding whose EVERY read is gated — a direct member read
  (`strings[i]`, `interpolations[i].value`/`.expression`/
  `.format_spec`/`.conversion`, literal index in range) or the
  Template itself, inside a printf/print ExprStmt.  Tagged like a
  dead binding (`_bind_one` drops it from the word flow, both
  models, collectors included), termed by the existing plan (the
  constructor chains compose unchanged — the count gate now counts
  dead-or-readback bindings), plus one arch-neutral readback
  theorem per site (`<fn>_template_read_<k>_<r>`): GIVEN `TemplateAt`
  for the model term at an arbitrary memory/address (instantiate
  with the chain's conclusion at the returned state), THEN the
  loaded words and runs, proved by the Extern projections — no
  `sorry`.  A `.conversion` site states the struct byte through
  `conversionByte` (the helper's `char *` answer is out of the
  image); a `print` site states the `TemplateAt` fact itself.
  Index bounds are proved by unfolding the Template def and
  `mojo_template_new` to a numeral length first (`decide` alone
  refuses: free variables in the bound's type — measured).
- Measured end-to-end after: x86_64 proves the name-bound read
  shapes fully (generation + Lean, readback theorems included).
  arm64 proves `print(t)` and literal-base reads, but a NAME-BOUND
  member read stops at the universal theorem's CFG walk
  ("CFG decomposition unsupported"): the runtime bound-check branch
  is codegen-invented (no source condition for the walk's fact
  machinery) and sits after the constructor BLs.  Controls measured
  this round: a string subscript's bound check and a literal-base
  template read both pass the same walk on arm64 — the refusal is
  specific to an invented branch past out-of-image calls, a
  pre-existing walk limit now exposed by (not caused by) the
  readback wiring.  The model, readback and chain layers all
  generate on arm64; only the universal walk refuses, and the new
  test pins that refusal by name so the walk fix fails it loudly.
- Tests: `test_a_tstring_member_read_is_stated_as_a_readback` in
  `test_formal_call_proof_gen.py` (analysis+plan text for all six
  gated shapes, ungated via-name/identity refusals preserved,
  x86 full generation, arm64 print-only full generation, the arm64
  walk refusal pinned, and a Lean check of the readback theorems
  themselves — run, not skipped, this round); the dead-binding
  Done-when test and the 24-row t-string set from rounds 8–9
  re-run green.  (`test_formal_run.py` CASES are `--no-prove` by
  design, so the proof pin lives in the proof-gen test, the
  precedent the dead-binding Done-when set.)

Still open here, in order: the arm64 universal walk for
codegen-invented bound branches after out-of-image calls (above);
the proof generator's remaining member domain — value-position
reads (bound to a name, returned, compared: identity included),
literal-base reads as model terms, and the conversion helper's
`char *` contract at proof level; typed/nested-binding breadth;
provenance-less Template arrivals; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-13 (eleventh round): the arm64 walk proves name-bound reads; literal-base reads term like bindings

The tenth round's arm64 walk refusal, traced to its single locus:
`_gen_universal_e2e_cfg`'s `halt_only` guard refused on ANY
CFG-reachable trap block.  The halt statement is "the run REACHES
the first out-of-image call" — a bounded stop AFTER that call
cannot falsify it (the model answers `none` at the call), but raw
CFG reachability counted it.  Controls measured first: a string
subscript folds its bound check away (no branch — not a control
for this shape at all), a literal-base template read has no
runtime branch, and a divide-by-zero trap BEFORE any call still
refuses after the fix (pinned in the test).

Landed:
- `_cfg_pre_bl_reachable_indices` (`formal/arm64_proof_gen.py`):
  the reach set a run executes before its first `bl` block (bl
  blocks entered, not expanded; trap blocks likewise).  The
  `halt_only` guard now refuses only on a trap start in THAT set —
  a live trap before any call still refuses, unchanged; the
  template bound-check stop after the constructor calls no longer
  does.  Measured: name-bound `strings[i]`/`.conversion`/`.value`
  reads now prove on arm64 (exit 0, Lean-checked by the build),
  joining x86_64.
- Literal-base gated reads term like bindings: the plan scans
  top-level printf/print ExprStmts for direct literal-base member
  reads (`_tstring_literal_reads`, the same gated matcher with the
  literal as base) and emits a `Template` term plus readback
  theorems per literal occurrence, in encounter order — the order
  the constructor BLs occur, which is what the chain's site gates
  count (a dirty segment still skips its chain with a NOTE).
  Nested-statement literals are not collected (top-level only,
  the bindings' restriction); the count gate keeps that honest.
- The readback test's pinned arm64 refusal flips to proved on
  both architectures (name-bound and literal-base), with the
  div-by-zero guard layer keeping the walk's genuine-refusal half
  pinned.  The dead-binding test and the 24-row t-string set
  re-run green (144 PASS/0 FAIL); the readback Lean layer ran.

Still open here, in order: value-position member reads at proof
level (bound to a name, returned, compared — the go model carries
no heap word for a loaded pointer, so this needs a memory-carrying
model extension, not another gated shape); the conversion
helper's `char *` contract at proof level (a `CallView` contract
for `mojo_interpolation_conversion_str` plus a chain kind for its
BL sites — the readback today states the struct byte); nested-
statement literal reads; typed/nested-binding breadth;
provenance-less Template arrivals; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-13 (twelfth round): value-position `.value` reads term at proof level, both backends

Measured first (proof level, both backends): `x = t.interpolations[0].value`
and `return t.interpolations[0].value` refused at the binding fold;
`printf("%d", t.interpolations[0].value + 1)` already proved
(ExprStmt-gated); via-name `strings[0]`/`.conversion` loads refused
and stay refused.  The asymmetry is the semantics: an interpolation's
`.value` word IS the field expression's value, whose model term the
plan already renders — the loaded pointer words for the text fields
are strdup copies' addresses no term names.

Landed (structure following the existing patterns, no parallel
mechanism):
- Analysis: a `.value` read in ANY position is now a gated site for
  its binding (recorded beside the printf/print sites); every other
  member kind in value position stays ungated, as does any bare use
  of the Template as a word.  Literal-base `.value` reads collect
  the same way by node identity.
- Model: a readback binding binds a SENTINEL term instead of
  nothing (`_bind_one`, both folds + collectors); the plan registers
  its infos on the scope (`tstring_templates`/`tstring_literals`,
  keyed by model — typed and untyped terms differ).  `_expr_go` and
  `_expr_go_t` gained gated `.value` arms answering the field's own
  term from that registration; the Var arms refuse the sentinel by
  name, so a Template read as a word still has no term.  The
  condition collectors run the plan on their own scope (production
  universal generation reaches them with a fresh scope the plan
  never saw — measured traceback).
- En route, a pre-existing typed-fold bug: `_stmts_go_t` recursive
  calls dropped `scope` (only its TryStmt arm threaded it), so any
  scoped rendering past the first statement was scopeless.  Threaded
  through all four recursive calls, matching the untyped fold.
- Return-position on arm64: generation succeeded but the
  given-callee-returns theorem was FALSE as stated (its concrete
  continuation loads the heap record the constructors wrote, which
  the pre-call state's memory does not have).  `_gen_extern_test`
  now scans the continuation to its RET and, on finding a load
  through a non-frame base, omits that one theorem with a NOTE
  (the chain/readback/universal layers are unaffected; frame loads
  stay concrete-exact and keep the theorem).
- Tests: readback test gains layer 6 (value-position analysis,
  both-arch generation for via-name/return/literal `.value`, the
  arm64 suppression pinned by its NOTE text, via-name
  strings/conversion refusals preserved in layer 2); dead-binding
  test, walk neighbours (overflow guard, if/else merge) and the
  24-row set re-run green (144 PASS/0 FAIL), Lean layers run.

Still open here, in order: the conversion helper's `char *`
contract at proof level (a `CallView` contract for
`mojo_interpolation_conversion_str` plus a chain kind for its BL
sites — the readback today states the struct byte, and a
value-position conversion load has no model word); nested-
statement literal reads; typed/nested-binding breadth (the
typed `.value` arm exists but typed breadth beyond width-rendered
fields is unmeasured); provenance-less Template arrivals;
`str(t)`/`repr(t)`/`f"{t}"` spellings; conversion-text string
methods/subscript/containment; and the ELF container's own doc.
The doc stays open for this remainder; its Done-when remains met.

### 2026-12-13 (thirteenth round): the conversion helper's `char *` contract ties conversion reads at proof level

Measured first: gated printf `.conversion` reads proved with a
readback stating only the struct byte — nothing tied the helper's
returned `char *` (what printf actually prints) to the model; a
via-name conversion load and a returned conversion both refused
at the fold, both backends.

Landed, following the constructor contracts' shape:
- `lib/Extern.lean` / `lib/X86.lean`: `conversionText` (the
  helper's spelling per `Conversion`) and `ConversionStrBody`
  over `CallView` — argument word is the record address, the
  record there is the model's interpolation, the result word
  points at the conversion text run — with `ConversionStrReturns`
  / `…X86` wrappers (body only: the helper allocates nothing, so
  there is no return-shape field to state) and consequence theorems.
- Generator chain kind `_conversion_chain_sites` (shared gates:
  site count must equal the plan's conversion-read count; the
  segment from this binding's `mojo_template_new` site to the
  helper site must carry no other extern call) and per-arch
  renderers emitting `<fn>_post_extern_conversion_<k>`: GIVEN
  `TemplateAt` for the model term (instantiate with the template
  chain's conclusion), GIVEN the stepped loads (`hstep`), and
  GIVEN the helper per its contract, THEN the returned word
  points at the text — proved by `exact h_conv.res`, no `sorry`.
  Emitted beside the Template chains on both backends (same
  `import Extern` gate; byte-identical empty otherwise).
- Value-position via-name conversion loads: the binding carries a
  conversion SENTINEL (intercepted in `_bind_one`, not the
  renderers — a direct value-position read keeps refusing), the
  Var arms refuse it by name on any use the folds actually
  evaluate (return, arithmetic, conditions on the binding), and
  printf/print renderings — skipped by both folds — prove with
  the contract theorem as the tie.  Typed wrap cannot smuggle
  the sentinel past (`in` check at both Var arms).
- Tests: readback test layer 7 (gated + via-name conversion
  generation both arch with contract theorem present, return
  refusals pinned direct and via-name, full-file Lean check);
  dead-binding test, walk neighbours and the 24-row set re-run
  green.

Still open here, in order: nested-statement literal reads
(top-level only today; the chain count gate keeps a nested
literal's constructor site from silently mapping); typed/nested-
binding breadth beyond width-rendered `.value` fields;
provenance-less Template arrivals; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment
(the sentinel refuses those by name today); and the ELF
container's own doc.  The doc stays open for this remainder; its
Done-when remains met.

### 2026-12-13 (fourteenth round): nested literal reads emit today; the arm64 limits are the walk's and the loop layer's, measured template-independent

Measured first (proof level, both backends): a literal read in a
try body proves on both; in an if arm it proves on x86_64 and
refuses on arm64 at the universal walk's two-path call boundary;
in while/for bodies it refuses at the loop layers.  Non-template
controls measured the same round refuse IDENTICALLY (a plain
printf in one if arm; a plain counting while loop) — every one of
those refusals is a pre-existing walk/loop limit, not a readback
gap: the literal scanner already recurses statement bodies, so
nested literal Templates term and read back wherever the layers
above them admit the program (correcting the eleventh round's
"top-level only" — that was the binding restriction, and literal
collection was never statement-outer).

Landed:
- The while-body fold now skips ExprStmt body statements (they
  change no loop state; both folds skip call statements whole
  everywhere else): a while body containing a printf — plain or
  a literal Template read — generates its model instead of
  refusing "not a straight-line run of bindings".  Measured:
  lit_while proves on x86_64 (run `[n=][n=]`), plain_while
  unchanged there; arm64 still refuses at its loop-invariant
  layer for the plain counting loop too (pre-existing).
- Readback test layer 8 pins the nested shapes: try (both arch,
  generation + readback present), if (x86 proved; arm64 pinned
  two-path refusal), while (x86 proved; arm64 pinned refusal),
  and a unit pin that an effect-only for-range body still refuses
  by name at the model (the accumulator pattern is the only
  for-range shape stated; widening it is a loop-model programme,
  not a literal one).

Still open here, in order: the arm64 universal walk's two-path
limit for single-arm calls (a plain printf in one arm refuses
the same way — the walk programme, not this bug's); effect-only
for-range bodies in the shared model; nested-statement BINDINGS
(a t-string bound inside a branch/loop keeps the fold refusal —
the analysis is top-level by construction); typed/nested-binding
breadth beyond width-rendered `.value` fields; provenance-less
Template arrivals; `str(t)`/`repr(t)`/`f"{t}"` spellings;
conversion-text string methods/subscript/containment; and the
ELF container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-13 (fifteenth round): nested-statement bindings term and read back; arm64 two-path boundary recorded, not widened

(1) Arm64 two-path, re-measured on this tree: a plain
`printf` in one if arm refuses identically (`_two_path_call_terminals`
in `generate_arm64_proof` — the disjunction exists only for the
two-arm shape with a terminal per arm; a single-arm call needs a
new terminal shape in the universal generator, a programme of its
own, not a gate tweak).  Recorded here as that programme's
boundary and NOT widened this round; the pinned refusal stands.

(2) Nested bindings landed, following the round-5 pattern:
- Analyses recurse: `_tstring_all_bindings` collects binding
  statements at any nesting in encounter order with per-name
  binding counts; dead/readback eligibility now requires exactly
  ONE binding of the name anywhere (the scope registration is
  keyed by name).  `_name_read_in` skips the binding subtree at
  any depth (a nested dead binding was previously miscounted as
  read by its own target).
- Readback sites are encounter-ordered with a seen-binding gate:
  a read before the walk passes the binding (earlier arm, loop
  condition) is ungated, however gated its shape.
- The plan consumes one interleaved event walk per top-level
  statement (nested bindings + literal reads in BL order);
  field terms render in the env at the containing statement, so
  a field naming a branch-local refuses at render, honestly.
  Chain/conversion gates are unchanged and protect the order.
- The while fold no longer carries a Template sentinel as loop
  state (measured leak: sentinel emitted as a loop-helper
  argument); sentinels are filtered from the fold's resulting env.
- Measured end-to-end: try-nested bindings (read and dead) prove
  on BOTH backends with chains emitted; if-nested binds prove on
  x86_64 (arm64 keeps the two-path refusal above); while-nested
  binds prove on x86_64 (arm64 keeps its loop-layer refusal,
  identical for plain loops).  Ungated nested reads (via-name
  strings load) still refuse at the fold, pinned.  Tests:
  readback test layer 9; dead-binding, walk neighbours and the
  24-row set re-run green, Lean layers run.

Still open here, in order: the arm64 two-path walk shape (above —
its own programme); effect-only for-range bodies (the accumulator
pattern is the only stated for shape; a body that only prints
refuses by name at the model, pinned in layer 8); typed/nested-
binding breadth beyond width-rendered `.value` fields;
provenance-less Template arrivals; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-13 (sixteenth round): the single-arm terminal shape lands (plain control proves); effect-only for-range bodies term

(1) Arm64 single-arm, attempted boundedly and landed for the
trap-free shape: `_two_path_call_terminals` now also accepts
exactly ONE out-of-image call whose single source selection gates
it on one arm, PROVIDED no live trap stop is reachable in the
entry (`_reachable_trap_stop` — the bound-check stop of a
name-bound Template read is live, so those shapes keep the refusal
below, by name).  The second terminal is the return: the ordinary
universal walk of the call-free arm under the selecting premise
(`forced_branch`, the pivot the two-arm shape already had), riding
the function's own name so its value flow cites the real `main_go`.
The disjunction machinery is shared, generalized by terminal kind
(`main_call_or_return`; call disjunct reachability, return
disjunct model value), and both caller boundary notes conditionalize
on it.  Measured: the plain single-arm control (`if n > 0:
printf("x")`) PROVES on arm64 where it refused before (Lean layers
run, run output verified); the two-arm shapes and walk neighbours
re-run green.  Precise remaining boundary: a live trap stop on
either arm (Template bound checks are the measured case) still
refuses at this gate — closing a trap arm inside a forced walk is
the trap-block programme named in the refusal at
`generate_arm64_proof` (bugs/FORMAL_integer_overflow… step 2),
recorded here rather than widened blindly.

(2) Effect-only for-range bodies: `_effect_only_range_loop` gates
the shape (range bounds Int/Var, body ExprStmt/Pass only — the
forms both folds skip whole), and both folds term such a loop as
its continuation.  Measured: a literal read in a for body proves
on x86_64 (run `[n=][n=]`); arm64 still refuses at its loop-
invariant layer (UNKNOWN verdict, identical for a plain counting
loop — pre-existing).  Tests: readback layer 8's for-range pin
flips to proved (x86 generation + readback present; arm64 pinned
refusal), layer 8 gains the plain single-arm arm64 pin, layer 9
and the dead-binding/neighbour/24-row sets re-run green.

Still open here, in order: the trap-arm terminal in forced walks
(above — its own programme, the walk's); typed/nested-binding
breadth beyond width-rendered `.value` fields; provenance-less
Template arrivals; `str(t)`/`repr(t)`/`f"{t}"` spellings;
conversion-text string methods/subscript/containment; and the
ELF container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-13 (seventeenth round): generalized single-arm acceptance (any count, one selection); effect-only for-range proved on x86_64

(1) Trap-arm, attempted boundedly and landed for the post-call
trap shapes: `_two_path_call_terminals` now accepts ANY number of
out-of-image calls when every call is selected by the SAME single
source edge (checked by first-call MUST selection plus
edge-removal reachability for later calls — the MUST analysis
treats `bl` as terminal, so later calls read back empty through
it), gated on no live trap stop reachable WITHOUT passing a `bl`
(the pre-BL reach the halt guard already reads).  Terminals: the
FIRST call's reachability (the halt every single-call statement
stated) and the return; both disjuncts restate their exact
`none`-arm form (`_trap_stop` weakens either to `True` — measured
on the bound-check shape, where each form mismatched in turn
before this).  Measured: plain single-arm control still proves;
a literal Template read in one arm now PROVES on arm64; a
name-bound read in one arm now PROVES on arm64; a divide-by-zero
trap before any call still refuses by name (the pre-BL gate —
pinned in layer 5).  What remains of the trap-arm programme,
precisely: a trap arm the forced walk must CLOSE at the trap
itself (stop before the first call on the selected path, or a
trap on the return arm) — the disjunction's terminals walk past
traps (halt-before, trap-after) but never terminate AT one; that
needs the trap-block terminal the `_two_path_call_terminals`
refusal has always named, in `_gen_universal_e2e_cfg`'s forced
walk emission.

(2) Effect-only for-range bodies term as their continuation in
both folds (`_effect_only_range_loop`: Int/Var bounds, body
ExprStmt/Pass only — the accumulator pattern remains the only
other stated for shape).  Measured: a literal read in a for body
proves on x86_64; arm64 still refuses at its loop-invariant
layer (UNKNOWN, identical for plain counting loops — pinned).
Typed breadth measured this round and already landed in earlier
rounds: `t: Template = …` annotations, typed via-name `.value`
(`var x: Int`), and typed conversion bindings term on both
backends (layer 10 pins them); the sentinel smuggle guard holds
under typed wrap (`in` check at both Var arms — a returned
conversion still refuses by name, pinned).

Still open here, in order: the trap-arm terminal in forced walks
(above); provenance-less Template arrivals (a Template parameter
or field has no plan info — its reads refuse at the fold, the
sentinel discipline intact); `str(t)`/`repr(t)`/`f"{t}"` spellings;
conversion-text string methods/subscript/containment; and the
ELF container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-13 (eighteenth round): trap-arm attempt measured and bounded; provenance-less arrivals refuse by name, pinned

(1) Trap-arm terminal, attempted boundedly and NOT landed: the
pre-BL trap gate from round 10 was removed experimentally and
the smallest live-trap shape measured — divide-by-zero stop
before the printf call in one arm (`if n > 0: printf("%d", 10 // n)`).
Generation then proceeds to the per-terminal forced walks and
returns None there (the call terminal's walk cannot close the
trap arm under the halt statement form; the caller refuses with
the generic CFG message).  No theorem was proved and no unsound
statement emitted — the safe fallback held — but no acceptance
either, and the only gain would have been a worse refusal
message.  The gate is restored: the precise remaining programme
is a forced walk that TERMINATES at a trap block with its own
terminal theorem (`_gen_universal_e2e_cfg`'s forced-branch walk
emission + `_cfg_decomposition_refusal` at `generate_arm64_proof`
— the in-tree FORMAL_integer_overflow step-2 note names the same
missing trap-block terminal), after which the gate falls.  The
post-call trap shapes (bound-check stop after the halt) already
prove via the trap-flag restatements; nothing else in this round
depends on the gate's removal.

(2) Provenance-less arrivals, measured per shape (both backends
unless noted): a `Template` typed PARAMETER and a `Template`
struct FIELD refuse even earlier, at formal type visibility (no
declaration this image can see — `Template` is not a visible
param/field type in the formal pipeline); a helper-RETURNED
Template refuses at the fold (the return read is ungated; a
cross-function Template term would need callee-plan threading
through the call term, which the UInt64-returning go model does
not carry); a container-element Template refuses at the ListExpr
model itself.  No sound tie exists for any of these today without
inventing provenance, so none was invented: all refuse by name,
pinned in readback layer 11 (generation refusals for param/field,
unit refusals for helper-return/container), and the div-trap
pre-BL guard is pinned in its single-arm form beside them.  A
sound future tie needs, per shape: a visible `Template` type for
params/fields plus an entry-state Template binder in the typed
model (parameter), callee plan-info threading through call terms
(helper return), and a list-element model (container) — each a
programme of its own, recorded here rather than forced.

Still open here, in order: the trap-arm terminal in forced walks
(above); provenance ties for parameter/helper-return/field/
container arrivals (above); `str(t)`/`repr(t)`/`f"{t}"` spellings;
conversion-text string methods/subscript/containment; and the
ELF container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-13 (nineteenth round): trap-arm terminal landed for forced walks; Template parameter tied at entry state (callee side)

(1) Trap-arm, landed boundedly: the pre-BL trap gate in
`_two_path_call_terminals` is GONE, and the `halt_only` guard in
`_gen_universal_e2e_cfg` refuses a pre-BL stop only off forced
walks (`forced_branch`/`two_path` is None).  On a forced walk the
terminals' trap weakening (`none => True`, restated exactly in the
disjunction by trap flag) closes the selected arm at its trap
instead of falsifying a `none => False` the disjunction never
states.  Measured: divide-by-zero before the printf in one arm
PROVES on arm64 (disjunction present, run verified, no new
`sorry` over the plain control's one walk-terminal fallback);
plain and literal single-arm controls still prove; the
straight-line div guard (layer 5) still refuses by name — no
forced branch, no relaxation.  Precisely remaining of the trap
programme: a trap terminal that states reachability OF the trap
stop as its own theorem (the present form is the existing
trap-weakened disjunct, sound but weak on the call arm), and any
stop on a non-forced walk before the halt.

(2) Parameter arrival, callee side landed: `Template` is a visible
declared kind (`declared_type_kind` in `formal/model/values.py`,
mirrored in `_declared_value_shape` so the two annotation readers
cannot disagree), so an annotated `Template` parameter classifies
as a Template base in both emitters (`--no-prove` builds and runs
correctly on `t.strings[0]` and `t.interpolations[0].value`
reads).  Gated printf/print reads of such a parameter now tie to
the ENTRY-state term: `_tstring_param_arrivals` scans them (any
ungated read — value position, rebinding, condition — keeps the
refusal; an unannotated parameter gets nothing) and the shared
plan emits generic readbacks (`<fn>_template_param_read_<p>_<r>`)
over a quantified `Template` hypothesised `TemplateAt` the
parameter word, the index bound as hypothesis — Lean-checked,
0 sorries (layer 12).  Both backends' `Extern` import gates now
open for arrival chunks.  What remains, precisely: the CALLER
side — passing a t-string literal (or bound template) as a call
argument is a value position with no model word, so the
entry-state hypothesis cannot yet be supplied from inside the
image (whole-program param case refuses by name at VALUE
position on arm64, pinned; x86_64 generates through its
pre-existing placeholder degradation and carries NO arrival
readback — pinned so that exit is never read as a tie);
supplying it needs the
Template binder in `<fn>_go`'s signature and call-site threading,
the helper-return programme's own shape.  Struct-FIELD arrival
keeps its locus: the field's declared kind now classifies, but
the base `s` in `s.t` still has no emitter classification (a
one-field construction is not a frame slot), pinned.

Still open here, in order: caller-side supply of the entry-state
TemplateAt (parameter/call threading — the same programme as
helper-return arrival); the trap-stop terminal theorem proper
(above); field/container arrivals; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-13 (twentieth round): literal caller supply renders (x86 readback real; arm64 at the walk's leaf boundary); field/container bounded

(1) Caller-side supply, landed for LITERAL arguments: in
`_call_go`, an argument that is a t-string literal destined for a
`Template`-annotated parameter whose reads are all gated
(`_tstring_param_sites` is not None) renders as `(0 : UInt64)` —
sound because the callee model is then CONSTANT in that binder
(printf/print reads are skipped by both folds), so the composed
term is independent of the argument term; it is not a claim about
the pointer word.  Measured: x86_64 whole-programme caller case
now generates with the REAL go model and the arrival readback
(`f_template_param_read_t_0` present, `main_go` cites
`f_go (0 : UInt64)`; its two remaining textual `sorry`s are the
x86 trust-boundary sorries every x86 proof carries) — the
placeholder degradation is replaced for this shape.  arm64
generation now passes the model and stops at the walk's
pre-existing boundary, pinned identically by a plain control
(`f(n)` calling `printf`): `_same_image_call_plan` follows only
straight-line LEAF callees (no calls of their own); a callee that
calls OUT of the image needs the return-address map over a
non-leaf callee (the FORMAL_arm64 universal-theorem doc's
steps) — recorded as the walk's programme, not this doc's.
What this does NOT do: materialise the `TemplateAt` instantiation
at the call site (the readback remains conditional on the entry
hypothesis; supplying it inside the image needs the Template
binder in `<fn>_go`'s signature) — stated plainly so the
constant-binder rendering is never read as that discharge.
Via-name supply does not fall out: `t = t"..."; return f(t)`
refuses at the BINDING fold (VALUE position, both backends,
pinned) — gating call arguments in `_tstring_readback_sites`
is the recorded next step of this programme.  Helper-RETURNED
arrivals likewise unchanged (return read ungated; callee plan
threading not landed).  Ungated callee reads keep refusing
(scan None, fold refusal, pinned); return-position `.value`
reads of a parameter keep refusing (no projection term in the
UInt64 signature).

(2) Field arrival, attempted and NOT landed — precise boundary:
one-field holder (`s.t`): kind classification falls to
`field_access_refusal` — `_declared_kind_for`'s frame-candidate
arm has no candidate for a one-word local, and the ctor hook
(`_ctor_field_value_for`) is framed-only by design.  Multi-field
holder: `frame_slot_field_kind` DOES classify the slot's
candidates, but `struct_field_kind`'s VALUE gate returns None for
a `Template` field with no literal default and no
`ctor_establishes_slot` (that door is one-field-only, premise
B1) — the gate exists because annotation-alone kinds segfaulted
(measured, exit 139), so it is not lifted for Template; the
emitter then refuses at its field-of-field line.  A sound tie
needs construction-established slot evidence for framed structs
(the synthesized fieldwise ctor is not read by
`struct_ctor_field_value` today) plus a field-load readback —
both recorded, neither forced.  Method-receiver (`self.t`)
refuses at the same field-access locus.

(3) Container elements, measured: a DIRECT element read
(`[t"..."][0].strings[0]` in printf) generates on both backends
but carries NO readback — halt reachability only, pinned so the
exit is never read as a per-element tie (the literal-base scan
does not see through the subscript).  A BOUND list refuses at
the ListExpr model fold (pinned).  A per-element tie needs both
a list-element model term and a subscript-base event in the
plan scan — recorded.

Still open here, in order: TemplateAt instantiation at call
sites (binder-in-signature programme; via-name call arguments;
helper-return threading); the walk's non-leaf intra-image call
follow (arm64 caller proof); field-slot establishment evidence
+ field-load readback; per-element container tie; the
trap-stop terminal theorem proper; `str(t)`/`repr(t)`/`f"{t}"`
spellings; conversion-text string methods/subscript/containment;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-13 (twenty-first round): via-name caller supply landed; multi-field field arrival tied from construction evidence

(1) Via-name supply, landed: a bare call argument in value
position is now a gated supply site in
`_tstring_readback_sites` (`("callarg", None)` — the binding is
readback-tagged, binds its sentinel, and gets a TemplateAt-
projection readback like a print operand), and `_call_arg_term`
accepts a sentinel-bound argument under the same
constant-binder condition as a literal.  Measured: x86_64
whole-programme via-name case generates with BOTH readbacks
(caller's `main_template_read_0_0` callarg projection + the
callee arrival) and `main_go` citing `f_go (0 : UInt64)`; arm64
stops at the same straight-line-leaf boundary as the literal
case (plain control, layer 13).  Ungated callee reads still
refuse in the fold (pinned); a via-name argument to a NON-
Template parameter refuses at the sentinel Var arm on arm64
(its x86 generation is invalid-proof rather than refused —
pre-existing x86 sentinel handling, not pinned as a tie).
Helper-returned arrivals do NOT fall out (return read ungated)
— recorded unchanged.

(2) Field arrival, multi-field landed from construction-site
evidence only: `struct_ctor_field_value` gained the no-`__init__`
positional-filling arm (field index -> positional argument, else
keyword, else class-level default, else None — the expression
the construction actually stores), and both emitters' ctor hooks
dropped the framed-only gate (a one-word METHOD receiver is
still answered from its declaration; a plain local's construction
argument is its only evidence).  The VALUE gate
(`struct_field_kind`) is untouched — annotation alone still
classifies nothing, and an unestablished slot still refuses.
Measured: a multi-field holder constructed in-function then
read gated (`s.t.strings[0]`, `.value`, `.conversion`) builds,
runs correctly, and PROVES on BOTH backends with a field-load
readback (`main_template_field_read_s_t_0` — generic theorem
over the loaded slot word, `hslot` + `TemplateAt` hypotheses,
per `_tstring_field_arrivals`: single construction, declared
Template field, all reads gated).  A store to the field before
the read tombstones the evidence and refuses by name at the
emitter (pinned); `len(s.t)` now refuses as len of a Template
by name (correct classification, pinned loci in layer 11/14
neighbours).  Three fresh scopes in `_gen_universal_e2e_cfg`
now copy `structs_by_name` from `tc` (theirs silently never
fired — `prog`/`info` are not that function's parameters), and
x86_64's tc carries it likewise; without them the collectors'
folds rendered constructions as model-less calls.  ONE-FIELD
holder still refuses: the build rewrites `s.t` to the bare `s`,
whose Ident kind is the construction-independent default — the
per-site ctor door covers MemberExpr only, and the declaration
door is the VALUE gate above.  Method-receiver `self.t` same
locus.  Recorded precisely; not forced.

Still open here, in order: TemplateAt instantiation at call
sites (binder-in-signature programme); helper-return threading;
the walk's non-leaf intra-image call follow (arm64 caller
proofs); one-field/method-receiver field classification;
per-element container tie; the trap-stop terminal theorem
proper; `str(t)`/`repr(t)`/`f"{t}"` spellings; conversion-text
string methods/subscript/containment; and the ELF container's
own doc.  The doc stays open for this remainder; its Done-when
remains met.

### 2026-12-13 (twenty-second round): one-field/method-receiver classification landed; helper-return literal tied callee-side + caller readback (x86), arm64 leaf-bounded

(1) One-field + method-receiver classification, landed from
construction/store evidence only (annotation alone still
classifies nothing; the VALUE gate is untouched): the emitters'
`_is_template_base` gained `_template_base_by_construction` —
a rewritten bare one-field base (exactly one construction
binding storing a Template-kind value,
`one_word_local_template_base`) and a frame-slot field whose
EVERY construction in the image stores Template-kind
(`template_field_base_established`, image-wide unanimity for
receiver bases whose construction sites live in other
functions), plus a nearest-preceding-store door for
store-then-read in the same function.  Measured: one-field
holder reads (`strings`, `.value`) build, run, and PROVE on
both backends with the word-form field readback (no frame slot
exists); method receiver on a multi-field struct proves on
x86_64 with the receiver field readback and stops at arm64's
straight-line-leaf boundary (model emitted, plain-control
class); one-field method receiver likewise (x86 readback,
arm64 leaf); store-then-read in a method builds/runs on both
backends (x86 generation, no field readback — the store is an
ungated occurrence in the proof scan, recorded).  Guards hold:
an unestablished receiver (construction omits the field)
refuses at the emitter by name (pinned); a store to the field
before the read establishes it by the nearest-preceding-store
door (generation succeeds halt-only on both backends, no
readback emitted — the construction-evidence tombstone is
unchanged: the ctor argument stops counting once stored over,
the store itself is the evidence).  Three more fresh scopes
now copy the function table from `tc`/`prog` (the collectors'
folds rendered sibling calls as model-less — the round-14
scope lesson's other half).

(2) Helper-return threading, literal case landed boundedly:
a return-position t-string literal registers in the callee's
plan (`<callee>_template_0` + return readback + constructor
chain, via a `_tstring_stmt_events` return arm), the callee
fold renders that return `0` ONLY under the registration, and a
name bound from such a helper binds the TEMPLATE sentinel in
the caller fold (word-position uses refuse by name at the Var
arms — the dummy return is never a value claim; arm64 pins it,
x86 records the refusal in its placeholder NOTE and claims
nothing).  Caller gated reads get generic conditional
readbacks over the returned word (`_template_return_read_*`).
Measured: via-name helper-returned literal reads prove on
x86_64 (callee def + caller readback present); arm64 stops at
the straight-line-leaf boundary (model emitted); direct
`mk(n).interpolations[0].value` generates x86 (callee def, no
caller readback — halt only, recorded) / arm64 leaf boundary.
NOT landed, precisely: instantiating `TemplateAt` at the call
site from the callee chain conclusion (needs call-site state
composition — the binder-in-signature programme; the
ConversionStr-style CallView contract is therefore NOT added:
no generated theorem could cite it honestly this round, and an
uncited contract is decoration); forwarding helpers (return of
a Template parameter — its read is ungated, the literal
argument refuses VALUE position at the intercept's condition,
both backends pinned); field-returning helpers (return of a
field load — no registration arm, refused as before).

Still open here, in order: TemplateAt instantiation at call
sites (binder-in-signature programme, incl. the CallView
return contract's honest citation); forwarding/field helper
returns composing through rounds 12–14 ties; the walk's
non-leaf intra-image call follow (arm64 caller proofs); the
store-then-read field readback; per-element container tie;
the trap-stop terminal theorem proper; `str(t)`/`repr(t)`/
`f"{t}"` spellings; conversion-text string
methods/subscript/containment; and the ELF container's own
doc.  The doc stays open for this remainder; its Done-when
remains met.

### 2026-12-13 (twenty-third round, a20n98 resume): store-established framed field readback landed (item 4)

Resumed on `work/a20n98-formal-pep750-tstring-proof-mo` at master
(move commit 0dfaa3a94: `xhard/` → `hard/`).  Item 1
(TemplateAt instantiation at call sites) remains programme-sized
and was not started; this round lands PARKED item 4,
store-established field readback, measured first as still bounded.

Landed, in `_tstring_field_sites` (the one scan both the framed
local-holder and framed method-receiver arrivals read;
`formal/arm64_proof_gen.py`): a plain `Assign` whose target is
exactly `<root>.<field>` and whose value is a t-string LITERAL is
gated evidence, not a veto — the value is walked in value position
first (a field read spelled inside it stays ungated), no site is
appended for the store itself, and the reads after it emit the
same generic conditional field readback as the construction form
(`hslot` + `TemplateAt` hypotheses over the loaded slot word), so
no concrete-chain claim is made for the stored literal.  Every
other stored value still vetoes the scan to None.  The
construction evidence rules are untouched: `root` is still bound
exactly once by a construction (a member store is not a root
binding), annotation alone still establishes nothing, and the
emitter's nearest-preceding-store door remains the classification
half.

Measured per shape (generation, both backends unless noted):
framed literal store then gated read — readback emitted both
backends (layer 14's halt-only pin flips); framed method receiver
(`self.t = t"n={1}"` then gated read) — x86_64 readback
(`S_put_template_field_read_self_t_0`), arm64 at the same
straight-line-leaf boundary as the construction form (plain
control class, pinned).  Preserved vetoes, pinned in layer 16:
a non-Template store (`s.t = 42`) keeps scan None, arrivals [],
and generation halt-only; an augmented store keeps scan None
(emitter refuses `+=` on a Template, both backends); a
name-valued store (`s.t = u`, `u` a t-string binding) keeps scan
None and generation refuses at the fold on both backends
("no proof was generated" — the name is read in value position);
a one-field store refuses at the emitter on both backends
("field access through", measured) — the ident scan governs that
holder and is unchanged, arrivals stay []; a store with no
construction binding of `root` yields scan sites but no arrival
(no provenance for the holder).  Also measured, pre-existing and
untouched: the stored literal already emits a dead-binding
Template def whose target is spelled as the MemberExpr source
text (the binding analyses read a member store as a binding of
that spelled name).

Tests: readback test layers 1–16 PASS (layer 16 new: scan/arrival
units, the veto shapes above, the receiver form, and a Lean check
of the store-established plan chunks at 0 sorries — run against
the built library, not skipped); dead-binding test PASS; walk
neighbours PASS (divide-by-zero guard class, overflow-guard
class); `test_formal_run.py` t-string set PASS=155 FAIL=0 (all
35 `tstring_` cases with both-arch expansions, a superset of the
recorded 24-row set).  Heavy runs under `tools/memslot.py`
gb8 (peaks 2.6 GB / 1.0 GB; the library build under the same
ceiling peaked 7.1 GB).  Formal-only touches; no stdlib run owed
or run.  No gate/bootstrap/native/full check (owner's call).

Still open here, in order: TemplateAt instantiation at call
sites (binder-in-signature programme, incl. the CallView return
contract's honest citation); forwarding/field helper-return
compositions; the walk's non-leaf intra-image call follow;
the remaining store shapes above (one-field emitter door,
name-valued store fold gating, holder provenance without a
construction); per-element container tie; the trap-stop
terminal theorem proper; `str(t)`/`repr(t)`/`f"{t}"` spellings;
conversion-text string methods/subscript/containment; and the
ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-15 (twenty-fourth round, a20n454 census): ancestry re-verified; PARKED item 4 already landed; conversion subscript measured crashing

Census on branch `work/a20n454-formal-pep750-tstring-proof-mo`
at master `7620946da` (focus-lane resume; no code changed yet
this round):

- **Ancestry**: every prerequisite commit the doc names is an
  ancestor of HEAD (`git merge-base --is-ancestor`): `dd1cb2882`
  (Lean Template types), `4bc6a8084` (two-out-of-image-calls
  lift), parts 5/6/7 (`16f213af0`, `7a3e8aab0`, `aa863e090`,
  `1fc8ead15`, `dca2f6357` — their docs are deleted; the SPLIT
  line above has been corrected to say so), parts 1–4
  (`0c68f4f8c`, `3c6440635`, `900a428c2`), rounds 8–22
  (`211405511`, `c0e63f81c`, `2c9d78921`, `998da2f11`,
  `3d7ba223b`, `c75657d26`, `a36c8fecf`, `c709c1a34`) and round
  23 `b33100e0d` (store-established framed field readback).
- **PARKED item 4 is stale**: the PARKED record below lists
  store-established field readback as remaining, but round 23
  landed it (`b33100e0d`, layer 16).  Its remainder is round
  23's own list (one-field emitter door, name-valued store fold
  gating, holder provenance without a construction).
- **External block pre-registered**: gb30 from-tree builds fail
  at link on undefined `__mojo_dispatch_*`/`__mojo_repr_*`
  prelude symbols (the `ec65f01d9c` merge regression, lane
  a20n446-owned).  This lane's loci are formal-emitter/proof
  shapes measured through the python-interpreted reference
  (`fire.py build --formal`), which needs no from-tree binary;
  no gb30 build is owed for them and none was run.  Baseline
  deltas, where a run reports them, are against `test_gimple.py`
  499/19 — untouched by formal-only edits.
- **Measured this round** (emitter level, `--formal --no-prove`,
  both backends unless noted; CPython 3.15 host for the oracle):
  - Conversion subscript is a live crash, not a refusal:
    `printf("%s", c[0])` (via-name) and
    `printf("%s", t.interpolations[0].conversion[0])` (direct)
    BUILD and die SIGSEGV in `strlen` walking the byte value
    as a pointer (exit 139), both backends.  The plain-string
    control `printf("%s", s[0])` for `s = "r"` refuses by name
    on both backends, so the hole is conversion-specific: the
    `%s` text evidence answers permissive `None` for a
    subscript of a conversion base (no own-shape evidence), the
    byte load emits, and `%s` dereferences the byte.  `%d` of
    the same subscript prints the byte (114 for `'r'`) — the
    byte semantics plain strings take here — and
    `c[0] = 65` BUILDS and overwrites the helper's text buffer
    (prints `[A]`), where CPython raises `TypeError` (both
    `None` and `'r'` are immutable/unsubscriptable).  A slice
    of a conversion is refused by the generic string-slice
    refusal on both spellings — that half is honest.
  - Conversion text methods/containment half-work: via-name
    `c.upper()` and `"r" in c` build and answer correctly for
    the `!r` case on both backends; the DIRECT receiver
    `t.interpolations[0].conversion.upper()` refuses at the
    bind audit naming a phantom symbol `conversion.upper`
    (the method receiver is a MemberExpr, so method dispatch
    composes a flat callee instead of taking the value-method
    arm) — the same bind-audit refusal measured for direct
    `.expression.upper()`.
  - `str(t)` refuses via the generic string-constructor guard
    (both backends, name and literal bases); `repr(t)` refuses
    at the bind audit (`repr` nothing provides); `f"{t}"`
    refuses in the f-string lowering; CPython answers all
    three with the repr text
    (`Template(strings=('n=', ''), interpolations=(Interpolation(10, 'n', None, ''),))`)
    and `str(t) == repr(t)`.  Measured incidentally, pre-existing
    and out of scope: `print(f"{t:>5}")` BUILDS and prints
    `>5` on both backends where CPython raises `TypeError`
    for a format spec on a Template.

Plan for this lane, in order (each locus lands only with its
both-arch test rows green, formal-only): (a) refuse subscript
(read/store/augmented) of a conversion value at the
`_emit_subscript_addr` choke point on both backends, reusing
`template_conversion_refusal` — the crash above; (b) value-method
dispatch for a direct Template field-read receiver
(`.conversion.upper()`, `.expression.upper()`), via-name parity
as the control; (c) `str(t)`/`repr(t)` spellings through
`mojo_template_repr` (the `print(t)` helper) — `f"{t}"` stays
with the f-string programme, named there.  Items 1/2/3/5/6 of
the PARKED list and round 23's store remainders are unchanged
programmes, recorded below; none is started until (a)–(c) land.

Locus (a) landed same round: a subscript (read, store or
augmented) of a conversion value — direct read or a
`_conversion_vars`-marked name — now refuses by name
(`template_conversion_refusal`, question "subscripted") at
`_emit_subscript_addr` in both emitters, so the measured
`strlen`-walk SIGSEGV and the helper-buffer overwrite are
build refusals instead.  Four refusal rows
(`tstring_conversion_subscript_{via_name,direct,number,store}_
is_refused`) added beside round 8's set; the full 39-row
t-string set re-runs PASS=159 FAIL=0 (gb8, peak 1.0 GB).

Locus (b) landed same round: a string method on a DIRECT
Template field read (`t.interpolations[0].conversion.upper()`,
`.expression.upper()`, `t.strings[0].upper()`) is a value method
now — `_is_value_receiver` in both emitters answers True when
`_template_field_kind` classifies the receiver, instead of
falling to the extern path and refusing a phantom
`conversion.upper` symbol at the bind audit.  Four answered
rows (direct conversion/expression/strings + the via-name
control, `both_arch_names`); measured `[R]`/`[N]`/`[N=]` on
both backends, and a direct `.format_spec.upper()` / conversion
`startswith` agree.  The text answer for the no-conversion case
is the landed round-8 policy's (methods transform the same text
`%s`/`print` render); the None-sensitive questions stay refused
by locus (a) and round 8.  T-string set PASS=163 FAIL=0.

Locus (c) landed same round: `str(t)` / `repr(t)` / `String(t)`
over a Template KIND operand lower through `mojo_template_repr`
(the `print(t)` helper) on both backends — an intercept in
`_emit_call` ahead of the type-constructor arm, asked on the
operand kind so every other operand keeps its arm; a name bound
from such a call binds as text (`%s`, `print`, string `==`,
`len` all take it: `_note_binding` arm + `_string_vars` mark,
both backends); `String(t)` needed two more gates, both
measured: `_expr_str_kind` answers text for the call (without
it the operand's `TEMPLATE_KIND` propagated through the
identity constructor into printf's scrutiny), and
`printf_arg_text_evidence` no longer unwraps `String(...)`
over a Template operand (the identity unwrap handed the
operand to the Template evidence arm; `String(42)` still
refuses through its operand, pinned by probe).  The link-line
scan's conjunction now counts a str/repr/String call as the
`print` half.  Measured: printf/print/bound/literal spellings
build and print the runtime repr text byte-for-byte on both
backends (bound `len` = 104), `String(42)` still refuses.
En route, a pre-existing x86_64 bug measured by lldb and fixed
at its site: `_emit_strcmp`'s `sete` read the callee's residue
flags after the extern `strncmp` call — on a 104-char text
`strncmp` returned 0 with ZF clear (vectorized equal path), so
`a == a` printed 0 on x86_64 while arm64 printed 1; a
`test rax,rax` before the setcc makes it read the result
(short strings had survived on the scalar loop's flags).
Six answered rows (`both_arch_names`), the equality row
pinning the setcc fix; parity suite PASS=91 FAIL=0, t-string
set PASS=169 FAIL=0.  Proof level: `printf("%s", str(t))`
refuses cleanly on both backends ("no proof was generated …
the semantic model has no value") — the proof member-domain
remainder below, unchanged.  `f"{t}"` stays refused with the
f-string programme generally (this path composes no fielded
f-string at all); the measured `f"{t:>5}"` prints `>5`
pre-existing fold anomaly is recorded in the census above and
belongs to that programme, not this locus.

Locus (d) landed same round: the one-field holder's
store-then-read emitter door (round 23's recorded remainder).
Measured: the store itself always built (plain Int/String
one-field stores beside it build too), but the READ after a
literal store refused at the emitter on both backends — the
construction door (`one_word_local_template_base`) tombstones
on any store through the one-field identity
(`struct_field_written_outside_init`), and the bare rewritten
base had no store door (the framed-holder spelling built
since round 23).  Landed: `one_word_local_template_store_base`
(`formal/model/structs.py`, shared) — encounter-order nearest
preceding event for the base (plain store to `<name>.<sole>`
or plain rebinding of `<name>`) must hold a Template-kind
value, augmented store answers False, sole field read from
the construction binding that must precede the read — called
from both emitters' `_template_base_by_construction` IdentExpr
arms beside the construction door.  Measured: stored literal
then `strings[0]`/`interpolations[0].value` build and answer
(`[m=]`/10) both backends; int store, int rebinding and
augmented store controls refuse by name.  Three rows (two
answered, `both_arch_names`; one refusal); t-string set
PASS=172 FAIL=0, parity PASS=91 FAIL=0.  Proof level for this
shape still refuses cleanly ("no proof was generated") — the
ident scan governing one-field holders is unchanged
(round 23), recorded remainder.

### 2026-12-15 (twenty-fifth round, a20n478 census): ancestry of (a)–(d) re-verified; every remaining programme re-measured verbatim, both archs

Census on branch `work/a20n478-formal-pep750-tstring-proof-mo`
at HEAD `95fcf54a0` (focus-lane resume; no code changed yet this
round):

- **Ancestry**: `f780077b9` (the a20n454 (a)–(d) land) and every
  commit below are ancestors of HEAD (`git merge-base
  --is-ancestor`): (a) `a814adc87`, (b) `89661136d`, (c)
  `b965df30a`, (d) `87ab3a341`; `dd1cb2882`, `4bc6a8084`,
  `0c68f4f8c`, `3c6440635`, `900a428c2`, `16f213af0`, `7a3e8aab0`,
  `aa863e090`, `1fc8ead15`, `dca2f6357`, `211405511`, `c0e63f81c`,
  `2c9d78921`, `998da2f11`, `3d7ba223b`, `c75657d26`, `a36c8fecf`,
  `c709c1a34`, `b33100e0d`.  PARKED item 4 remains stale (round
  23 landed it); round 24's (a)–(d) are the last landed loci.
- **Measured this round** (proof level, `compile_formal(prove=True,
  check=False)`, both archs; "generator's own word" = the tail after
  that phrase, verbatim):
  - P1 TemplateAt instantiation: param-caller (literal and
    via-name) and helper-return via-name — arm64 refuses with the
    P3 walk word below (identical plain control, P3); x86_64
    generates with the CONDITIONAL generic readbacks only
    (`f_template_param_read_*` / `main_template_read_*` /
    `main_template_return_read_*` present, no instantiation
    theorem discharging the hypothesis at the call site).
  - P2 forwarding: literal arg — both archs refuse "model: a
    t-string literal in VALUE position has no value in the
    semantic model"; via-name arg — both archs refuse "model: `t`
    is a Template value read as a word; only gated interpolation
    `.value` reads have a model term".  Field-returning helper
    (free function `return s.t` and method `return self.t`) —
    both archs refuse at the EMITTER: "main: 'u.strings' is a
    field access through 'u', and this path has no way to say
    what 'u' holds" (the call-bound `u` has no construction
    evidence, so `_is_template_base` cannot classify it — an
    emitter locus before any proof question).
  - P3 arm64 walk non-leaf: plain control (`f` calls `printf`,
    `main` returns `f(n)`) — arm64 refuses, x86_64 generates.
    Verbatim (arm64): "universal theorem: a call into the same
    image cannot be followed by this walk, and the callee at
    0x10000078c is not a straight-line leaf, because it calls OUT
    of the image at 0x10000080c, so the run stops there and the
    theorem becomes reachability of that call — which the
    callee's own return address cannot also be, because the two
    answers are about different terminals."
  - P5 container: direct `[t"..."][0].strings[0]` — generates
    both archs with NO readback (halt-only, pinned round 20).
    Bound list (strings and `.value` reads) — both archs refuse:
    "model: a ListExpr has no value in the semantic model".
  - P6 trap-stop: straight-line `10 // n` before a call — arm64
    refuses "universal theorem: CFG decomposition unsupported
    for this function shape … the call at … targeting … (OUTSIDE
    this export's own range …)"; x86_64 generates.  Div in one
    arm — arm64 generates the trap-WEAKENED disjunction
    (`main_call_or_return`, `none => True`), no theorem stating
    reachability OF the trap stop.
  - One-field readback: construction form proves both archs
    (word-form `main_template_field_read_s_t_0`).  Store form —
    both archs refuse "model: a t-string literal in VALUE
    position …" (the emitter door (d) builds; the proof fold
    refuses the store's literal — note layer 16's pin still
    expects the pre-(d) emitter word "field access through" and
    is stale on this tree).  Name-valued framed store — both
    archs refuse with the same VALUE-position word at the
    stored name's binding.  No-construction holder — both archs
    refuse at the emitter: "main: 's' has no home".
  - `str(t)` proof term: `printf("%s", str(t))` and `repr(t)` —
    both archs refuse VALUE position (the gated scan does not
    see through the str/repr call).  Bound `x = str(t)` — both
    archs refuse "model: call to `str` has no model in this
    image".  `print(str(t))` — GENERATES both archs with a
    `_template_read_` (the print ctx gates the name through the
    call).  Literal `printf("%s", str(t"n={n}"))` — generates
    both archs halt-only, no Template def/readback (the literal
    scan does not see through `str()`; never read as a tie).
    `f"{t}"` — both archs refuse at the f-string lowering
    ("an f-string literal on line 3 is refused on this path: its
    value is its INTERPOLATED text, and this path has no buffer
    to compose one in"), the general f-string programme.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close): 1. TemplateAt instantiation threading
(call-site composition of the chain conclusion with the callee
readback; the honest citation for a TemplateReturn CallView
contract). 2. Forwarding/field helper-return compositions
(gated return-of-parameter; emitter classification for a
call-bound Template base). 3. Arm64 walk non-leaf intra-image
follow (return-address map over a callee that calls out).
4. Per-element container tie (direct-element readback event +
bound-list sentinel discipline).  5. One-field store readback
(the ident scan's store arm) + name-valued store gating.
6. `str(t)` proof term (gated through str/repr in printf, as
print already gates).  7. Trap-stop terminal theorem proper.
Items are attempted in this order; a programme that measures
as not closable this round is landed as FULL STRUCTURE (scans,
statements, wiring, pinned refusals) with `sorry` ONLY at a
ledgered `lib/Scaffold.lean` leaf, or recorded bounded with its
verbatim refusal — never silently dropped.

Slice A landed (loci 1+2, proof half): TemplateAt instantiation
threading as composition theorems, and forwarding/bound-return
helper compositions.
- Call-arg t-string literals are Template events now
  (`_tstring_stmt_events` records a direct literal argument with
  the `callarg` site): the caller gets its Template def and its
  constructor-chain tie (x86_64 P1a previously had neither).
- `<caller>_instantiates_<callee>_<p>_<r>` /
  `..._return_<name>_<r>` composition theorems specialise the
  generic arrival/return readbacks to the concrete term, proved
  by `exact` of the readback instantiated (index bound proved
  inline by the concrete-list decide; the word equality `hw` and
  the chain's `TemplateAt` are the stated hypotheses — the
  call-step facts the walk follow (locus 3) discharges).  No
  CallView return contract was added: no generated theorem could
  cite one honestly until the walk follows the intra-image call,
  and PARKED item 1's own rule forbids uncited contracts.
- Forwarding (`return t` of a Template parameter) gates as a
  `("return", None)` param site whose readback states the entry
  fact for the returned word; `_call_arg_term`'s constant dummy
  now EXCLUDES return sites (the callee model is not constant in
  the binder), so a direct `return fwd(t"...")` keeps its VALUE
  refusal while the via-name sentinel binding composes.
- Bound-name returns (`t = t"..."; return t`) gate the same way
  in the callee (readback site + fold registration in
  `_registered_return_literal_term`, sentinel AND site required).
  `_fn_returns_template_value` (literal/bound/param) is the one
  broad predicate both sentinel consumers read;
  `_fn_return_template_shape` is the strict unanimous predicate
  instantiation reads.
- En route, a pre-existing scope hole measured by the forwarding
  shape: `generate_arm64_proof`'s tc never carried `fns` (only
  `_go_defs_for`'s copy did), so the universal walk's collector
  scope folded call bindings scopeless — latent until a LEAF
  Template-returning helper (no constructor calls to trip the
  earlier walk refusal) reached it.  tc now carries the function
  table (`tc["fns"] = _vscope`).
Measured: literal/via-name param supply and literal/bound/
forwarding helper returns generate on x86_64 with def+chain+
both instantiations (Lean-accepted, 2 trust sorries); forwarding
generates on arm64 too (leaf follow, FULL file Lean-checked,
0 sorries — layer 15's flip); param-supply/helper-return arm64
shapes keep the locus-3 leaf refusal verbatim.  Tests: readback
layers 1–16 (pins flipped at 11/13/14/15; layer-16 one-field pin
corrected to the post-(d) VALUE word) + dead-binding test PASS
(gb8, peak 2.7 GB).

Slice C landed (one-field store readback): the pipeline rewrites
`s.t` to bare `s` everywhere (`_rewrite_self_fields`), so the
store arrives as a plain rebinding and the holder was counted
bound twice — measured origin of the census refusal.  Landed:
the ident scan's store arm (rewritten and raw spellings; a
t-string-literal store after the construction is gated evidence,
every other store still vetoes), the arrivals two-pass binding
count excluding literal stores to construction-bound names plus
the written-outside-init gate's removal for the one-field arm
(the scan's store arm is the veto now), the fold's rebind
intercept in `_bind_one` (a t-string rebinding of an already-bound
name binds the template sentinel), and the store event in
`_tstring_stmt_events` registering the stored literal under the
holder name so value-position gated `.value` reads resolve.
Measured: store-then-read and store-then-`.value` (bound and
returned) generate on both backends with the word-form field
readback / concrete readback and the constructor chain; int
store/rebinding controls refuse at the emitter as before;
name-valued stores refuse in the fold as before.  Tests:
readback layer 16 flips (scan unit, generation, full-file Lean
0 sorries) — PASS (gb8, peak 2.5 GB).

Slice D landed (`str(t)` proof term): a str/repr/String spelling
walks its operand as a print operand in every gated scan
(`_str_call_ctx` — readback, param, field, ident field and
call-result scans, plus the literal-event scanner), so
`printf("%s", str(t))` / `repr(t)` term the binding with a
print-site readback, a member read inside `str()` keeps its
readback, and a literal spelling terms like a literal-base read
(def + readback + chain, was halt-only).  A bound `x = str(t)`
binds the new str sentinel (the conversion sentinel's twin:
word uses refuse by name at both Var arms, printf/print uses
prove); a direct value-position spelling keeps the call refusal,
and `f"{t}"` stays with the f-string programme (emitter refusal,
unchanged).  Tests: readback layer 17 (both archs, refusals
pinned, bound-str full file Lean-checked 0 sorries) — PASS
(gb8, peak 2.4 GB).

Slice E landed (per-element container tie): a DIRECT element
read (`[t"..."][0].strings[0]`) unwraps in the gated matcher to
the element literal — same Template event, def + readback +
chain, was halt-only.  A BOUND list holding t-string elements
binds the template sentinel in `_bind_one` (the ListExpr model
refusal is gone for this shape only — a plain list still refuses
by that name), each element registers as its own Template event
by index, and gated element reads (strings, `.value` bound or
direct) resolve through the per-element registration in
`_tstring_member_info`.  Ungated element loads (bare element
returned, strings load bound to a name) still refuse by name.
Tests: layer 11's container unit pin and layer 13's container
pins flip (def + readback + chain both archs, bound full file
Lean-checked 0 sorries) — PASS (gb8, peak 2.9 GB).

Slice B landed (forwarding/field helper-return compositions,
emitter + proof): a call-bound Template base classifies in both
emitters from the callee's UNANIMOUS Template returns
(`call_bound_template_base` / `call_expr_template_base` in
`formal/model/structs.py` — literal, forwarded parameter, or a
declared-Template field load; annotation alone never suffices,
a mixed return never classifies).  Proof side: field returns
join the template-value predicate (with structs), method calls
resolve through the unique lifted-name candidate in both
`_bind_one` and the call-result bindings, and the callee fold
renders a field return under its unanimous-shape registration.
Measured: free-function and method field returns build, run
(three new both-arch `test_formal_run` rows) and generate with
the generic return readback on x86_64; arm64's free shape ties
the same way, its method shape takes the frame-proof form
(generates, no Template readback claimed — pinned as such);
a direct call base builds/runs and generates halt-only; an Int
field return keeps its ordinary word model (no sentinel, no
readback).  No instantiation for field shapes (no concrete
term — recorded, by the shape predicate's design).  Tests:
readback layer 18 + t-string run set PASS=175 FAIL=0 (gb8).

Slice F landed (arm64 walk non-leaf intra-image follow, single
call site): `_same_image_call_plan` accepts ONE intra-image call
site whose callee calls out of the image (multi-site and
duplicate-target shapes keep their named refusals; recursion
unchanged).  `generate_arm64_proof` computes the plan before its
call filter and widens the filter through that callee's extent,
selects the halt in EXECUTION order (caller's out-calls before
the call site, then the callee's, then the caller's after), and
composes the halt post-dominance as entry→call-site ∧
callee-entry→halt (the whole-range question reads the call's
fallthrough as a bypass the followed call never takes).  The
Slice A instantiations' `hw` hypotheses remain — discharging
them needs the call-step composition, not just the follow — but
every arm64 caller shape that stopped at this boundary now
generates full files Lean-checked at 0 sorries: the plain
non-leaf control, literal/via-name Template-param supply,
literal/bound helper returns, and single-site method calls
(field readbacks included).  A halt behind a source conditional
inside the callee still refuses by name (composed check), as do
two-site and same-callee-twice shapes.  Tests: readback layers
11/13/14/15/16 pins flip to generated+Lean-checked; the two
plan-unit pins restate the boundary (single accepts, multi-site
refuses OUT-not-RECURSION, unlinked-BL synthetic rebuilt
two-callee) — PASS (gb8, peak 4.1 GB).

Slice G landed as FULL STRUCTURE with the boundary measured
(trap-stop terminal): `_two_path_call_terminals` now records the
ONE pre-BL bounded stop reachable on the call arm (`trap_pc`),
and the generated file carries a NOTE naming that stop beside
the weakened disjuncts.  The reachability walk itself was
attempted guarded and measured as a dead end, precisely: a
halt_only walk whose exit is the trap stop falls into the
recursion arm at the arm's printf BL past the guard
("unsupported: recursion argument bound"), and the guard's own
premise is a codegen-invented cbz with no source-condition fact
for a forced walk to take.  The terminal proper therefore needs
the guard-premise forced walk (the FORMAL_integer_overflow
step-2 programme named at the walk's trap arm) — recorded there
and here, not faked.  The straight-line div shape keeps its
CFG-decomposition refusal for the same reason.  Tests: layer
11's div pin gains the NOTE assertions (named stop, no
`reaches_trap_at` theorem claimed) — PASS (gb8).

Round 25 wrap-up (a20n478, Slices A–G above): TemplateAt
instantiation compositions, forwarding/bound/field helper-return
threading (emitter door + proof), the arm64 single-site non-leaf
walk follow, per-element container ties, the one-field store
readback, `str(t)` proof terms, and trap-stop structure landed,
each with both-arch pins flipped from refusal to generated (and
Lean-checked where the layer already checked).  Final counts on
the finished tree: readback layers 1–18 + dead-binding test PASS,
`TestCallProofs` + `TestX86TemplateTie` PASS (25 tests total,
gb8), `test_formal_run.py` t-string set PASS=175 FAIL=0 (172 at
a20n454 + 3 field-return rows), `dangling_doc_refs --ratchet`
clean.  No gate/bootstrap/native/full check (owner's call);
formal-only touches except Slice B's emitter classification
doors, covered by the run rows above.

Still open here, in order: discharging the instantiations'
`hw` word equalities (call-step composition — the walk now
follows the call, but no theorem yet composed the chain
conclusion with the callee entry state); the multi-site
non-leaf follow and the halt-after-a-followed-leaf-call shape
(measured refusing: `printf("%d", f(n))` with leaf `f` — the
halt post-dominance bypass, same family); the trap-stop
terminal proper (guard-premise forced walk, Slice G) and with
it the straight-line div shape; direct call-base readbacks
(halt-only today); name-valued field stores and
no-construction holders; list elements arrived via names;
`f"{t}"` and the f-string programme generally; and the ELF
container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-15 (twenty-sixth round, a20n491 census): ancestry of A–G re-verified; remainders (1)–(7) re-measured verbatim, both archs

Census on branch `work/a20n491-formal-pep750-tstring-proof-mo`
at HEAD `ac3f132e6` (focus-lane resume; no code changed yet this
round):

- **Ancestry**: Slice A `500826e17`, B `9967ffd17`, C
  `37eb8be43`, D `82d74c680`, E `d63863920`, F `5d7d5547e`,
  G `c7a499050`, wrap-up `0f05ba6e1` and land merge
  `ac3f132e6`, and r24 (a)–(d) (`a814adc87`, `89661136d`,
  `b965df30a`, `87ab3a341` under `f780077b9`) are all ancestors
  of HEAD (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted;
  "generator's own word" = tail after that phrase, verbatim):
  - **(1) `hw` discharge**: param supply literal/via-name,
    helper-return via-name, and forwarding all GENERATE on both
    archs with their `_instantiates_*` theorems, and every one
    still carries the undischarged hypothesis verbatim:
    `(hw : w.toNat = addr)` (fresh `w`/`addr` binders) — no
    theorem composes the chain's `TemplateAt` conclusion with
    the callee entry state at the call site.  Forwarding emits
    both `main_instantiates_fwd_t_0` and
    `main_instantiates_fwd_return_u_0`, each with its own `hw`.
  - **(2) Multi-site / halt-after-leaf**: two DISTINCT non-leaf
    callees — arm64 refuses verbatim: "universal theorem: a
    call into the same image cannot be followed by this walk,
    and the callee at 0x100000804 is not a straight-line leaf,
    because it calls OUT of the image at 0x10000086c,
    0x1000008f0, so the run stops there and the theorem becomes
    reachability of that call — which the callee's own return
    address cannot also be, because the two answers are about
    different terminals."  Same callee twice — arm64 refuses:
    "there are 2 calls into the same image (0x10000077c ->
    0x100000804, 0x100000790 -> 0x100000804) and two of them
    target the same callee: its blocks would be entered from
    two call sites, so one return address does not serve them
    and the block certificates cannot be told apart."
    Halt-after-leaf (`printf("%d", f(n))`, leaf `f`) — arm64
    refuses: "universal theorem: the call at 0x1000007a0 ->
    0x100072214 is the halt address, and it is behind a
    CONDITIONAL, so whether the run reaches it is a fact about
    the test input rather than about the CFG."  x86_64
    generates all three; the single-site non-leaf control
    generates on arm64 (Slice F).
  - **(3) Trap terminal proper**: straight-line
    `printf("%d", 10 // n)` — arm64 refuses verbatim:
    "universal theorem: CFG decomposition unsupported for this
    function shape, and every instruction in its own code has a
    step, so the cause is not an unmodelled word: it is the
    call at 0x1000007c8 in main's own code, targeting
    0x100071e4c (OUTSIDE this export's own range [#0x100000714,
    #0x100000814))."  Div-in-one-arm generates on arm64 with
    the Slice G weakened disjunction (`main_call_or_return`,
    `trap-stop terminal` NOTE naming the bounded stop) and NO
    `reaches_trap_at` theorem.  x86_64 generates both.
  - **(4) Direct call-base**: `mk(n).strings[0]` and
    `mk(n).interpolations[0].value` in a printf GENERATE on
    both archs, halt-only in the tie sense: the only readback
    is the callee's own `mk_template_read_0_0` whose conclusion
    is `TemplateAt mem addr (mk_template_0 n) := by exact hT`
    (the return fact itself) — no caller strings/value
    projection readback.  `fwd(t"...").strings[0]` likewise:
    only `fwd_template_param_read_t_0` (identity), no caller
    projection.
  - **(5) Name-valued stores / no-construction holders**:
    framed (`s.t = u`) and one-field name-valued stores refuse
    on both archs at the fold: "model: a t-string literal in
    VALUE position has no value in the semantic model."
    (the stored name's binding reads the literal in value
    position).  A store with no construction binding refuses
    at the emitter on both: "main: 's' has no home".
    A holder ARRIVED as a parameter (`get(s: S)` reading
    `s.t`, construction in the caller) generates on both
    archs but emits NO callee field readback — only the
    caller's construction-literal `main_template_read_0_0`
    (identity) and its constructor chain.
  - **(6) Name-arrived list elements**: a list whose element
    is a NAME (`xs = [t]`, then `xs[0].strings[0]`) refuses on
    both archs: "model: a t-string literal in VALUE position
    has no value in the semantic model."  An element arrived
    by CALL (`xs = [mk(n)]`) refuses at the emitter on both:
    "main: 'xs[0].strings' is a field access through 'xs[0]',
    and this path has no way to say what 'xs[0]' holds."
    Literal elements (bound, direct, and variable-index
    `xs[i]`) generate with readbacks — Slice E's landed set.
  - **(7) `f"{t}"`**: refuses at the emitter on both archs
    (name and bound spellings): "an f-string literal on line 3
    is refused on this path: its value is its INTERPOLATED
    text, and this path has no buffer to compose one in." —
    the general f-string programme boundary; measured here,
    scope not expanded this round.

Plan for this lane, in the order above: (1) call-step
composition discharging `hw` (and supplying the chain's
`TemplateAt` at the callee entry word); (2) multi-site
non-leaf follow + halt-after-leaf-call post-dominance;
(3) trap-stop terminal proper via the guard-premise forced
walk + straight-line div; (4) direct call-base projection
readbacks; (5) name-valued store gating + param-arrived
holder readback (no-construction stays an emitter refusal);
(6) name/call-arrived list elements; (7) `f"{t}"` measured
only.  FULL STRUCTURE first per locus (statements/scans/
wiring, `sorry` only at ledgered Scaffold leaves), then
close; each locus with its both-arch pins green before it
commits.  Baselines to delta against (own fresh counts):
`test_formal_run.py` t-string set 175/0, `TestCallProofs` +
`TestX86TemplateTie` 25, readback layers 1–18.

Loci (1)+(2) landed (a20n491 r26):
- (1) `hw` discharge: every `_instantiates_*` composition now
  carries a `_discharges_*` companion (`_template_discharge_text`,
  shared chunks, both archs): the word equality is discharged by
  `rfl` at `addr := w.toNat` and the `TemplateAt` hypothesis is in
  the constructor chain's conclusion form (`TemplateAt mem
  w.toNat <term>` — instantiate with `<fn>_post_extern_template_*`
  at its returned state).  Proved by `exact` of the instantiation;
  no `sorry`.  NOT claimed: transport across the argument-setup
  segment to the callee ENTRY state (frame stores change `mem`
  extensionally; a `templatePinned`-agreement lemma is the named
  next step, recorded in the census plan).
- (2) Multi-site + halt-after-leaf: `_same_image_call_plan`
  accepts any number of DISTINCT non-leaf callees (duplicate-
  target refusal unchanged); `generate_arm64_proof` widens the
  call filter through every followed callee with out-calls,
  selects the halt in execution order (caller-before-first-site,
  per-site callee outs, caller between/after sites), and composes
  halt post-dominance leg by leg (`_composed_halt_reached`:
  caller-extent legs over fall-throughs, callee leg over the
  callee extent).  The halt-after-leaf shape
  (`printf("%d", f(n))`, leaf `f`) generates on arm64 where the
  whole-range question refused it via the callee RET bypass.
  Measured: two-distinct-non-leaf, halt-after-leaf (both
  spellings), two-Template-param-supplies generate on arm64;
  same-callee-twice keeps its verbatim duplicate-target refusal.
  Plan-unit pins restated (multi-site accepted; unlinked-BL
  synthetic accepted as follow-to-halt, still never RECURSION).
  Tests: readback layers 1–20 PASS (gb8, peak 4.1 GB; new
  layers 19–20 incl. full-file Lean checks at 0 sorries).

Locus (3) trap structure extended (a20n491 r26): the unique
pre-BL bounded stop is now recorded for BOTH disjunction shapes
(one `_unique_pre_bl_trap_pc` computation; Slice G recorded the
single-arm shape only), so the two-arm div shape's artifact names
its weakened stop beside `main_reaches_some_call` exactly as the
single-arm shape does beside `main_call_or_return` — still no
reachability-of-trap theorem claimed.  The terminal proper still
needs the guard-premise forced walk: a halt_only walk exiting at
the trap falls into the recursion arm at the printf BL past the
codegen guard (Slice G measured), and the straight-line div shape
keeps its verbatim CFG-decomposition refusal (pinned in layer 21
with the OUTSIDE-this-export wording, so the walk landing fails
it loudly).  Recorded as the remaining programme, not faked.

Locus (4) direct call-base readbacks landed (a20n491 r26):
`_tstring_direct_call_sites` collects gated reads whose base is a
direct Template-returning call (free or uniquely-resolved method);
the plan emits generic conditional readbacks over the returned
word (`<fn>_template_call_read_<callee>_<r>`, the bound-name return
readback's twin), and the instantiation chunks specialise them
(`_instantiates_<callee>_call_<r>` + `_discharges_*`) when the
callee's unanimous shape names a concrete term — literal/bound
callee defs, or a forwarded literal argument (its callarg event is
now recorded under printf/print ctx for non-str nested calls, so
`fwd(t"...").strings[0]` instantiates both ways).  Measured:
`mk(n).strings[0]`/`.value`, `print(mk(n))`, `str(mk(n))` and the
forwarding direct base gain call readback + instantiation +
discharge on both archs (full file Lean-checked, 0 sorries);
a field-returning method direct base gains the generic readback
on x86_64 and the frame-proof form (no readback claimed) on
arm64, its bound twin's pinned shape.  A BOUND direct `.value`
(`x = mk(n).interpolations[0].value`) still refuses by name on
both archs (struct-field-read word, no registered term) —
recorded remainder.  Tests: layer 22.

Locus (5) name-valued stores + param-arrived holders landed
(a20n491 r26): a store of a single-binding t-string literal NAME
(`s.t = u`, framed or rewritten one-field) is gated evidence in
both field scans (the literal store's twin), the readback scan's
new store arm tags `u` (its store read gated, site `("store",
None)`), the arrivals count excludes the name store as a holder
rebinding, and `_bind_one`'s intercept binds the store target the
sentinel instead of rendering the Var — framed and one-field
name stores tie with the field readback (and a `.value` read
after the store) on both archs, full file Lean-checked 0
sorries; layer 16's var pins flip.  A struct-PARAMETER holder's
gated field read ties callee-side on both archs (new arrivals
arm: declared Template field + gated sites; the emitter's
image-wide unanimity is the classification half).  Boundaries
pinned by name (layer 23): one-field param holder and
param-as-entry refuse at the emitter, a no-construction store
refuses `has no home`, and a plain alias `x = u` refuses at the
fold (sentinel word read) — the alias is not a store to a field.

Locus (6) name- and call-arrived list elements landed (a20n491
r26): `xs = [t]` (element a single t-string literal NAME) ties
exactly as the literal element does — the readback scan's element
arm tags the name, the plan aliases its binding info under the
element index (no second def/chain), the fold binds the list the
sentinel on a sentinel-valued element, and bound `.value` reads
resolve through the alias; ungated element loads still refuse by
name.  `xs = [mk(n)]` (element by call) builds and runs on both
archs through the new shared emitter door
(`list_element_template_base`: single ListExpr binding, literal
index, unanimous Template call element, element-store/append
tombstones) and ties at proof level by generic list readbacks
over the loaded element word
(`<fn>_template_list_read_<list>_<k>_<r>`) plus
instantiation/discharges to the callee's concrete def — full
files Lean-checked 0 sorries; a bound direct `.value` element
read has no registered term and keeps its refusal (recorded,
the locus-4 bound-direct remainder's container twin).  Tests:
layer 24 + two both-arch run rows.

Locus (7) `f"{t}"` measured, scope not expanded (a20n491 r26):
every fielded f-string refuses at the emitter on both archs with
the identical word — `f"{n}"` (Int field), `f"{s}"` (plain
string), `f"{t}"` (Template), `f"{str(t)}"` and `f"{t:>5}"` all
answer "an f-string literal on line N is refused on this path:
its value is its INTERPOLATED text, and this path has no buffer
to compose one in", while a field-less `f"hi"` folds and runs.
The boundary is the general f-string programme's, not a Template
door; `print(f"{t}")` refuses at print's %d-of-Template door
instead.  Pinned in layer 25 (both archs, Int control beside the
Template shape) so a future f-string landing fails it loudly.
No f-string code changed this round.

Round 26 wrap-up (a20n491, loci 1–7 above): `hw` discharged in
chain-conclusion form; multi-site distinct-callee non-leaf follow
+ halt-after-leaf-call; trap-stop structure on both disjunction
shapes; direct call-base readbacks + instantiations; name-valued
stores + struct-param holder readbacks; name- and call-arrived
list elements (emitter door + proof ties); `f"{t}"` boundary
measured.  Final counts on the finished tree (own fresh runs,
gb8): readback layers 1–25 + dead-binding test PASS (peak
4.2 GB); `TestCallProofs` + `TestX86TemplateTie` PASS (23 tests
by loader count on this tree — 21+2, also 23 at the r25 baseline
tree `ac3f132e6`, so delta zero against the recorded 25);
`test_formal_run.py` t-string set PASS=177 FAIL=0 (175 baseline
+ 2 new both-arch element rows); `dangling_doc_refs --ratchet`
clean (no file gained a citation).  No gate/bootstrap/native/
full check (owner's call); touches are formal-only except the
two emitters' additive subscript-base arms and the shared
`list_element_template_base` helper, covered by the run rows.

Still open here, in order: entry-state transport of the
discharged instantiations (a `templatePinned`-agreement lemma
over the argument-setup segment — the callee ENTRY state's
`TemplateAt` is not yet stated); the same-callee-twice
duplicate-target follow (return-address map step 2) and halts
behind source conditionals inside followed callees; the
trap-stop terminal proper (guard-premise forced walk) with it
the straight-line div shape; bound direct `.value` reads
(`x = mk(n).interpolations[0].value`, and the list-element
twin) — no registered term for a call base; one-field
param-holder and param-as-entry emitter classification (the
proof arrivals arm exists; the emitter doors do not classify a
bare param base); `f"{t}"` with the general f-string programme;
and the ELF container's own doc.  The doc stays open for this
remainder; its Done-when remains met.

### 2026-12-15 (twenty-seventh round, a20n494 census): ancestry of r26 stack re-verified; remainders (1)–(7) re-measured verbatim, both archs

Census on branch `work/a20n494-formal-pep750-tstring-proof-mo`
at HEAD `7e1d41ccc` (focus-lane resume; no code changed yet this
round):

- **Ancestry**: r26 census `19e297b7f`, loci1+2 `1b1141897`,
  locus3 `2d946920d`, locus4 `503457818`, locus5 `6a1b12d89`,
  locus6 `246bb3261`, locus7 `226c48e2b`, wrap-up `1e6ee2d94`,
  land merge `321a49afe`, prior merge `ac3f132e6`, and the r25
  A–G stack (`500826e17`, `9967ffd17`, `37eb8be43`, `82d74c680`,
  `d63863920`, `5d7d5547e`, `c7a499050`, `0f05ba6e1`), r24 land
  `f780077b9` ((a)–(d) `a814adc87`, `89661136d`, `b965df30a`,
  `87ab3a341`) and r23 `b33100e0d` are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted;
  "generator's own word" = tail after that phrase, verbatim):
  - **(1) Entry-state transport**: param supply (literal and
    via-name) and helper-return via-name GENERATE on both archs
    with `_instantiates_*` + `_discharges_*`, verbatim e.g.
    `theorem main_discharges_f_t_0 (n : UInt64) (w : UInt64)
    (mem : Nat → UInt8) (hT : TemplateAt mem w.toNat
    (main_template_0 n)) : … := by exact
    main_instantiates_f_t_0 n w mem w.toNat hT rfl` — `w`/`mem`
    are fresh arbitrary binders; NO theorem states `TemplateAt`
    at the callee ENTRY state, and no `templatePinned` lemma
    exists in `lib/` or `formal/` (grep: no hits).  The frame
    stores of the argument-setup segment change `mem`
    extensionally, so supplying the chain conclusion at the
    entry word is the missing transport, exactly as r26 left it.
  - **(2) Same-callee-twice + halt-behind-conditional**: same
    callee twice (non-leaf `f` calling `printf`, and leaf
    control `return a(n) + a(n)`) — arm64 refuses verbatim:
    "universal theorem: a call into the same image cannot be
    followed by this walk, and there are 2 calls into the same
    image (0x10000077c -> 0x100000804, 0x100000790 ->
    0x100000804) and two of them target the same callee: its
    blocks would be entered from two call sites, so one return
    address does not serve them and the block certificates
    cannot be told apart.  The machine model follows it --
    every byte is present, and the callee's `ret` returns
    through `x30` -- and so does the CFG walk, but only where
    the return address is a constant of the call rather than
    of the path.  The semantic model for the call is correct
    and emitted (see the `_go` definitions above); what is
    missing is the return-address map for the shape named
    above."  Halt behind a conditional inside the followed
    callee (`f` prints only under `if n > 0:`, then `main`
    prints/returns its result — both spellings) — arm64
    refuses verbatim: "universal theorem: the call at
    0x10000084c -> 0x100072084 is the halt address, and it is
    behind a CONDITIONAL, so whether the run reaches it is a
    fact about the test input rather than about the CFG. The
    theorem's premise is that it does, and `native_decide`
    checks it against the concrete entry state: when the run
    does not get there the premise is false and the proof
    fails on the generator's own belief about where the
    machine is. Refused here rather than left to fail that
    way -- which is what it did, with eleven Lean errors, on
    `if n > 100: printf("hi")` before this check. The semantic
    model is emitted and correct; the disjunction over the
    paths (one terminal per call, closed where the condition
    selects it) is emitted for the two-arm `if`/`else` shape
    and for the single-arm shape (all calls selected by one
    edge, the other arm call-free to the return)
    (`_two_path_call_terminals`); what is still refused is
    every other shape -- a call no path reaches, one condition
    gating several calls in one arm, or a third call.  A
    second call AFTER an unconditionally-reached first one
    needs no such disjunction and is proved (the theorem
    halts at the first)."  x86_64 generates all of (2)
    (halt-only in the walk sense; the plain controls are not
    Template shapes).  Distinct-callee non-leaf control
    generates on arm64 (r26 locus 2).
  - **(3) Trap terminal proper**: straight-line
    `printf("%d", 10 // n)` — arm64 refuses verbatim:
    "universal theorem: CFG decomposition unsupported for this
    function shape, and every instruction in its own code has
    a step, so the cause is not an unmodelled word: it is the
    call at 0x1000007c8 in main's own code, targeting
    0x100071e4c (OUTSIDE this export's own range [#0x100000714,
    #0x100000814)). The walk's CFG is the export's OWN range and
    it refuses any block of kind `bl`; the callee may well be in
    the image but it is outside the range this walk
    certificates. The other reasons this walk returns None are
    a shape with no `RET`, a block whose runs certificate is
    empty, and a fixed-fuel caller whose budget is below the
    instruction count."  Div in one arm generates on arm64 with
    the weakened disjunction and the `trap-stop terminal` NOTE,
    NO `reaches_trap_at` theorem.  x86_64 generates both.
  - **(4) Bound direct `.value`**: `x =
    mk(n).interpolations[0].value` — both archs refuse
    verbatim: "model: a struct field read has no value in the
    semantic model (a `UInt64 → UInt64` function over the
    source's arithmetic); refusing rather than modelling it
    as 0, which would be a false statement about the source".
    Return-position `return mk(n)….value` — arm64 refuses
    identically; x86_64 "generates" only through its
    placeholder degradation (identity `main_go`, NOTE claiming
    nothing) — never read as a tie.  Gated printf direct
    `.value` generates both archs with the call readback
    (r26 locus 4 control).
  - **(5) One-field param-holder / param-as-entry**: one-field
    struct parameter (`get(s: S)` reading `s.t`, construction
    in caller) — both archs refuse at the emitter:
    "get: 's.strings' is a field access through 's', and this
    path has no way to say what 's' holds" (truncated tail:
    the binding-establishment refusal).  Param-as-entry
    (`def main(s: S)` reading `s.t.strings[0]`) — both archs
    refuse: "s.t.strings reads a field of a field through the
    receiver s and reached a value position, where a frame
    slot has no second layout to offer".  No-construction
    store (`s.t = …` with no `s` binding) — both archs refuse:
    "main: 's' has no home" (full tail as r26).  Multi-field
    param-holder control generates both archs with
    `get_template_field_read_s_t_0` (r26 locus 5).
  - **(6) Bound direct `.value` list element**: `xs =
    [mk(n)]; x = xs[0].interpolations[0].value` — both archs
    refuse with (4)'s verbatim struct-field-read word.
    Name-arrived and literal-element bound `.value` controls
    generate both archs (r26 locus 6); gated call-element
    `.value` generates both archs with
    `main_template_list_read_xs_0_0` + instantiation.
  - **(7) `f"{t}"`**: both archs refuse at the emitter with
    the general f-string word ("an f-string literal on line
    3 is refused on this path: its value is its INTERPOLATED
    text, and this path has no buffer to compose one in"),
    identically for the Int control `f"n={n}"`.  Measured
    only; scope not expanded this round (prompt (7)).

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close): (1) `templatePinned` entry-state transport
lemma + `_carries_*` companions discharging from the chain
conclusion at the callee entry word; (2) duplicate-target
return-address map (same-callee-twice) + conditional-halt
disjunction inside followed callees; (3) trap terminal proper
via the guard-premise forced walk + straight-line div;
(4) bound direct `.value` registration (`_expr_go` call-base
arm answering the callee's field term, the literal-base twin);
(5) one-field param-holder / param-as-entry emitter
classification doors (annotation+param evidence, the
construction doors' twin); no-construction stores stay refused
(pinned); (6) bound direct `.value` list-element registration
(the (4) twin through the list registration); (7) `f"{t}"`
measured only.  Baselines to delta against (own fresh counts
this round, to be re-run on the finished tree): `test_formal_run.py`
t-string FAIL=0 (177 at a20n491), readback layers 1–25,
`TestCallProofs` + tie 23.

Locus (1) entry-state transport landed (a20n494 r27):
`lib/Extern.lean` gains the `TemplatePinned` predicate (byte
agreement of two memories on every byte `TemplateAt` reads — the
24 struct bytes, each slot word, each run through `mem`'s own
pointer words, and each record's 32 bytes + runs), the
`InterpolationPinned` twin, and the `templatePinned` transport
lemma (proved, no `sorry`: struct/slot reads transport by
`mem_read_u64_eq_of_agree`, runs by `cstringBytes_at_of_agree`,
records by `interpolationAt_of_interpolationPinned`).  Every
`_discharges_*` companion gains a `_carries_*` companion
(`_template_carry_text`, shared chunks, both archs, all four
supply shapes): GIVEN the chain-conclusion `TemplateAt` at the
returned memory and `TemplatePinned` to the callee ENTRY memory,
THEN the readback conclusion over the ENTRY memory — the
callee-entry `TemplateAt` is now STATED (as the transport's
intermediate `hT'`).  NOT claimed: discharging `TemplatePinned`
itself from a walked argument-setup segment (the call-step
composition's remaining half — the frame stores preserving the
pinned bytes is the hypothesis).  The arrival-conclusion helper
is generalised over its memory binder so both states share one
spelling.  Tests: readback layer 26 (all four shapes both archs
+ param full file Lean-checked 0 sorries); library builds.
Docs: `_template_discharge_text`/`_template_instantiation_text`
docstrings still describe the pre-carry state for the DISCHARGE
theorem itself (true of that theorem); the carry docstring
states the transport honestly.

Locus (2) same-callee-twice + conditional halt, attempted
boundedly and NOT landed (a20n494 r27): lifting the
duplicate-target check in `_same_image_call_plan` experimentally
measured both halves.  Leaf duplicate (`return a(n) + a(n)`):
generation dies in the walk — `unsupported same-image call
continuation to 0x1000007ec` (`entry_bi in path` at the second
entry: the first entry's blocks are still on the emit stack when
the continuation reaches the second `BL`).  Non-leaf duplicate
(`f` prints, called twice): generation SUCCEEDS with no
duplicate theorem names, but the file is FALSE — Lean rejects it
(`native_decide` decides the run-equals-`mojo` statement false):
the shared callee's block certificates are parameterised by
nothing, so the second entry is certified with the first site's
return address.  That is precisely the hazard the refusal names,
now measured rather than asserted.  The precise remaining
programme: return-address-keyed block certificates (the walk's
`emit_block` path must pop-or-parameterise a re-entered callee,
and each entry's certificates must state their own `ret_to`) —
the doc's step 2, unchanged.  Halt behind a conditional inside a
followed callee keeps its verbatim refusal (census): accepting
it needs a disjunction terminal INSIDE the callee walk, the same
shape as locus (3)'s trap terminal.  No code changed for (2);
the check and its refusals stand, pinned by the existing
plan-unit and REFUSED-table pins.

Locus (3) trap terminal proper, straight-line div (a20n494
r27): NOT attempted past the recorded measurement, deliberately.
Three prior rounds measured the same wall from three sides
(r18: gate removed experimentally, walk returns None at the
recursion arm past the codegen guard; Slice G: halt_only walk
exiting at the trap falls into the same recursion arm; r26
locus 3: structure on both disjunction shapes landed, terminal
proper still needs the guard-premise forced walk).  The
straight-line shape adds a logical point the arm shapes do not
face: its halt statement ("the run reaches the div-helper call")
is FALSE at `n = 0` — the run traps at the guard instead — so
no relaxation of any guard can state it; the terminal proper is
a NEW disjunction kind (`reaches halt OR reaches trap stop`),
with both forced walks conditioned on the codegen-invented
guard branch, which carries no source-condition fact for
`_gen_universal_e2e_cfg`'s forced walk to take.  Loci, in order:
`_gen_universal_e2e_cfg` (a trap terminal beside the existing
two-path/single-arm terminals, each with its own forced walk
whose premise is the guard edge), `_two_path_call_terminals`
(accept the unconditional-trap shape), `_cfg_decomposition_refusal`
at `generate_arm64_proof` (name the new disjunction instead of
the generic unsupported).  The div-in-arm weakened form and the
straight-line verbatim refusal stand (layer 21 pins).

Locus (4) bound direct `.value` landed (a20n494 r27): a
value-position read over a direct call base
(`x = mk(n).interpolations[0].value`, `return mk(n)….value`)
terms on both archs as the callee field EXPRESSION rendered in
the caller's env with callee params bound to the call's argument
terms (plan-head registry `_register_tstring_call_bases` keyed
`(typed, id(call))` on the `_Scope`; unanimous literal/bound
shapes only, `_tstring_call_value_term` in both fold arms).
`_tstring_direct_call_sites` records value-position sites
(`("value", i)`), so the shape carries the generic call readback
+ instantiation + discharge + carry companions like the gated
twin.  Measured: bound and return generate both archs (return
`main_go` IS the field term; x86 placeholder degradation gone
for the shape, pinned); layer 22's refusal pin flips; layer 27
pins + bound full file Lean-checked 0 sorries.  Boundaries
pinned: a FORWARDED-parameter callee (`fwd(t"…").…value` bound)
names no concrete field nodes and keeps the struct-field-read
refusal both archs.  Incidental probe (not a pin): an arm64
return over a computed-argument call (`mk(n * 2)` with field
`n + 1`) stops at the walk's CFG-decomposition refusal while
x86_64 generates the correctly-substituted term — the walk
family of locus (3), not this locus.

Locus (5) param-evidence emitter classification landed
(a20n494 r27): shared doors `param_template_base` (bare rewritten
base of a parameter annotated with a one-field struct whose sole
field is declared `Template`) and `param_field_template_base`
(MemberExpr twin, any field count) in `formal/model/structs.py`,
wired into both emitters' `_template_base_by_construction`
IdentExpr/MemberExpr arms.  Evidence is the parameter's declared
struct type (the multi-field param door's class; the caller's
word, not an uninitialized frame slot), with a rebinding
tombstone.  Measured: one-field param holder
(`get(s: S)` reading `s.t`, construction in caller) builds,
runs (`[n=]`, value `10`), and PROVES on both archs with the
callee field readback (two new both-arch run rows; layer 23's
one-field pin flips).  Param-as-entry (`def main(s: S)`):
the image builds on both archs (classification landed; the
emitter's field-of-field refusal is gone, pinned by its
absence); x86_64 proves with the field readback, arm64 stops
at the universal walk's CFG-decomposition refusal for the
struct-param entry shape — the walk family, recorded, not the
emitter.  No-construction stores keep their pinned `has no
home` refusal both archs (unchanged).

Locus (6) bound call-element `.value` landed (a20n494 r27):
`xs = [mk(n)]; x = xs[0].interpolations[0].value` (and the
returned twin) term on both archs as the element call's field
rendered over its arguments — locus (4)'s mechanism through the
list registration (`tstring_list_call_bases` keyed
`(typed, list, index)`; `_tstring_list_call_value_term` in both
fold arms; the shared `_registered_field_term` rendering).
`_tstring_list_call_sites` records value-position sites, so the
shape carries the generic list readback + instantiation +
discharge + carry companions.  The element-binding rule is
factored into ONE `_list_call_element_map` both the gated scan
and the registration read (record() refactored to parts; no
synthetic nodes).  Measured: bound + return generate both archs
(return `main_go` is the field term); name-arrived control
unchanged; layer 28 pins + bound full file Lean-checked 0
sorries.

Locus (7) `f"{t}"` measured only (a20n494 r27, scope not
expanded per the lane brief): re-measured this round on both
archs at the emitter (`--no-prove`): `printf("%s", f"{t}")`,
`f"n={n}"` (Int field) and `f"{s}"` (plain string) all refuse
with the identical word ("an f-string literal on line N is
refused on this path: its value is its INTERPOLATED text, and
this path has no buffer to compose one in"); a field-less
`f"hi"` folds and runs (`hi`, rc 0); `print(f"{t}")` refuses at
print's `%d`-of-Template door instead.  The boundary is the
general f-string programme's, not a Template door; layer 25's
pins stand.  No f-string code changed.

Round 27 wrap-up (a20n494, loci 1–7 above): entry-state
transport (`TemplatePinned` + `templatePinned` lemma +
`_carries_*` companions at all four supply shapes); loci (2)
and (3) attempted/recorded programmes with measured blockers
(duplicate-target lift measured FALSE at Lean; trap terminal
needs a new halt-or-trap disjunction kind — the straight-line
halt statement is false at `n = 0`); bound direct `.value` and
bound call-element `.value` term with readback ties; param-
evidence emitter classification (one-field param holder
builds/runs/proves both archs; param-as-entry builds both,
x86 proves, arm64 at the walk); `f"{t}"` boundary re-measured.
Final counts on the finished tree (own fresh runs, gb8):
readback layers 1–28 + dead-binding PASS (peak 4.3 GB);
`TestCallProofs` + `TestX86TemplateTie` PASS (23 tests, delta
zero vs the recorded baseline; 24 with the dead-binding test);
`test_formal_run.py` t-string set PASS=179 FAIL=0 (177 at
a20n491 + 2 new both-arch param-holder rows);
`dangling_doc_refs --ratchet` clean (no file gained a citation).
No gate/bootstrap/native/full check (owner's call); touches are
formal-only (proof generator, both formal emitters' additive
classification arms, the shared struct doors, `lib/Extern.lean`),
covered by the rows above.  No stdlib run owed (formal-only,
per the standing lane precedent).

Still open here, in order: discharging `TemplatePinned` from a
walked argument-setup segment (call-step composition — the
transport lemma is proved and the entry-state conclusion
stated, the agreement itself is still a hypothesis); the
same-callee-twice duplicate-target follow (return-address-
keyed block certificates; lifting the check measured a FALSE
proof) and halts behind conditionals inside followed callees
(disjunction terminal inside the callee walk); the trap-stop
terminal proper (guard-premise forced walk as a halt-or-trap
disjunction) with it the straight-line div shape; forwarded-
parameter bound direct `.value` (`fwd(t"…").…value` bound —
no concrete field nodes); param-as-entry arm64 proof (walk
CFG refusal, emitter classification landed); `f"{t}"` with the
general f-string programme; and the ELF container's own doc.
The doc stays open for this remainder; its Done-when remains
met.

### 2026-12-15 (twenty-eighth round, a20n498 census): ancestry of r27 stack re-verified; remainders (1)–(5) re-measured verbatim, both archs

Census on branch `work/a20n498-formal-pep750-tstring-proof-mo`
at HEAD `337b7c378` (focus-lane resume; no code changed yet this
round):

- **Ancestry**: r27 locus1 `9fa98360b`, locus2 `a0db3359b`,
  locus3 `428b329c5`, locus4 `4060e38e5`, locus5 `9180dc9c8`,
  locus6 `f781f46cd`, locus7 `76f48c75f`, wrap-up `21f312352`
  and land merge `337b7c378` are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted;
  "generator's own word" = tail after that phrase, verbatim;
  one gb8 run, peak 0.5 GB):
  - **(1) `TemplatePinned` discharge**: param supply (literal),
    helper-return via-name, and forwarding all GENERATE on both
    archs with `_instantiates_*` + `_discharges_*` + `_carries_*`,
    and every carry still takes the agreement as a fresh
    hypothesis verbatim, e.g. `theorem main_carries_f_t_0 (n :
    UInt64) (w : UInt64) (mem : Nat → UInt8) (memEntry : Nat →
    UInt8) (hT : TemplateAt mem w.toNat (main_template_0 n))
    (hPin : TemplatePinned mem memEntry w.toNat
    (main_template_0 n))` concluding over `memEntry` via
    `templatePinned hPin hT` — the entry-state `TemplateAt` is
    stated as the intermediate `hT'`, but NO theorem discharges
    `TemplatePinned` from a walked argument-setup segment.
  - **(2) Same-callee-twice + conditional halt in callee**:
    same callee twice (non-leaf `f` calling `printf`, and leaf
    control `return a(n) + a(n)`) — arm64 refuses verbatim:
    "universal theorem: a call into the same image cannot be
    followed by this walk, and there are 2 calls into the same
    image (0x10000077c -> 0x100000804, 0x100000790 ->
    0x100000804) and two of them target the same callee: its
    blocks would be entered from two call sites, so one return
    address does not serve them and the block certificates
    cannot be told apart."  Halt behind a conditional inside
    the followed callee (`f` prints only under `if n > 0:`) —
    arm64 refuses verbatim with the "behind a CONDITIONAL, so
    whether the run reaches it is a fact about the test input
    rather than about the CFG" halt-address refusal (census
    r27 (2) wording).  x86_64 generates all of (2).
  - **(3) Trap terminal proper**: straight-line
    `printf("%d", 10 // n)` — arm64 refuses verbatim:
    "universal theorem: CFG decomposition unsupported for this
    function shape … it is the call at 0x1000007c8 in main's
    own code, targeting 0x100072210 (OUTSIDE this export's own
    range [#0x100000714, #0x100000814))."  Div in one arm —
    arm64 GENERATES with the Slice G weakened disjunction and
    the `trap-stop terminal` NOTE, and NO `reaches_trap_at`
    theorem.  x86_64 generates both.
  - **(4) Forwarded bound direct `.value` + param-as-entry**:
    `x = fwd(t"n={n}").interpolations[0].value` — both archs
    refuse verbatim: "model: a struct field read has no value
    in the semantic model (a `UInt64 → UInt64` function over
    the source's arithmetic); refusing rather than modelling
    it as 0".  Returned twin — arm64 refuses identically;
    x86_64 "generates" only through its placeholder
    degradation (never read as a tie).  Param-as-entry
    (`def main(s: S)` reading `s.t.strings[0]`, multi-field and
    one-field) — arm64 refuses with (3)'s verbatim CFG-
    decomposition/OUTSIDE wording; x86_64 generates.  The
    one-field param-holder control (`get(s)` with construction
    in caller) generates on both archs (r27 locus 5).
  - **(5) `f"{t}"`**: `printf("%s", f"{t}")` refuses at the
    emitter on both archs with the general f-string word ("an
    f-string literal on line 3 is refused on this path: its
    value is its INTERPOLATED text, and this path has no
    buffer to compose one in").  Measured only; scope not
    expanded (lane brief (5)); ELF stays its own doc.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close): (1) discharging `TemplatePinned` from a
walked argument-setup segment (call-step composition); (2)
return-address-keyed duplicate-target certificates +
conditional halts inside followed callees; (3) trap terminal
proper (halt-or-trap disjunction, guard-edge forced walks) +
straight-line div; (4) forwarded-parameter bound direct
`.value`; param-as-entry arm64 proof (walk CFG); (5) `f"{t}"`
measured only.  Baselines to delta against (own fresh counts
this round, to be re-run on the finished tree): `test_formal_run.py`
t-string set 179/0 (a20n494 tree, parent-recorded), readback
layers 1–28, `TestCallProofs` + tie 23.

Locus (4) forwarded-parameter bound direct `.value` landed
(a20n498 r28): `_register_tstring_call_bases`'s field-node
computation gains the forwarded arm — a callee whose unanimous
shape is `("param", p)` names the CALL ARGUMENT's field nodes
(a t-string literal argument, or a name with a readback-eligible
t-string binding in the caller, single hit only), registered
`"forwarded"` so `_registered_field_term` renders them in the
caller's env directly (no callee-parameter binding; the
argument has no word term).  The list twin rides the same arm
through `_list_call_element_map`.  Measured: bound, returned,
via-name, and list-element forwarded `.value` generate on both
archs with call/list readback + instantiation (`shape_term`'s
param arm already named the argument's concrete term) +
discharge + carry companions; the returned `main_go` IS the
field term (`n`) on both archs, x86_64 placeholder degradation
gone for the shape.  Boundaries pinned by name (layer 29): a
forwarded argument that is the caller's own Template parameter
names no concrete nodes (arm64 refuses struct-field-read; x86_64
only its identity placeholder claiming nothing) and a
nested-call argument (`fwd(mk(n))`) keeps the struct-field-read
refusal on both archs.  Tests: readback layers 1–29 PASS (one
gb8 run, peak 4.4 GB; layer 27's forwarded refusal pin flips,
bound forwarded file Lean-checked 0 sorries at layer 29).

Locus (1) `TemplatePinned` composition toolkit landed, segment
discharge premise named (a20n498 r28): `lib/Extern.lean` gains
`TemplatePinnedAddr`/`InterpolationPinnedAddr` (the pinned bytes
one at a time, named through `mem`'s pointer words exactly as
`TemplatePinned` names them), `templatePinned_of_pinnedAddr_agree`
+ `templatePinned_pinnedAddr` (the two readings of pointwise
agreement), `templatePinned_refl`, `templatePinned_trans`
(pointer-word agreement at the middle memory makes the hops pin
the same bytes), and `templatePinned_mem_write_u64_outside` /
`templateAt_mem_write_u64_outside` (one 8-byte store disjoint
from every pinned byte preserves both facts, via ProofLib's
`memw_untouched`) — all proved, no `sorry`, library rebuilt and
probe-checked (the new names resolve in the built `Extern.olean`
at 0 sorries).  Every `_carries_*` gains a `_pins_*` companion
(all four supply shapes, both archs): the structured
`TemplatePinned` hypothesis replaced by pointwise agreement
`∀ x, TemplatePinnedAddr mem w.toNat <term> x → memEntry x =
mem x`, discharged through `templatePinned_of_pinnedAddr_agree`
into the carry.  NOT claimed, precisely: supplying that
pointwise agreement FROM a walked argument-setup segment.  The
per-store lemmas compose a segment whose stores are each proved
disjoint from the pinned set, but disjointness itself (frame
store addresses vs the heap bytes `TemplateAt` pins — a
heap-vs-frame freshness fact no constructor contract states:
`TemplateNewReturns.res` names the address, never its range) is
the remaining premise, now isolated to that one fact; a walk
certificate discharging it per store is the call-step remainder.
Tests: readback layers 1–30 PASS (one gb8 run, peak 4.4 GB;
layer 30 new — pins text at param/return/direct shapes both
archs, library source pins, Lean coverage through layer 26's
param full-file check of the same generated file).

Locus (2) same-callee-twice, attempted boundedly and NOT landed
(a20n498 r28): with BOTH the plan duplicate-target check and
`emit_block`'s `entry_bi in path` raise lifted experimentally
(reverted after measurement; tree clean of the experiment),
the leaf duplicate (`return a(n) + a(n)`) dies in the walk at
`unsupported: loop back-edge to block 9` (the second entry is
reached while the first entry is still on the emission path),
and the non-leaf duplicate generates a file Lean REJECTS
(`... = mojo 10 is false`, a `native_decide` counterexample on
the run statement — the shared callee's certificates still
conflate the two return addresses).  The precise remaining
programme is unchanged and now doubly measured:
return-address-keyed block certificates in `emit_block` (the
nested-emission path, `run_info`'s per-block certificates and
their `ret_to` exit fact), after which the plan check falls.
Conditional halts inside followed callees keep their verbatim
refusal (census (2)): a disjunction terminal inside the callee
walk is locus (3)'s family.  No code changed for (2); the check
and its pins stand.

Loci (3)+(4b) straight-line trap weakening + param-as-entry
arm64 landed (a20n498 r28): the `halt_only` pre-BL trap guard
refused shapes whose statement the builder ALREADY weakens —
`_none_br` is `True` whenever `_trap_stop`/`_trap_branch_reach`
fires, and the walk closes a trap `BL` arm at its stop under
that statement (`_emit_trap_bl_closure`).  The caller now
computes `halt_trap_weaken` ONCE (`generate_arm64_proof`, from
the shared `_cfg_trap_analysis`/`_cfg_pre_bl_reachable_indices`:
a pre-BL trap reachable crossing NO source conditional) and
passes it to the walk, whose guard spends it only at
`fuel is None` (dylib `total_of_halts` walks keep the refusal);
the boundary NOTE's none-arm sentences are conditionalized on
the same flag, so note and statement cannot disagree (the
non-weaken text is byte-identical).  Measured: straight-line
`printf("%d", 10 // n)` and param-as-entry
(`s.t.strings[0]` bound-check guard at 0x100000768, trap arm
block 0x100000790) both GENERATE arm64 with
`main_reaches_call_at_*` at `| none => True` plus the NOTE
naming the halt-or-trap form, Lean-checked 0 sorries both;
param-as-entry now proves on arm64 with
`main_template_field_read_s_t_0` like x86_64 (layer 23 flip).
Boundaries kept by construction and pinned: source-crossed
traps (the overflow-guard arms shape) keep their verbatim
refusal (`TestAReachableCallBehindAnOverflowGuard` green);
fuel/dylib walks unchanged; no `reaches_trap_at` theorem is
claimed anywhere — the weakened match arm IS the halt-or-trap
statement, and a standalone trap-reachability theorem remains
unclaimed.  Incidental, recorded: straight-line overflow
guards before a call (`n + 1`, `n * 3`) close weakened the
same way (Lean-checked), so the spend is the straight-line
family's, not div's alone.  Tests: readback layers 1–30 PASS
(layer 5 + layer 21 straight-line pins flip to generated +
Lean-checked, layer 23 arm64 flip); neighbours PASS —
`TestCallProofs` + `TestX86TemplateTie` + overflow/merge/
same-image classes + dead-binding test (32 tests, one gb8 run).

Locus (5) `f"{t}"` measured only (a20n498 r28, scope not
expanded per the lane brief): re-measured at the emitter
(`--no-prove`) on both archs — `f"{t}"`, `f"n={n}"` (Int field)
and `f"{s}"` (plain string) all refuse with the identical
general f-string word; a field-less `f"hi"` folds and builds;
`print(f"{t}")` refuses at print's `%d`-of-Template door
instead.  The boundary is the general f-string programme's;
layer 25's pins stand (green in the readback run above).

Round 28 wrap-up (a20n498, loci 1–5 above): census (ancestry
of the r27 stack + verbatim re-measure (1)–(5) both archs);
`TemplatePinned` composition toolkit (`TemplatePinnedAddr`,
refl/trans/write-outside, proved) + `_pins_*` companions at
all four supply shapes; forwarded-parameter bound direct
`.value` (and list twin) term with full companions;
straight-line trap weakening spent via `halt_trap_weaken`
(div + param-as-entry arm64 landed, NOTE conditionalized,
source-crossed/fuel refusals preserved); same-callee-twice
attempted boundedly, measured false/dead both ways, check
stands; `f"{t}"` boundary re-measured.  Final counts on the
finished tree (own fresh runs, gb8): readback layers 1–30 +
dead-binding PASS; `TestCallProofs` + `TestX86TemplateTie`
PASS (23 tests, delta zero vs the recorded baseline);
overflow/merge/same-image neighbour classes PASS (in the
32-test batch above); `dangling_doc_refs --ratchet` clean.
No gate/bootstrap/native/full check (owner's call); touches
are formal-only (`lib/Extern.lean`, the shared proof
generator; emitters and run rows untouched — the merged
`test_formal_run` re-verification is the parent lane's).

Still open here, in order: discharging pointwise pinned
agreement from a walked argument-setup segment (per-store
disjointness vs the pinned heap bytes — a heap-vs-frame
freshness fact no constructor contract states; the toolkit
above is the composition half); the same-callee-twice
duplicate-target follow (return-address-keyed block
certificates; both lifts measured dead/false this round)
and halts behind conditionals inside followed callees
(disjunction terminal inside the callee walk); a standalone
`reaches_trap_at` theorem (the weakened match arm is the
halt-or-trap statement for straight-line shapes; source-
crossed traps keep their refusal); `f"{t}"` with the general
f-string programme; and the ELF container's own doc.  The
doc stays open for this remainder; its Done-when remains
met.

### 2026-12-15 (twenty-ninth round, a20n501 census): ancestry of r28 stack re-verified; remainders (1)–(3) re-measured verbatim, both archs

Census on branch `work/a20n501-formal-pep750-tstring-proof-mo`
at HEAD `473b032e3` (focus-lane resume; no code changed yet this
round):

- **Ancestry**: r28 census `1b858f079`, locus4 `95520403b`,
  locus1 `0643ad831`, loci3+4b `5345092c4`, wrap-up `c33bd2a7f`
  and land merge `473b032e3` are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted;
  "generator's own word" = tail after that phrase, verbatim):
  - **(1) Heap-vs-frame freshness / `TemplatePinned` discharge**:
    param supply (literal argument to a `Template` parameter
    read as `t.strings[0]`) and helper-return via-name
    (`t = mk(n)`, then `t.strings[0]`) GENERATE on both archs
    with `_instantiates_*` + `_discharges_*` + `_carries_*` +
    `_pins_*`, and every `_pins_*` still takes the pointwise
    agreement as a fresh hypothesis verbatim, e.g. `theorem
    main_pins_f_t_0 (n : UInt64) (w : UInt64) (mem : Nat → UInt8)
    (memEntry : Nat → UInt8) (hT : TemplateAt mem w.toNat
    (main_template_0 n)) (hAgree : ∀ x, TemplatePinnedAddr mem
    w.toNat (main_template_0 n) x → memEntry x = mem x)` — NO
    freshness statement names the pinned heap bytes against a
    frame interval, and no theorem discharges the agreement
    from a walked argument-setup segment's stores (grep over
    `lib/`: `TemplatePinnedAddr` exists only as the pointwise
    reading of agreement; no constructor contract states a
    range for the returned heap object).
  - **(2) Same-callee-twice + conditional halt in callee**:
    same callee twice, non-leaf `f` (`printf` then `n + 1`,
    called as `f(n) + f(n)`) and leaf control `a`
    (`return n + 1`, `a(n) + a(n)`) — arm64 refuses both
    verbatim: "universal theorem: a call into the same image
    cannot be followed by this walk, and there are 2 calls
    into the same image (0x100000778 -> 0x1000007ec,
    0x10000078c -> 0x1000007ec) and two of them target the
    same callee: its blocks would be entered from two call
    sites, so one return address does not serve them and the
    block certificates cannot be told apart."  Halt behind a
    conditional inside the followed callee (`f` prints only
    under `if n > 0:`, `main` returns `f(n)`) — arm64 refuses
    verbatim: "universal theorem: the call at 0x100000828 ->
    0x10007258c is the halt address, and it is behind a
    CONDITIONAL, so whether the run reaches it is a fact
    about the test input rather than about the CFG."  x86_64
    generates all of (2).
  - **(3) Standalone trap theorem**: straight-line
    `printf("%d", 10 // n)` GENERATES on arm64 with the r28
    spent weakening (`main_reaches_call_at_*`, `none =>
    True`) and NO `reaches_trap_at` theorem anywhere in the
    file; div-in-one-arm likewise generates with the
    `trap-stop terminal` NOTE and weakened disjunction, no
    standalone trap-reachability theorem.  x86_64 generates
    both.
  - **`f"{t}"` boundary** (measure-only this lane): both
    archs refuse at the emitter with the general f-string
    word, identically for the Int control `f"n={n}"`
    ("an f-string literal on line N is refused on this path:
    its value is its INTERPOLATED text, and this path has no
    buffer to compose one in").  ELF remains its own doc,
    untouched.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close): (1) heap-vs-frame freshness statement at
the `lib/Extern.lean` layer (pinned heap bytes outside a frame
interval) + the per-store/list discharge path composing
`templatePinned_mem_write_u64_outside` over a walked segment,
with `_freshens_*` companions citing it from each `_pins_*`
shape; the freshness premise itself (constructor-returned
heap range vs frame range) is the one named hypothesis the
walk must eventually supply, ledgered at a Scaffold leaf if
stated as a theorem there.  (2) return-address-keyed
`emit_block` visits (path keys and per-visit hypothesis names
keyed by `ret_to`, so a second entry to the same callee does
not shadow/conflate the first's certificates), then the plan's
duplicate-target check falls for the shapes the keyed walk
closes; conditional halts inside followed callees measured
and either landed as a callee-internal disjunction terminal
or recorded bounded with its verbatim refusal.  (3) a
standalone `reaches_trap_at` theorem (halt-or-trap proper:
the trap stop stated reachable under its guard premise,
beside the weakened `reaches_call_at`).  `f"{t}"` measured
only.  Baselines to delta against (own fresh counts this
round, to be re-run on the finished tree): readback layers
1–30, `TestCallProofs` + `TestX86TemplateTie` 23,
`tstring` set in `test_formal_run.py` (parent re-verifies
the merged run).

Locus (1) heap-vs-frame freshness structure landed (a20n501
r29): `lib/Extern.lean` gains `TemplateHeapFresh` (every
`TemplatePinnedAddr` byte of a Template at `mem` lies outside a
frame interval `[lo, hi)`), the pinned-set congruence pair
(`interpolationPinnedAddr_congr` / `templatePinnedAddr_congr`:
under `TemplatePinned` the two memories name the same pinned
addresses, through the struct/slot/record pointer words), the
segment fold `mem_write_u64_list`, and the discharge lemmas
`templatePinned_mem_write_u64_list_of_disjoint` (induction over
the segment, disjointness rewritten along the congruence at each
hop) + `templatePinned_mem_write_u64_list_of_heapFresh` /
`templateAt_mem_write_u64_list_of_heapFresh` (freshness +
stores-in-frame ⇒ agreement / transported `TemplateAt`) — all
proved, libraries rebuilt, `#print axioms` shows no `sorryAx`
(propext/Quot.sound only).  Every `_pins_*` gains a `_freshens_*`
companion (all four supply shapes, both archs): the pointwise
agreement hypothesis replaced by `TemplateHeapFresh` +
`hEntry` (entry memory = the segment folded) + `hFrame` (stores
in `[lo, hi)`), discharged through the fold lemma into the
carry — no `sorry`.  NOT claimed, precisely: supplying
`TemplateHeapFresh` for a concrete constructor return (no
contract states a heap range: `TemplateNewReturns.res` names an
address, `CtorReturn` carries no range field) nor `hEntry`/
`hFrame` from a concrete walked segment — those three premises
are now the named remainder, isolated to interval freshness +
segment identity, where `_pins_*` carried per-byte agreement.
Tests: new freshens test (source pins, all four shapes both
archs, param full file Lean-checked 0 sorries) PASS (gb8,
peak 4.1 GB).  No Scaffold hole was needed: the freshness
statement and its discharge path are proved; the unproved
premise stays a hypothesis in the companions' signatures, the
same discipline `_pins_*` already used.

Locus (2) return-address-keyed duplicate-target follow +
conditional halt in a followed callee landed (a20n501 r29):
`emit_block` visits are keyed by `(block, ret_to)` (a sequential
re-entry under its own site's constant return address is a fresh
visit, not a back-edge; a genuine back-edge within one entry
keeps its key and still dies; recursion is still refused first
by the plan, so no key can nest), and a repeat entry's
per-visit hypotheses (`hpc_{bi}`, `s_{bi}`, `hsid_{bi}`, the
cbz/bl/trap-closure names, `s_pc_facts` keys) take a
`_r<ret_to>` suffix so the two entries cannot shadow/conflate
each other — first entries are byte-identical to before.  The
plan's duplicate-target check is gone.  Measured: leaf
duplicate (`a(n) + a(n)`) generates with suffixed names and
Lean-checks at 0 sorries; non-leaf duplicate (`f` prints,
called twice) generates the halt theorem but its
`_post_extern_given_callee_returns` continuation re-executes
the halt call (classical `… = mojo 10 is false`, re-measured
this round) — now omitted by name via a continuation
re-entry scan in `_gen_extern_test` (CFG reachability from
past the halt call over intra-image edges, bounded-stop calls
excluded) with a NO-GIVEN-CALLEE-RETURNS NOTE, and the file
Lean-checks at 0 sorries.  Conditional halt inside a followed
callee (`f` prints only under `if n > 0:`, `main` returns
`f(n)`) lands as the single-arm disjunction: selection asked
relative to the callee entry, the selecting proposition
rendered from the callee's own conditions over the entry
binder (explicit-`src` forced edges; every call site must pass
the entry parameter itself, recorded in
`_callee_two_path_src`), call/return terminals forced-walked
through the followed call — generates on arm64, Lean-checks
with the one standard walk-terminal leaf in the return
terminal; the `hprior` proof for a bl-entered block now
unfolds the caller's chain (the argument register's value
lives there).  Tests: flipped duplicate pins (plan unit,
generation + suffix pin), `TestSameImageCallLean` duplicate
test (both shapes Lean 0 sorries + omission NOTE pin),
conditional-halt test (both archs generation, arm64 Lean) —
PASS (one gb8 run, 6 tests, peak 5.1 GB).  Recorded
limitations: a duplicate callee containing a source
conditional whose `hprior` facts are emitted on the repeat
entry still uses plain prior-block names (`hprior_{pb}`) —
generation there fails Lean rather than stating falsely;
range-loop contracts inside a twice-entered callee are
likewise unkeyed (`_emit_range_back_edge_tail` references
plain names).

Locus (3) standalone `reaches_trap_at` landed (a20n501 r29):
beside the weakened straight-line reaches theorem, the file
now carries `main_reaches_trap_at_<stop>` — reachability OF
the bounded stop (`match go_exit … trap_pc | some => True |
none => False`) under the guard premise
(`hsel : ¬(n ≠ 0)`), proved by a forced walk on the guard
edge (explicit-`src` forced edge, locus 2's machinery) with
`trap_exit` forcing the `none => False` arm, a hit-close at
the trap block's entry (`arm64_go_exit_hit`, no `_adv` emitted
for a block whose run contains the exit — its advance lemma
is false there), and `_straight_line_trap_at`'s
meet-over-paths register provenance (guard register provably
the entry binder; a load-sourced guard such as the Template
bound-check answers None and keeps the weakened form alone).
Emitted only for r28's straight-line weaken shape
(`halt_trap_weaken`, no source conditional crossed): div-in-arm
and two-arm shapes keep their weakened disjunctions and
`trap-stop terminal` NOTEs, pinned `assertNotIn`.  En route,
two latent DFS bugs the guard-only walk exposed and fixed:
`_i` unbound when there are no source-cond blocks (the
planner path normally masks it), and the branch-value-flow
sanity raise refusing register-CBZ guards (no flag lemma by
construction) — explicit-src forced blocks are exempt, their
`hcond` being proved against the caller's text.  Measured:
straight-line `10 // n` generates with the trap theorem and
Lean-checks at 0 sorries; div-in-arm unchanged.  Tests:
straight-line pins flip (layers 5/21), readback layers 1–30
PASS after all loci (gb8, peak 4.4 GB — the r28 baseline
peak).

Round 29 wrap-up (a20n501, loci 1–3 above): census (ancestry
of the r28 stack + verbatim re-measure (1)–(3) both archs);
heap-vs-frame freshness structure (`TemplateHeapFresh` +
pinned-set congruence + segment fold discharge, proved) with
`_freshens_*` companions at all four supply shapes (freshness/
segment premises named — supplying them from a concrete
walked segment is the remaining half); return-address-keyed
`emit_block` visits lifting the duplicate-target refusal
(leaf + non-leaf both Lean-checked, non-leaf's post-extern
continuation theorem omitted by name via the re-entry scan)
and conditional halts inside followed callees as
single-arm disjunctions (explicit-`src` forced edges);
standalone `reaches_trap_at` for the straight-line guard
shape (forced guard edge, hit-close at the stop, provenance
gate), with the source-crossed shapes keeping their
weakened forms.  `f"{t}"` boundary re-measured only (census);
ELF untouched (own doc).  Final counts on the finished tree
(own fresh runs, gb8): readback layers 1–30 + dead-binding
PASS (peak 4.4 GB); `TestCallProofs` + `TestX86TemplateTie`
PASS (23 tests, delta zero vs the recorded baseline,
plus freshens/conditional-halt/`TestSameImageCallLean`
neighbours in a 30-test batch PASS); `dangling_doc_refs
--ratchet` clean (zero NEW citations).  No gate/bootstrap/
native/full check (owner's call); touches are formal-only
(`lib/Extern.lean`, the shared proof generator), covered by
the rows above — the merged `test_formal_run` t-string set
re-verification is the parent lane's, per the brief.  No
Scaffold hole was added (the freshness discharge is proved;
its remaining premise is a named hypothesis, and the walks
above close their goals or omit by name).

Still open here, in order: supplying `TemplateHeapFresh` +
segment identity (`hEntry`/`hFrame`) from a concrete walked
argument-setup segment (and with it a heap-range field on the
constructor contracts — the malloc model); keying the
remaining per-visit names inside twice-entered callees
(`hprior_{pb}` rows on a repeat entry, range-loop contract
tails — generation there fails Lean rather than stating
falsely, recorded at locus 2); a trap terminal for
source-crossed guards (div-in-arm keeps its weakened
disjunction; its premise needs the selecting source edge
conjoined with the guard edge — two forced edges, one walk);
`f"{t}"` with the general f-string programme; and the ELF
container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-15 (thirtieth round, a20n522 census): ancestry of r29 stack re-verified; remainders (1)–(3) re-measured verbatim, both archs

Census on branch `work/a20n522-formal-pep750-tstring-proof-mo`
at HEAD `65342f027` (r29 land merge; focus-lane resume; no code
changed yet this round):

- **Ancestry**: r29 census `eca528fa7`, locus1 `83a3ebc3b`,
  locus2 `9951b07c7`, locus3 `a3589ca9c`, wrap-up `02673a539`
  and land merge `65342f027` are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted; one
  gb8 run, peak 0.5 GB):
  - **(1) Concrete freshness/segment supply**: param supply
    (literal argument to a `Template` parameter read as
    `t.strings[0]`) and helper-return via-name GENERATE on both
    archs with `_instantiates_*` + `_discharges_*` + `_carries_*`
    + `_pins_*` + `_freshens_*`, and every `_freshens_*` still
    takes the three premises as fresh hypotheses verbatim, e.g.
    `theorem main_freshens_f_t_0 (n : UInt64) (w : UInt64)
    (mem : Nat → UInt8) (memEntry : Nat → UInt8) (lo hi : Nat)
    (ws : List (Nat × UInt64)) (hT : TemplateAt mem w.toNat
    (main_template_0 n)) (hFresh : TemplateHeapFresh mem
    w.toNat (main_template_0 n) lo hi) (hEntry : memEntry =
    mem_write_u64_list mem ws) (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧
    p.1 + 8 ≤ hi)` — no heap-range field exists on
    `TemplateNewReturns`/`InterpolationNewReturns` (arm64) or
    their X86 twins (`CtorReturn`/`CtorReturnX86` carry return
    shape only; the Bodies' `res` names an address, never a
    range), and no theorem supplies `TemplateHeapFresh` +
    `hEntry`/`hFrame` from a concrete walked segment.
  - **(2) Repeat-entry `hprior`/range keying**: the r29
    duplicate controls still GENERATE on arm64 (non-leaf
    duplicate `f` printing, called twice: generated, 0 textual
    sorries; leaf duplicate keyed `_r<ret>` per r29).  The
    recorded limitation stands verbatim on a callee carrying a
    SOURCE CONDITIONAL (`f` prints under `if n > 0: return …
    called as f(n) + f(n)`): generation succeeds but the repeat
    entry's prior-block facts cite the PLAIN names
    (`hprior_0_n`, `hprior_2_n`, `hprior_9_n` recur at the second
    entry — the same names the first entry emitted), which is
    the recorded "fails Lean rather than stating falsely"
    state, unchanged.  A twice-entered callee carrying a
    `for`-range body refuses earlier at the model on arm64
    ("model: ForStmt needs the generic loop contract"), so the
    range-tail unkeyed names (`_emit_range_back_edge_tail`,
    plain `hprior` references) are not yet reachable on that
    shape; x86_64 generates all of (2) (no arm64 walk).
  - **(3) Source-crossed trap terminal**: straight-line
    `printf("%d", 10 // n)` GENERATES on arm64 WITH the r29
    standalone `main_reaches_trap_at_<stop>` (`none => False`
    at the trap stop, guard premise `¬(n ≠ 0)`); div-in-one-arm
    (`if n > 0: printf("%d", 10 // n)`) GENERATES on arm64 with
    the weakened disjunction and the `trap-stop terminal`
    NOTE naming the bounded stop, and NO `reaches_trap_at`
    theorem — the source-crossed guard keeps its weakened form
    exactly as r29 left it.  x86_64 generates both.
  - **`f"{t}"` boundary** (measure-only this lane): both archs
    refuse at the emitter with the general f-string word
    ("an f-string literal on line 4 is refused on this path:
    its value is its INTERPOLATED text, and this path has no
    buffer to compose one in").  ELF remains its own doc,
    untouched.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close; 0-sorry bar for landed layers): (1)
heap-range field on the constructor contracts (the malloc
model: the returned allocations occupy a named heap interval,
disjoint from the caller's frame interval — the field +
consequence/discharge lemmas, then `_freshens_*` companions
citing the contract field so freshness is supplied from the
contract and only segment identity (`hEntry`/`hFrame`) remains
the walk's hypothesis, or both supplied where a concrete
walked segment names them); (2) repeat-entry keying for the
remaining per-visit names (`hprior_{pb}` rows on a repeat
entry, range-loop contract tails referencing plain names) so a
twice-entered callee with a source conditional / range loop
Lean-checks; (3) source-crossed trap terminal (div-in-arm:
selecting source edge conjoined with the guard edge, one
forced walk, `reaches_trap_at` beside the weakened
disjunction); (4) `f"{t}"` measured only.  Baselines to delta
against (own fresh counts this round, to be re-run on the
finished tree): readback layers 1–30, `TestCallProofs` +
`TestX86TemplateTie` 23, `tstring` set in `test_formal_run.py`
(own fresh count this round; parent re-verifies the merged
run isolated).

Locus (1) heap-range field + discharge path landed (a20n522
r30): `lib/Extern.lean` gains `TemplateHeapRange` /
`InterpolationHeapRange` (every pinned byte inside `[lo, hi)` —
the allocation interval), `templateHeapFresh_of_heapRange_
disjoint` / its interpolation twin (freshness is arithmetic on
two intervals), a `sp` field on `CallView` (`arm64CallView.sp :=
s.sp.toNat`, `x86CallView.sp := s.rsp.toNat` in `lib/X86.lean`),
and the HEAP-RANGE FIELD on both constructor bodies:
`TemplateNewBody.heap_range` / `InterpolationNewBody.heap_range`
state the returned allocation's pinned bytes lie in one heap
interval wholly below the caller's stack pointer at the call
(`hi ≤ V.sp s` — the malloc model: heap disjoint from and below
the stack span whose frame slots lie at `≥ V.sp s`).  Consequence
and discharge theorems on both architectures:
`template_new_heap_range`(+`_x86`), `interpolation_new_heap_
range`(+`_x86`), and `template_new_heapFresh`(+`_x86` — the
contract field discharging `TemplateHeapFresh` for any frame
interval starting at-or-above the call's stack pointer, no
per-byte premise).  All proved, libraries rebuilt (Extern/X86
recompiled clean after one omega/unfold fix).  Every
`_freshens_*` gains a `_supplies_*` companion (all four supply
shapes, both archs): the `TemplateHeapFresh` hypothesis replaced
by `hHeap` (the contract field's shape over abstract binders:
`∃ hlo hhi, TemplateHeapRange mem w.toNat <term> hlo hhi ∧
hhi ≤ sp`) + `hsp` (`sp ≤ lo`), discharged through
`templateHeapFresh_of_heapRange_disjoint` into the fold and the
`_carries_*` companion — no `sorry`.  NOT claimed, precisely:
instantiating `hHeap` from a chain hypothesis's own field at a
concrete returned state, nor `hEntry`/`hFrame` (segment identity)
from a concrete walked argument-setup segment — those remain the
walk's named hypotheses, now isolated to contract instantiation
+ segment identity where `_freshens_*` also carried freshness.
Tests: supplies test (library source pins, all four shapes both
archs, no `TemplateHeapFresh` hypothesis in the supplies
signature, param full file Lean-checked 0 sorries) PASS.

Locus (2) repeat-entry keying landed, kernel-size boundary
measured (a20n522 r30): `emit_block` records each block's visit
suffix in `ctx["visit_suffix"]` (path-copied with the other flow
lists), and the `hprior` emission reads the PRIOR block's suffix
— name (`hprior_<pb>_r<ret>_<v>`, counter twin `hprior_c_…`),
statement (`(s_<pb>_r<ret>).xR = v`), `hsid` rewrite and memo key
all carry it, so a twice-entered callee's second entry states
its facts over its own locals instead of citing the first
entry's plain names (the r29 recorded limitation).  The cond_fact
cite readout parses suffixed state names (`s_<pb>_r<ret>`) and
cites the suffixed fact.  Range-contract subst chains parse
`(block, suffix)` pairs off `flow_hsid` (`_hsid_parse`: the
b-arm's `while_lt_exit_contract` application and the bottom-
tested `_emit_range_back_edge_contract`, whose
`hframe_/hlt_/hlc_/hc_` names take the visit suffix), and
`_emit_range_back_edge_tail`'s register-chain facts
(`h<i>x19/x21/x20`, `hx19/x21/x20`, `hx0f_<bi>`) are
visit-suffixed throughout — byte-identical on first visits
(all suffixes empty).  Measured per shape (arm64): the
twice-entered CONDITIONAL callee (`f` prints under `if n > 0:`,
`f(n) + f(n)`) generates with suffixed `hprior_<pb>_r<ret>_n`
facts over `s_<pb>_r<ret>` (pinned), but its file is still
Lean-REJECTED — now at proof SIZE, not naming: `maximum
recursion depth has been reached` in a `hprior_18_n` simp unfold
inside `main_returns_on_other_arm`, and `(kernel) excessive
memory consumption` checking `main_returns_on_other_arm` and
`main_call_or_return` (gb16, measured this round).  Closing the
kernel-size failure is the walk's proof-term-size programme,
recorded here and in the test (which pins generation + keying
with NO Lean claim for this shape).  A range loop in a FOLLOWED
callee refuses earlier and cleanly — "unsupported cbz taken
continuation" for a single entry too (control measured), so the
boundary is loop-contract discovery for followed callees (the
contract is computed once, for the entry function, in
`_gen_universal_e2e_cfg`; the entry-shaped tail latch
(`h0x19 : s_0.x19 = n`) could not state a callee loop's facts
regardless of keying) — pinned by name for both arities; the
entry-function range shape still generates.  x86_64 generates
all of (2) as before.

Locus (3) source-crossed trap terminal landed (a20n522 r30):
beside the weakened disjunctions, div-in-one-arm (single-arm
`main_call_or_return`) and the two-arm div shape
(`main_reaches_some_call`) now carry a standalone
`main_reaches_trap_at_<stop>`: reachability OF the bounded stop
(`none => False` at the stop) under BOTH selecting hypotheses —
`hsel : ¬(<binder> ≠ 0)` for the div guard and `hsel2` for the
selecting source edge.  Machinery: `forced_branch` gains an
`"also"` second edge (shape-checked like the main edge: its
proposition resolved from the mapped source text or explicit
`src`, unattributed refuses; theorem binder `hsel2` in the same
sign convention; carried in ctx as `forced_edge2`; the cbz arm's
other-arm closes and the explicit-src sanity exemption read
either edge, each with its own hypothesis).  Analysis
`_crossed_trap_at`: guard+binder from `_straight_line_trap_at`
(its meet-over-paths provenance already merges both arms) plus
the ONE selecting conditional whose one direction reaches the
guard block and whose other does not (CFG reachability), emitted
only when it names the same stop the disjunction's `trap_pc`
recorded.  The two-path NOTE's closing sentence is reworded
(the disjuncts do not claim the stop; a standalone theorem
beside them does).  Honest scope note: on `if n > 0: … 10 // n`
the two premises are jointly unsatisfiable (the arm condition
excludes the guard), so the theorem is vacuous on this shape —
it states reachability under exactly the inputs both edges
select, and is substantive where the selecting condition does
not imply the divisor nonzero.  Measured: both crossed shapes
generate with `hsel` + `hsel2` (straight-line shape unchanged,
no `hsel2`); div-in-arm full file Lean-checks at 0 sorries
(gb16).  Tests: crossed-trap test (both hypotheses pinned, Lean
0 sorries); layer pins flipped (div-in-arm NOTE pin gains the
theorem; layer 21 two-arm pin flips likewise).

Locus (4) `f"{t}"` measured only (a20n522 r30, scope not
expanded per the lane brief): re-measured in the census on both
archs at the emitter — refuses with the identical general
f-string word (census entry above).  No f-string code changed.

Round 30 wrap-up (a20n522, loci 1–4 above): census (ancestry of
the r29 stack + verbatim re-measure (1)–(3) both archs);
heap-range field on the constructor contracts (malloc model
over `CallView.sp`, both archs) with consequence/discharge
theorems and `_supplies_*` companions at all four supply shapes
(freshness now contract-supplied in shape; contract
instantiation at a concrete returned state + segment identity
remain the walk's named hypotheses); repeat-entry `hprior` /
cond-fact cite / range subst+tail keying (twice-entered
conditional callee generates keyed, its Lean failure now
measured at kernel proof-size, recorded; followed-callee range
loops refuse by name at contract discovery, pinned); source-
crossed `reaches_trap_at` with both edges forced (div-in-arm
and two-arm shapes, Lean 0 sorries); `f"{t}"` boundary
re-measured only.  Final counts on the finished tree (own fresh
runs): readback layers 1–30 + dead-binding PASS (one gb16 run
with the conditional-halt test, 1015 s wall incl. memslot
queue, peak within the 16 GB ceiling); `TestCallProofs` +
`TestX86TemplateTie` PASS (23 tests, delta zero vs the recorded
baseline) in a 26-test gb16 batch with `TestSameImageCallLean`
(duplicate-target regression incl. both dup shapes Lean) +
dead-binding (peak 5.0 GB); locus tests PASS (supplies param
full file Lean 0 sorries, crossed-trap full file Lean 0
sorries, dup-cond/range pins generation-only per their
recorded boundaries); `test_formal_run.py` t-string set
PASS=179 FAIL=0 (gb8, peak 1.1 GB — delta zero vs the r27
recorded 179); `dangling_doc_refs --ratchet` clean (zero NEW
citations).  No gate/bootstrap/native/full check
(owner's call); touches are formal-only (`lib/Extern.lean`,
`lib/X86.lean`, the shared proof generator), covered by the
rows above — the merged `test_formal_run` t-string set
re-verification is the parent lane's, per the brief.  No
Scaffold hole was added (every landed theorem proved; premises
that remain are named hypotheses in companion/contract
signatures, the established discipline).

Still open here, in order: instantiating `hHeap` from a chain
hypothesis's `heap_range` at a concrete returned state and
supplying segment identity (`hEntry`/`hFrame`) from a concrete
walked argument-setup segment (with it, the call-step
composition's remaining half); the twice-entered conditional
callee's kernel proof-size failure (cond-fact/hprior simp
unfolds in `main_returns_on_other_arm`/`main_call_or_return` —
proof-term-size programme in the walk, not naming); loop-
contract discovery for followed intra-image callees (range loop
in a callee, single entry included — the contract is
entry-function-only today); forwarded-parameter bound direct
`.value` remains landed (r28); `f"{t}"` with the general
f-string programme; and the ELF container's own doc.  The doc
stays open for this remainder; its Done-when remains met.

### 2026-12-15 (thirty-first round, a20n548 census): ancestry of r30 stack re-verified; remainders (1)–(3) re-measured verbatim, both archs

Census on branch `work/a20n548-formal-pep750-tstring-proof-mo`
at HEAD `d45a49a60` (r30 land merge; focus-lane resume; no code
changed yet this round):

- **Ancestry**: r30 census `1331b6e86`, loci `06bbc465e`,
  wrap-up `83de9ce04` and land merge `d45a49a60` are all
  ancestors of HEAD (`git merge-base --is-ancestor`, every one
  YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted; one
  generation run over eight shapes × two archs):
  - **(1) Concrete segment supply**: param supply (literal
    argument to a `Template` parameter read as `t.strings[0]`)
    and helper-return via-name GENERATE on both archs with
    `_instantiates_*` + `_discharges_*` + `_carries_*` + `_pins_*`
    + `_freshens_*` + `_supplies_*`, and every `_supplies_*`
    still takes the three premises as fresh hypotheses verbatim,
    e.g. `theorem main_supplies_f_t_0 (n : UInt64) (w : UInt64)
    (mem : Nat → UInt8) (memEntry : Nat → UInt8) (lo hi : Nat)
    (ws : List (Nat × UInt64)) (sp : Nat) (hT : TemplateAt mem
    w.toNat (main_template_0 n)) (hHeap : ∃ heapLo heapHi,
    TemplateHeapRange mem w.toNat (main_template_0 n) heapLo
    heapHi ∧ heapHi ≤ sp) (hsp : sp ≤ lo) (hEntry : memEntry =
    mem_write_u64_list mem ws) (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧
    p.1 + 8 ≤ hi)` — although the chain theorem in the same file
    (`main_post_extern_template_0`) already hypotheses
    `h_T : TemplateNewReturns … s_ret …` at the concrete returned
    state, whose own `heap_range` field is exactly `hHeap`'s
    shape (`template_new_heap_range`'s consequence), and no
    theorem instantiates it there; segment identity
    (`hEntry`/`hFrame`) likewise has no supplier from a walked
    segment.
  - **(2) Repeat-entry proof-size + followed range loop**:
    twice-entered conditional callee (`f` prints under
    `if n > 0:`, `return f(n) + f(n)`) GENERATES on arm64 with
    suffixed `hprior_<pb>_r<ret>_n` facts (this census:
    `hprior_9_r100000790_n`, `hprior_11_r100000790_n` over
    `s_<pb>_r<ret>`) and `main_returns_on_other_arm` /
    `main_call_or_return` — generation correct, the Lean
    rejection at proof SIZE (`maximum recursion depth` in a
    `hprior_18_n` simp unfold, `(kernel) excessive memory
    consumption` on the two theorems, r30 gb16 measurement)
    stands as the recorded boundary to re-attack.  A range loop
    in a FOLLOWED callee refuses on arm64 verbatim
    (`ValueError: unsupported cbz taken continuation to
    0x100000818`, single entry; `…878`, twice-entered) —
    contract discovery is entry-function-only; the
    entry-function range shape generates.  x86_64 generates all
    of (2).
  - **(3) `f"{t}"` boundary** (measure-only this lane): both
    archs refuse at the emitter (`printf("%s", f"{t}")` and the
    Int control `f"n={n}"` with the identical general f-string
    word, "an f-string literal on line N is refused on this
    path: its value is its INTERPOLATED text, and this path has
    no buffer to compose one in").  ELF remains its own doc,
    untouched.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close; 0-sorry bar for landed layers): (1)
instantiate `hHeap` at a concrete chain return (a `_chains_*`
companion whose hypothesis is the chain's own
`TemplateNewReturns`/`…X86` at its returned state, discharging
freshness through the contract field into the entry conclusion;
segment identity `hEntry`/`hFrame` supplied from a walked
segment where the walk names one, else the named remainder
stated precisely); (2) the twice-entered conditional callee's
proof-size failure (the `hprior` simp-unfold recursion and the
kernel memory on `main_returns_on_other_arm` /
`main_call_or_return` — shrink the emitted proof term, not the
keying, which is correct) and loop-contract discovery for
followed callees (entry-only today); (3) `f"{t}"` measured
only.  Baselines to delta against (own fresh counts this
round, to be re-run on the finished tree): readback layers
1–30, `TestCallProofs` + `TestX86TemplateTie` 23, `tstring`
set in `test_formal_run.py` 179/0 (r30 recorded; own recount
on the finished tree).

Locus (1) `hHeap` instantiation at a concrete chain return landed
(a20n548 r31): `lib/Extern.lean` gains
`templateNewBody_templateAt_entry` (arch-neutral over `CallView`:
a `TemplateNewBody` return hypothesis, segment identity
`hEntry`/`hFrame` and `hsp` ⇒ `TemplateAt` at the entry memory —
freshness discharged inside from the contract's own
`heap_range` field, proved) with arm64/x86 wrappers
`template_new_templateAt_entry`(+`_x86`) taking the chain
hypothesis itself (`TemplateNewReturns`/`…X86`, parent body
projected).  Every `_supplies_*` gains a `_chains_*` companion
(all four supply shapes, both archs): the signature carries
the chain's own `TemplateNewBody V sChain sChainRet …`
hypothesis plus `hTerm` (`<term> = mojo_template_new strs
interps`, `rfl` for the concrete lists), and concludes at the
entry memory through the library theorem into
`_discharges_*` — no `hHeap`/`TemplateHeapRange` hypothesis
remains, no `sorry`.  NOT claimed, precisely: supplying
`hEntry`/`hFrame`/`hsp` (segment identity + frame interval)
from a concrete walked argument-setup segment — those remain
the walk's named hypotheses in the `_chains_*` signature,
isolated there where `_supplies_*` also carried `hHeap`/`hsp`.
Tests: chains test (library source pins, all four shapes both
archs, no `hHeap` in the signature, param full file Lean-checked
0 sorries) PASS, with the freshens/supplies tests green beside
it (one gb16 run, peak 4.1 GB); library rebuilt clean (gb16,
peak 2.4 GB).

Locus (2) twice-entered conditional callee: naming+unfold fixes
landed, kernel ceiling measured (a20n548 r31): (i) occurrence-keyed
priors — `emit_block` now records `visit_suffixes` (every visit's
suffix per block on the path, path-copied like `visit_suffix`),
and the prior-fact loop maps each `flow_blocks` occurrence to ITS
visit's suffix (memo already keyed by suffix): the plain
`hprior_11_n` now emits at the first entry's flow position in the
nested block, before `hprior_14_n`/`hprior_18_n` that reduce to
it (previously `visit_suffix[11]` was overwritten by the repeat
entry, so only `hprior_11_r…_n` emitted and the continuation
facts stalled at `⊢ s_11.x19 = n` — the r30 maxRecDepth site,
now diagnosed: `hprior_18_n`'s goal is a frame LOAD,
`mem_read_u64 s_14.mem (s_14.sp + 131072) = n`, b18's epilogue
restore).  (ii) load-writing priors unfold the predecessor
chain: a prior block whose run loads the tracked register
(LDR/LDR-reg/LDP destinations, `_step_branch_index` 18/62/22/32)
gets the intra-image-entry `_punfold` treatment, resolving the
slot against the initial state's writes.  Measured fresh (gb16):
the file now elaborates CLEAN at `-M 8192` (1 standard
walk-terminal sorry; peak 7.4 GB tree) — maxRecDepth and
unsolved-goals gone; at the default `-M 6144` ceiling the two
`(kernel) excessive memory consumption` errors remain
(`main_returns_on_other_arm`, `main_call_or_return`) —
cumulative environment memory over the ceiling (the same
signature `bigbody_proof`'s ceiling entry records), i.e. proof
SIZE, not correctness: factoring the nested continuation into
shared lemmas is the remaining programme.  A reduced-chain
`hcond` closer (own defs + priors only, `_block_cond_inputs`
closed) was attempted and measured insufficient — the closer's
spill reads resolve against the whole path chain, and with the
reduced chain `bv_decide` reports spurious counterexamples at
all three `hcond_11*` sites; reverted.  The dup-cond test pins
generation + keying + plain-fact emission/order and makes no
default-ceiling Lean claim (its suite job is `tiny`).  (iii)
Range loop in a followed callee: recorded bounded, unchanged —
contract discovery calls `_range_loop_pattern(fn)`/
`_gen_range_loop(…, fn, _var_regs, …)` on the ENTRY fn only, and
`_emit_range_back_edge_tail` is entry-shaped (blocks `0..bi` in
index order, `s_0` prologue, x19/x21/x20 latch chain), so a
callee loop model needs callee-fn discovery plus a
flow-order-generalized tail; discovery alone would generate a
file Lean rejects.  Single-entry refusal verbatim
("unsupported cbz taken continuation"), pinned by the existing
test.  Tests: dup-cond + range-callee pins PASS;
`TestCallProofs` + `TestX86TemplateTie` 23 delta-zero;
readback layers + `TestSameImageCallLean` PASS (one gb16 run,
peak 5.0 GB).

Locus (3) `f"{t}"` measured only (a20n548 r31, scope not
expanded per the lane brief): re-measured in the census on both
archs at the emitter — refuses with the identical general
f-string word (census entry above).  No f-string code changed.

Round 31 wrap-up (a20n548, loci 1–3 above): census (ancestry of
the r30 stack + verbatim re-measure (1)–(3) both archs);
`hHeap` instantiated at a concrete chain return
(`templateNewBody_templateAt_entry` + arm/x86 wrappers taking
the chain hypothesis itself; `_chains_*` companions at all four
supply shapes — segment identity `hEntry`/`hFrame`/`hsp` remain
the walk's named premises); twice-entered conditional callee
occurrence-keyed priors + load-writing prior unfolds (file
Lean-clean at `-M 8192` measured gb16, kernel-ceiling boundary
at the default `-M 6144` recorded as proof-size; reduced-chain
closer attempted and reverted on measured counterexamples);
followed-callee range loop recorded bounded (entry-only
contract discovery + entry-shaped tail, refusal pin stands);
`f"{t}"` boundary re-measured only.  Final counts on the
finished tree (own fresh runs): readback layers 1–30 +
dead-binding PASS (gb16, peak 5.0 GB for the readback batch);
`TestCallProofs` + `TestX86TemplateTie` PASS (23 tests, delta
zero vs the recorded baseline); walk neighbours (overflow
guard, if/else merge, crossed trap, conditional halt) PASS
(gb16, peak 4.3 GB); `test_formal_run.py` t-string set
PASS=179 FAIL=0 (gb8, peak 1.3 GB — delta zero vs the r30
recorded 179); `dangling_doc_refs --ratchet` clean (zero NEW
citations).  No gate/bootstrap/native/full check (owner's
call); touches are formal-only (`lib/Extern.lean`,
`lib/X86.lean`, the shared proof generator), covered by the
rows above — the merged `test_formal_run` t-string set
re-verification is the parent lane's, per the brief.  No
Scaffold hole was added (every landed theorem proved; premises
that remain are named hypotheses in companion/contract
signatures, the established discipline).

Still open here, in order: supplying segment identity
(`hEntry`/`hFrame`) and the frame interval (`hsp`) from a
concrete walked argument-setup segment (with it, the call-step
composition's remaining half — `hHeap` is now contract-supplied
at the chain return); the twice-entered conditional callee at
the DEFAULT `-M 6144` ceiling (proof correct and Lean-clean at
`-M 8192`, peak 7.4 GB tree — factoring the nested continuation
into shared lemmas to shrink the proof term is the remaining
programme); loop-contract discovery for followed intra-image
callees (callee-fn pattern discovery + flow-order-generalized
back-edge tail; entry-only today, single entry included);
`f"{t}"` with the general f-string programme; and the ELF
container's own doc.  The doc stays open for this remainder;
its Done-when remains met.

### 2026-12-15 (thirty-second round, a20n622 census): ancestry of r31 stack re-verified; remainders (1)–(3) re-measured verbatim, both archs

Census on branch `work/a20n622-formal-pep750-tstring-proof-mo`
at HEAD `c722ca7fc` (r31 land merge; focus-lane resume; no code
changed yet this round):

- **Ancestry**: r31 census `5078f4b9a`, locus1 `1e5c1e9ea`,
  locus2 `1e7798331`, wrap-up `3ff051ff7` and land merge
  `c722ca7fc` are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted; one
  gb8 run, peak 0.5 GB):
  - **(1) Concrete segment supply**: param supply (literal
    argument to a `Template` parameter read as `t.strings[0]`)
    and helper-return via-name GENERATE on both archs with
    `_chains_*` (no `hHeap` hypothesis: `hChain :
    TemplateNewBody …` + `hTerm` discharge freshness), and every
    `_chains_*` still takes segment identity as fresh hypotheses
    verbatim, e.g. `theorem main_chains_f_t_0 (n : UInt64)
    (σ : Type) (V : CallView σ) (sChain sChainRet : σ)
    (strsAddr interpsAddr : Nat) (strs : List String)
    (interps : List Interpolation) (hChain : TemplateNewBody V
    sChain sChainRet strsAddr interpsAddr strs interps) (hTerm :
    (main_template_0 n) = mojo_template_new strs interps)
    (memEntry : Nat → UInt8) (lo hi : Nat) (ws : List
    (Nat × UInt64)) (hsp : V.sp sChain ≤ lo) (hEntry : memEntry =
    mem_write_u64_list (V.mem sChainRet) ws) (hFrame : ∀ p ∈ ws,
    lo ≤ p.1 ∧ p.1 + 8 ≤ hi)` — no theorem supplies
    `hEntry`/`hFrame`/`hsp` from a concrete walked
    argument-setup segment.
  - **(2) Dup-cond proof-size + followed range loop**:
    twice-entered conditional callee (`f` prints under
    `if n > 0:`, `return f(n) + f(n)`) GENERATES on arm64
    (893114-byte file, `main_returns_on_other_arm` +
    `main_call_or_return` present; the r31 `-M 8192`-clean /
    default-`-M 6144` kernel-ceiling boundary stands verbatim
    in the doc above and is re-attacked below).  A range loop
    in a FOLLOWED callee refuses on arm64 verbatim
    (`ValueError: unsupported cbz taken continuation to
    0x100000818`, single entry; `…0x100000878`, twice-entered);
    the entry-function range shape generates on both archs;
    x86_64 generates the callee shapes.
  - **(3) `f"{t}"` boundary** (measure-only this lane): both
    archs refuse at the emitter (`printf("%s", f"{t}")` and the
    Int control `f"n={n}"` with the identical general f-string
    word, "an f-string literal on line N is refused on this
    path: its value is its INTERPOLATED text, and this path has
    no buffer to compose one in").  ELF remains its own doc,
    untouched.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves, then close; 0-sorry bar for landed layers): (1)
supply lemmas at the walk sites discharging segment identity
(`hEntry`/`hFrame`/`hsp`: a walked argument-setup segment's
stores named concretely, entry memory as its fold, frame
interval from the segment's addresses); (2) factor the nested
continuation of the twice-entered conditional callee into
shared lemmas so the file Lean-checks at the DEFAULT `-M 6144`
(generation already Lean-correct at `-M 8192`, r31); (3)
loop-contract discovery for followed callees (callee-fn range
pattern + flow-order-generalized back-edge tail; refusal pin
stands until closable); (4) `f"{t}"` measured only.  Baselines
to delta against (own fresh counts this round, to be re-run on
the finished tree): readback layers 1–30, `TestCallProofs` +
`TestX86TemplateTie` 23, t-string set in `test_formal_run.py`
179/0 (r31 recorded; own recount on the finished tree).

Locus (1) segment identity supplied by construction landed
(a20n622 r32): `lib/Extern.lean` gains
`templateNewBody_templateAt_walked` (arch-neutral over `CallView`:
a `TemplateNewBody` return hypothesis + `hStores` — every store's
address is the chain call's stack pointer plus a frame offset
within `frameSize` — ⇒ `TemplateAt` over the segment folded over
the returned memory; entry memory and frame interval are DEFINED
by the conclusion, so `hEntry` is `rfl` and `hsp` is `le_refl`
inside, freshness from the contract's `heap_range` field) with
arm64/x86 wrappers `template_new_templateAt_walked`(+`_x86`)
taking the chain hypothesis itself.  Every `_chains_*` gains a
`_walks_*` companion (all four supply shapes, both archs): no
`hEntry`/`hFrame`/`hsp` hypothesis and no `memEntry`/`lo`/`hi`
binder remains; the conclusion is stated over
`mem_write_u64_list (V.mem sChainRet) ws` through the library
theorem into `_discharges_*` — no `sorry`.  NOT claimed,
precisely: extracting `ws`/`hStores` (and `frameSize`) from a
concrete walked block-run segment between the chain `BL` and the
callee entry — the `STR` offsets a walk's `emit_block` path reads
— those stay binders in the `_walks_*` signature, isolated there
where `_chains_*` also carried segment identity and the frame
interval.  Tests: walks test (library source pins, all four
shapes both archs, no segment-identity premise in the signature,
param full file Lean-checked 0 sorries) PASS; library rebuilt
clean after one implicit-`hi` fix (gb16, peak 2.3 GB).

Locus (2) dup-cond proof-size factoring landed (a20n622 r32):
two cuts, both measured on the twice-entered conditional callee
(gb16).  (i) Forced-walk cert cut: a forced walk emits block
certificates only for its forced/halt reach (`_cert_reach_i` in
`_gen_universal_e2e_cfg` — the `_cfg_reachable_indices` BFS with
the halt block and the unselected forced edge as cuts, a superset
of what `emit_block` visits; active only for forced,
non-recursive, loop-candidate-free walks, so loop-contract certs
are never cut).  The call terminal's certs drop from every
reachable block to the 9 before its halt.  (ii) Unreferenced
step-lemma drop: `_drop_unreferenced_step_lemmas` removes
`{func}_sr_<i>`/`{func}_step_ok_<i>` decls nothing reaches
(textual reachability from every non-step declaration; comments
count as references, the safe direction), applied to two-path
files only — 220 of 310 step decls on this shape.  File
893 KB → 561 KB (1694 → 1017 decls); at the default `-M 6144`
the call terminal now checks and only
`main_returns_on_other_arm` + `main_call_or_return` still report
`(kernel) excessive memory consumption` (cumulative retained
environment; re-measured fresh this round at `-M 6144`, clean at
`-M 8192` with the cuts, 1 walk-terminal sorry).  NOT claimed:
the returns theorem at the default ceiling — factoring its
nested continuation (the twice-entered callee segment emitted
twice inline) into a shared per-entry lemma is the remaining
programme, now isolated to that one theorem plus the
cumulative retained env before it.  Tests: dup-cond pins gain
the factoring assertions (no step_ok survives, sr subset, path0
cert blocks ≤ 12); conditional-halt + crossed-trap neighbours
PASS (full files Lean-checked, gb16).

Locus (3) followed-callee range loops, attempted boundedly and
NOT landed (a20n622 r32): switching bottom-tested discovery to
the callee fn (pattern + `var_register_map(callee)`) when the
entry fn has none makes GENERATION succeed on both arities
(arm64, 462 KB once / 734 KB twice, gb8), but Lean REJECTS the
file at the first contract helper: `main_loop_model` unknown
identifier (the contract cites the ENTRY walk's loop model;
only `f_loop_model` exists — model naming is the first of three
generalizations missing).  The other two, measured by reading
the contract generator: the exit predicate `Pf` states the
saved-x30 slot equals the ENTRY walk's `exit_pc`, false for a
callee loop (the slot holds the caller's return address —
per-visit `ret_to`, different on a second entry), and
`_emit_range_back_edge_tail`'s latch chain is entry-shaped
(`s_0` prologue over blocks `0..bi`).  A closable followed-callee
loop contract therefore needs, in order: model-name
parameterization (`{callee}_loop_model`/`_loop_go_unfold`/
`_loop_go_zero` in `_gen_range_loop`'s obligation statements and
proofs), a per-visit exit predicate over the call site's
return address (two contracts for a twice-entered callee), and
a flow-order-generalized back-edge tail.  Experiment reverted
after measurement (tree clean of it); the refusal pin stands
verbatim ("unsupported cbz taken continuation", single and
twice-entered, pinned in the range-callee test, green in the
neighbourhood run above).

Locus (4) `f"{t}"` measured only (a20n622 r32, scope not
expanded per the lane brief): re-measured in the census on both
archs at the emitter — refuses with the identical general
f-string word (census entry above).  No f-string code changed.
ELF remains its own doc, untouched.

Round 32 wrap-up (a20n622, loci 1–4 above): census (ancestry of
the r31 stack + verbatim re-measure (1)–(3) both archs);
segment identity supplied by construction
(`templateNewBody_templateAt_walked` + arm/x86 wrappers;
`_walks_*` companions at all four supply shapes — `hStores`
extraction from a concrete walked segment remains the walk's
premise); dup-cond factoring (forced-walk cert cut +
unreferenced step-lemma drop on two-path files; 893 KB → 561 KB,
call terminal checks at the default `-M 6144`, returns +
disjunction kernel-ceiling remains, measured; nested-
continuation factoring of the returns theorem is the remaining
programme); followed-callee range loop attempted boundedly
(callee discovery generates, Lean rejects at the entry loop
model name; three generalizations named, experiment reverted,
refusal pin stands); `f"{t}"` boundary re-measured only.
Final counts on the finished tree (own fresh runs):
readback layers 1–30 + dead-binding + freshens/supplies/
chains/walks companions PASS (one gb16 run, peak 4.3 GB);
`TestCallProofs` + `TestX86TemplateTie` PASS (23 tests, delta
zero vs the recorded baseline, gb16 peak 1.6 GB);
conditional-halt + crossed-trap + range-callee neighbours PASS
(gb16); `test_formal_run.py` t-string set PASS=179 FAIL=0
(gb8, peak 1.1 GB — delta zero vs the r31 recorded 179);
`dangling_doc_refs --ratchet` clean (rc 0, zero NEW citations).
No gate/bootstrap/native/full check (owner's call); touches
are formal-only (`lib/Extern.lean`, `lib/X86.lean`, the shared
proof generator), covered by the rows above — no stdlib run
owed (formal-only, per the standing lane precedent).  No
Scaffold hole was added (every landed theorem proved; premises
that remain are named hypotheses in companion signatures).

Still open here, in order: extracting `ws`/`hStores`/
`frameSize` from a concrete walked argument-setup segment
(`emit_block`'s path between the chain `BL` and the callee
entry — the walk's half of segment identity); the returns
theorem at the DEFAULT `-M 6144` (factoring its nested
continuation into a shared per-entry lemma; call terminal
already checks at default, file clean at `-M 8192`);
followed-callee range-loop contracts (model-name
parameterization, per-visit exit predicate over `ret_to`,
flow-order-generalized back-edge tail — entry-only discovery
today, refusal pin stands); `f"{t}"` with the general f-string
programme; and the ELF container's own doc.  The doc stays
open for this remainder; its Done-when remains met.

### 2026-12-15 (thirty-third round, a20n670 census): r32 ancestry re-verified; remainders (1)–(4) re-measured verbatim, both archs

Census on branch
`work/a20n670-formal-pep750-tstring-proof-mo` at HEAD
`685b3beb2` (r32 land merge; focus-lane quick-close; no code
changed yet this round):

- **Ancestry**: r32 commits `024910bf6` (census), `426c3f5cf`
  (locus 1), `a970e8a4e` (locus 2), `51b5c6e08` (locus 3+4) and
  `f9fe2e065` (wrap-up) are all ancestors of HEAD
  (`git merge-base --is-ancestor`, every one YES).
- **Measured this round** (proof level, `compile_formal(
  prove=True, check=False)`, generation only — no Lean verdict
  claimed for these probe shapes; both archs unless noted; one
  gb8 run, peak 0.5 GB, child exit 0):
  - **(1) Concrete segment supply**: param supply (literal
    argument to a `Template` parameter read as `t.strings[0]`,
    524900-byte arm64 / 106703-byte x86_64 file) and helper-return
    via-name (535401 / 108035 bytes) GENERATE on both archs, and
    every `_chains_*` still carries segment identity as fresh
    hypotheses verbatim (`(hsp : V.sp sChain ≤ lo) (hEntry :
    memEntry = mem_write_u64_list (V.mem sChainRet) ws) (hFrame :
    ∀ p ∈ ws, lo ≤ p.1 ∧ p.1 + 8 ≤ hi)`), while every
    `_walks_*` still takes `ws`/`frameSize` as binders and
    `hStores : ∀ p ∈ ws, ∃ k, p.1 = V.sp sChain + k ∧ k + 8 ≤
    frameSize` as its one premise — no theorem/class supplies
    `ws`/`hStores`/`frameSize` from a concrete walked
    argument-setup segment (locus 1's remaining half stands
    verbatim).
  - **(2) Dup-cond proof-size**: twice-entered conditional
    callee (`f` prints under `if n > 0:`, `return f(n) + f(n)`)
    GENERATES on arm64 (560890-byte file, `main_returns_on_other_arm`
    + `main_call_or_return` present — the r32 factored size,
    561 KB recorded; the r32 Lean boundary measured at that size,
    call terminal clean at default `-M 6144`, returns theorem
    `(kernel) excessive memory` at `-M 6144` / clean at
    `-M 8192`, is not re-claimed by this generation-only census).
  - **(3) Followed-callee range loops**: a range loop in a
    FOLLOWED callee refuses on arm64 verbatim (`ValueError:
    unsupported cbz taken continuation to 0x100000818`, single
    entry; `…0x100000878`, twice-entered); x86_64 generates both
    arities (79026 / 99602 bytes).  The refusal pin stands.
  - **(4) `f"{t}"` boundary**: both archs refuse at the emitter
    (`printf("%s", f"{t}")` line 3 and the Int control `f"n={n}"`
    line 2, identical general f-string word, "an f-string literal
    on line N is refused on this path: its value is its
    INTERPOLATED text, and this path has no buffer to compose one
    in").  ELF remains its own doc, untouched.

Plan for this lane, in doc order (each locus only with its
both-arch test pins green, formal-only; FULL STRUCTURE first —
statements/scans/wiring, `sorry` only at ledgered Scaffold
leaves if unavoidable, 0-sorry bar for landed layers kept):
(1) extract `ws`/`hStores`/`frameSize` from a concrete walked
segment in `emit_block` (the walk's half of segment identity;
locus 1 landed the by-construction side); (2) factor the returns
theorem's nested continuation into a shared per-entry lemma so
it Lean-checks at the DEFAULT `-M 6144` (call terminal already
does; file clean at `-M 8192`); (3) followed-callee range loops:
model-name parameterization, per-visit `Pf`/`ret_to`,
flow-order tail (refusal pin stands until closable); (4)
`f"{t}"` general f-string programme (measured only so far).
Baselines to delta against (r32 recorded, to re-run on the
finished tree): readback layers 1–30 PASS, `TestCallProofs` +
`TestX86TemplateTie` 23 delta-zero, neighbours 5 passed,
t-string set PASS=179 FAIL=0, ratchet rc0.

Locus (1) walked-segment extraction landed (a20n670 r33):
every `_walks_*` companion gains a `_segments_*` companion
(instantiated at a concrete segment scanned from the caller
fn's emitted code by `_walked_segment_offsets`, formal-only
reads of already-emitted bytes, threaded through `tc["sect"]`
by both `generate_*_proof` entry points — a hand-built tc
carries no sect and the scan yields None, so the `_walks_*`
companion stands alone there).  The window is named calls in
the caller range: for a param supply the produce end is the
LAST `mojo_template_new` extern-call SITE before the callee
BL/`call` (sites read from the codegen's extern-site record,
since an extern BL's immediate is a pre-relocation placeholder
in the bytes the walk reads — measured: decoded targets name
no stub), the end is the callee call; for a return supply the
produce end is the unique helper call in the caller and the
end is the last call in the caller range after it.  The
segment is the stack-relative stores strictly between them in
PC order (arm64 `STR` unsigned/`STUR` at Rn=SP; x86_64
`mov %reg, disp(%rsp)` no-index, non-negative disp only).
`ws` in the `_segments_*` signature is that literal scanned
list (stored values are `seg` binders), `frameSize` the
concrete numeral, and `hStores` PROVED inside by finite cases
over the literal list — no `ws`/`frameSize`/`hStores` binder
remains; the proof applies `_walks_*` (no `sorry`).  Measured
scans: param arm64 `[]` (no stack-relative store in its
window; the empty case's `hSeg` pins the list type, vacuous by
`simp`), param x86_64 and all three return shapes (ret/direct/
list) a store at offset 0 on arm64, up to three at offset 0 on
x86_64.  NOT claimed, precisely: the window is a PC interval
between the two named calls, not an execution path (any
intervening call's PCs are inside it by PC order), and store
forms outside the scan (pre-index, negative-offset, indexed)
are not in the segment — named in `_walked_segment_offsets`,
not silently dropped.  Tests: segments pin (all four shapes
both archs present, no segment binder in the signature, exact
scanned folds for param/ret arm64, param full file
Lean-checked 0 sorries) PASS with the walks + chains pins
(gb16, peak 4.0 GB; param segment file also Lean-checked
directly, 0 sorries uncached).

Locus (2) returns-theorem factoring, attempted boundedly and
NOT landed (a20n670 r33): cross-walk cert aliasing — the two
two-path terminals emit per-block certificates identical
modulo name prefix (measured on the dup-cond file: every cert
kind but exit-specific `_adv` byte-identical after prefix
normalisation).  The attempt registered the first terminal's
per-block decls (same start/run/svc shape) and aliased them in
the ret terminal by constant reference.  Measured rejection,
in order: bare `theorem X := Y` is a parse error (Lean requires
the type), and the signature-carrying alias form then
elaborates but the RETURNS theorem times out deterministically
(`maximum heartbeats` at tactic execution / `whnf` inside its
nested continuation, cascading to `unknown constant
main_returns_on_other_arm` in the disjunction) — the alias
layers degrade the flow proofs' defeq/simp unfolding past the
heartbeat cap, where the unaliased file checks clean at
`-M 8192`.  Experiment reverted (tree clean of it); the
recorded programme is unchanged: factor the returns theorem's
nested continuation (the twice-entered callee segment emitted
twice inline) into a shared per-entry lemma.  No cert text
changed by this attempt.

Locus (3) followed-callee range loops: generalization (1)
model-name parameterization landed as structure (a20n670
r33); (2)+(3) remain.  `_gen_range_loop` gains
`model_name=None` → `_lm = model_name or name`, and its
obligations cite `{_lm}_loop_model`/`_loop_go_unfold`/
`_loop_go_zero` (the loop-OWNING fn's model lemmas, callee-owned
in the followed shape) while the contract name stays
`{name}_ltb_loop` on the walk's namespace.  No caller passes a
different model name: discovery is still entry-only
(`_range_loop_pattern(fn)` over the entry fn at both call
sites), so generation is byte-identical (measured: the entry
range-loop file SHA-256 `3f199a3cf645e4c6…` unchanged vs the
pre-parameterization tree in a disposable worktree, removed
after; that exact source's Lean failure in
`main_loop_body_flag` obligations is pre-existing on both
trees, not this change — its pin is generation-only, as
before).  Still missing for a closable followed-callee loop,
in order: (2) a per-visit exit predicate over the call site's
`ret_to` (two contracts for a twice-entered callee), (3) the
flow-order-generalized back-edge tail.  The refusal pin stands
("unsupported cbz taken continuation", single and
twice-entered, green this round).

Locus (4) `f"{t}"` measured only (a20n670 r33, scope not
expanded per the lane brief): re-measured in the census on both
archs at the emitter — refuses with the identical general
f-string word (census entry above).  No f-string code changed.
ELF remains its own doc, untouched.

Round 33 wrap-up (a20n670, loci 1–4 above): census (ancestry
of the r32 stack + verbatim re-measure (1)–(4) both archs,
commit `9438d045a`); locus (1) walked-segment extraction
landed (`_segments_*` companions at all four supply shapes
both archs, scanned `ws`/`frameSize`/`hStores` proved inside;
window is a PC interval, precisely not an execution path);
locus (2) cert-aliasing factoring attempted boundedly and
reverted on measurement (signature-alias form heartbeats-
timeouts the returns proof; per-entry continuation factoring
remains); locus (3) generalization (1) model-name
parameterization landed as structure (byte-identical entry
generation; per-visit Pf/ret_to + flow-order tail remain,
refusal pin stands); locus (4) `f"{t}"` boundary re-measured
only.  Final counts on the finished tree (own fresh runs):
readback layers 1–30 + freshens/supplies/chains/walks/segments
companions PASS (gb16, peak 4.4 GB; segments+walks+chains run
separately gb16 peak 4.0 GB); `TestCallProofs` +
`TestX86TemplateTie` PASS (23 tests, delta zero vs the r32
baseline); conditional-halt + crossed-trap + range-callee
neighbours PASS (range refusal in the locus-3 pin run);
`test_formal_run.py` t-string set PASS=179 FAIL=0 (gb8, peak
1.1 GB — delta zero vs r32); `dangling_doc_refs --ratchet`
clean (rc 0, zero NEW citations).  No gate/bootstrap/native/
full check (owner's call); touches are formal-only (`formal/
arm64_proof_gen.py`, `formal/x86_64_proof_gen.py`, the test
file) — no stdlib run owed (formal-only, per the standing lane
precedent).  No Scaffold hole was added and no library module
changed (every landed theorem proved; premises that remain
are named hypotheses in companion signatures or the recorded
programme below).

Still open here, in order: the returns theorem at the DEFAULT
`-M 6144` (factoring its nested continuation into a shared
per-entry lemma; call terminal already checks at default,
file clean at `-M 8192`; cert-aliasing measured and reverted
this round — see locus (2)); followed-callee range-loop
contracts (per-visit exit predicate over `ret_to`,
flow-order-generalized back-edge tail — model-name
parameterization landed this round, entry-only discovery
today, refusal pin stands); `f"{t}"` with the general f-string
programme; and the ELF container's own doc.  Segment
extraction (locus 1) is closed: `_segments_*` companions
instantiate `_walks_*` at scanned segments for every supply
shape.  The doc stays open for this remainder; its Done-when
remains met.

## PARKED 2026-12-13 (owner directive) — cold-resume state record

This doc was moved `bugs/hard/` → `bugs/xhard/` at park time; all
content above is intact and is the round-by-round record (rounds
1–22).  This section is the resume point: everything needed to
continue cold is here or in the Status sections above.

**Where:** worktree `work/a20az-formal-pep750-tstring-`,
branch `work/a20az-formal-pep750-tstring-`, claim
`a20az-formal-pep750-tstring-` (registered by the parent lane;
NOT released/renewed by this agent — do not release or renew
without the owner).  Tree was CLEAN at park (checkpoint =
round-22 commit below; the park commit adds only this move).

**Commits on this branch segment (15 commits, rounds 8–22;
rounds 1–7 are in the Status sections above and on the parent
history this branch forked from), grouped by theme:**

 _Member-read semantics (both backends):_
- `211405511` (r8) `.conversion` reads lower as text via
  `mojo_interpolation_conversion_str`; None-sensitive questions
  refuse by name (`template_conversion_refusal`).
- `c0e63f81c` (r9) `print(t)` via `mojo_template_repr`.
- `40ab992e2` (r12) value-position `.value` reads term as the
  field's own model term (sentinel + scope registration).

 _Proof-generator readbacks + contracts:_
- `2c9d78921` (r10) gated member reads stated as readback
  theorems over `TemplateAt` (`lib/Extern.lean` projections).
- `998da2f11` (r13) conversion-helper `char *` contracts
  (`ConversionStrBody`/`ConversionStrReturns`/`…X86`,
  `conversionText`) + conversion chains + via-name sentinel.
- `9e4e20c13` (r14) nested literal reads + while-body ExprStmt.
- `8e11673b3` (r15) nested-statement t-string bindings.

 _arm64 walk terminals:_
- `443eacdee` (r11) pre-BL trap reach in the halt guard;
  literal-base readbacks prove on arm64.
- `97971dd14` (r16) single-arm call terminal (trap-gated) +
  effect-only `for`-range bodies (x86_64).
- `5687ef033` (r17) generalized single-arm acceptance (any call
  count, one selection; edge-removal reachability) + typed pins.
- `fa966c78c` (r18) provenance-less arrivals pinned refusing;
  trap-arm attempt measured/bounded (gate restored).
- `3d7ba223b` (r19) trap weakening landed for forced walks
  (pre-BL gate removed at terminals; `halt_only` guard relaxed
  for `forced_branch`/`two_path` only) — div-in-arm proves.

 _Visibility + arrival ties:_
- `3d7ba223b` (r19) `Template` visible declared kind
  (`declared_type_kind` + `_declared_value_shape` mirror);
  Template-parameter entry-state generic readbacks (callee).
- `c75657d26` (r20) literal caller supply renders in
  `_call_go` (constant-binder dummy `(0 : UInt64)` under the
  all-gated-reads condition); x86_64 real arrival readback,
  arm64 straight-line-leaf boundary; field/container bounded.
- `a36c8fecf` (r21) via-name caller supply (callarg gated
  sites + sentinel intercept); multi-field field arrival from
  construction-site evidence (no-`__init__` positional arm in
  `struct_ctor_field_value`; framed-ctor hook gate dropped in
  both emitters) + field-load readbacks, both backends.
- `c709c1a34` (r22) one-field holder + method-receiver
  classification (single-binding / image-wide-unanimity /
  nearest-preceding-store doors in both emitters'
  `_is_template_base`; shared helpers
  `one_word_local_template_base` /
  `template_field_base_established` in
  `formal/model/structs.py`); helper-return literal tied
  callee-side (return-literal registration + gated dummy
  return + caller sentinel binding) + caller generic
  return readbacks (x86_64; arm64 leaf-bounded).

**What landed, with per-backend boundaries (details in the
Status sections above; do not re-derive):**
- `.conversion` text reads, `print(t)`, proof readbacks,
  conversion contracts/chains: both backends.
- Value-position `.value` (bound + literal bases): both.
- Nested literals/bindings; dead bindings: both.
- Single-arm/two-path walk terminals incl. trap weakening:
  arm64 (post-call traps + pre-call traps on forced walks);
  straight-line div guard still refuses by name.
- Effect-only `for`-range bodies: x86_64 (arm64 loop-layer
  UNKNOWN, pre-existing).
- Typed Template parameter: emitter classification both
  backends; callee generic readbacks both; caller supply —
  literal arg renders both, x86_64 real readback; arm64 stops
  at `_same_image_call_plan` straight-line-leaf boundary
  (plain control pinned identical).
- Via-name arguments: readback-tagged sentinel supply;
  x86_64 both readbacks; arm64 leaf boundary.
- Field arrival: multi-field (construction evidence) tied
  both backends with field-load readbacks; one-field holder +
  method receivers (multi & one-field) classified from
  construction/store evidence — x86_64 readbacks, arm64 leaf
  boundary on method-call shapes; store-established reads
  generate halt-only (no readback emitted).
- Helper-returned literal: callee registration + chain;
  caller via-name generic return readbacks on x86_64; arm64
  leaf boundary; direct reads x86_64 halt-only (callee def,
  no caller readback). Forwarding (return-of-parameter) and
  field-returning helpers refuse by name.

**Measured evidence at park (last full runs, round 22):**
readback suite layers 1–15 PASS (Lean layers run, 0-sorry
assertions in pins); dead-binding PASS; walk neighbours PASS;
declared-param census PASS; value-model suite 154 PASS/0 FAIL;
24-row t-string set in `test_formal_run.py` 144 PASS/0 FAIL;
`dangling_doc_refs --ratchet` clean.  No `make gate`/`bootstrap`/
`native`/full `check` was run by this lane (owner's call);
formal-only touches throughout, no stdlib run (stated per round).
Unverified at park: nothing uncommitted — tree clean at
`c709c1a34` before this park commit; the park commit itself
(doc move only) was not test-run, per directive.

**Remaining, in recorded order, with loci:**
1. `TemplateAt` instantiation at call sites (the
   binder-in-signature programme: `Template` binder in
   `<fn>_go`'s signature + entry-state `TemplateAt` premise +
   call-site threading).  Until then: conditional generic
   readbacks (param/field/return) are hypotheses, honestly
   labelled; a ConversionStr-style CallView return contract
   (`TemplateReturnBody`/`TemplateReturnReturns` + X86 twin)
   should be added ONLY when a generated theorem can cite it
   (no uncited contracts).  Loci: `formal/arm64_proof_gen.py`
   (`_gen_go` sig/env, `_call_go`, `_tstring_template_plan`),
   `lib/Extern.lean`, `lib/X86.lean`.
2. Forwarding-helper compositions (return of a Template
   parameter/field through the same machinery; currently
   VALUE-position refusal at the call intercept's gated-scan
   condition — `_tstring_param_sites` returns None for the
   return read by design).
3. Non-leaf intra-image call follow in the arm64 walk
   (`_same_image_call_plan`: only straight-line leaf callees;
   callee calling out of image needs the return-address map —
   the `FORMAL_arm64_the_universal_theorem_cannot_follow_a_call_into_the_same_image`
   doc's steps).  This gates every arm64 caller-side proof
   above; plain controls pin the identical refusal.
4. Store-established field readback (store-then-read currently
   classifies at the emitter but the proof scan treats the
   store as ungated; locus `_tstring_field_sites` in
   `formal/arm64_proof_gen.py`).
5. Per-element container tie (bound list: ListExpr fold
   refusal; direct element read: halt-only, no readback —
   never present halt reachability as a tie).  Needs a
   list-element model term + subscript-base plan event.
6. Trap-stop terminal proper (a terminal theorem stating
   reachability OF the trap stop; current form is the sound
   but weak trap-weakened disjunct).  Locus:
   `_gen_universal_e2e_cfg` forced walks +
   `_cfg_decomposition_refusal`.
7. `str(t)`/`repr(t)`/`f"{t}"` spellings (currently refused
   via kind/template refusals; measure first).
8. Conversion-text string methods/subscript/containment
   (sentinel refuses by name today).
9. ELF container's own doc (`bugs/hard/` ELF items referencing
   this umbrella — separate doc, not this one's scope).

**Blockers:** none technical for the slices above beyond
their recorded programme sizes.  Operational: the machine-wide
memslot ledger saturates under sibling lanes (88/96 GB held,
long FIFO queues observed at park) — heavy Lean runs queue for
tens of minutes; budget accordingly, do not kill other lanes'
processes (identify-by-pid rules in CLAUDE.md apply).

**Landing note (stack-9 divergence):** master
`formal/arm64_proof_gen.py` moved under this branch at stack-9
(the seq2 branch's competing generator implementation was kept
over the pass-7 one at 4 loci).  This branch still carries the
pass-7-era generator and was deliberately NOT rebased/merged
mid-lane.  All round edits were kept localized (t-string plan/
readback/arrival machinery, `_call_go`/`_bind_one` intercepts,
walk terminal gates, scope plumbing in
`_gen_universal_e2e_cfg`/`generate_*_proof`, model visibility +
ctor-evidence rows, both emitters' `_is_template_base` arms) so
the landing-stack merge stays mechanical; expect the 4 seq2
loci to need hand-resolution against these hunks.  Never touch
`_gen_win_frame`/simp sets (sibling lane a20bm) during landing
either.

**Resume checklist:** read this section + the last two Status
sections (r21/r22) in the moved doc; confirm claim/branch;
run readback layers 1–15 + 24-row set as the baseline before
changing code (expect the memslot queue); proceed at item 1
above.  Do not edit `bugs/hard/README.md`/`bugs/OPEN_WORK.md`
from this lane — the landing stack regenerates the index.


### 2026-12-24: status audit (no code change) — top-of-doc "remaining" is stale; str/repr/f-string spellings verified green

This round did not land code. It audited the actual tree because the
top-of-doc "Required Work / Next Steps" (lines ~33-81) and the user's
task prompt listed items that are already present.

**Measured (code inspection):**
- `lib/ProofLib.lean` already defines `Template`/`Interpolation`
  (L960/L973), `mojo_interpolation_new`/`mojo_template_new` and field
  lemmas (L978-L1051). This matches the doc's own 2026-12-08 note
  ("Lean types are not the blocker").
- `formal/arm64_proof_gen.py` contains the t-string plan/readback/
  chain machinery (`_tstring_dead_bindings`, `_tstring_readback_bindings`,
  sentinel handling in `_bind_one`, Template post-extern chains).
- Both formal codegens build a real Template (not placeholder) and
  handle `str(t)`/`repr(t)`/`String(t)` via the template repr helper
  (`formal/arm64_codegen.py` ~L14426-14455, `formal/x86_64_codegen.py`
  ~L15729-15755).

**Measured (targeted runtime smoke, host arm64, `test_formal_run.run_case`):**
- `tstring_print_str_builds_and_evaluates` (`print(str(t))`) — PASS.
- `tstring_repr_builds_and_evaluates` (`print(repr(t))`) — PASS.
- `f"{t}"` f-string spelling (`print(f"{t}")` with `t = t"n={n}"`) — PASS
  (output `Template(strings=('n=', ''), interpolations=(Interpolation(10, 'n', None, '')))`,
  exit 0). This contradicts the stale tail note "str(t)/repr(t)/f\"{t}\"
  spellings (currently refused ... measure first)"; measure-first shows the
  spelling is accepted now.

**Verification run (started, not awaited in this session):**
- `python3 -m pytest -q test_formal_call_proof_gen.py -k tstring --maxfail=10`
  was started as a targeted proof-gen check; result not captured here
  because the command was still running when this status was written.
- `python3 -m py_compile formal/arm64_proof_gen.py` — OK.

**What remains (real, not the stale top-of-doc list):** the tail "Still
open / hard remainder" items remain the right source, except item 7
needs re-measurement/update for str/repr/f-string (now green on this
tree per smoke above). The proof-model-side gaps (nested-statement
bindings, typed/nested-binding breadth beyond measured cases,
provenance-less Template arrivals, conversion sentinel boundaries,
ELF container) remain open as documented.

### 2026-12-26: `.mojo` t-strings now render TString text; this Template model is `.py`-source only

The language semantics decision (the review of the part3 render fix, deleted
with this fix, and the parent `bugs/hard/TSTRING_what_differs_from_the_languages.md`
"Mojo source" section) has landed: a `.mojo` source's t-string is the language's rendered TString
text, not a PEP 750 Template, while a `.py` source's t-string keeps building a
Template. The rounds above that describe `.mojo` sources as Template builds
are superseded for that source language.

What changed:
- `formal/build.py::_prepare_functions` marks `.mojo` t-strings
  (`model/strings.py::mark_mojo_rendered_tstrings`); `model/builtins.py`
  classifies them `STR_KIND`, and both codegens emit a string concatenation
  through `runtime/fire_runtime.c`'s `mojo_tstring_render_part_{int,bool,double}`
  helpers (`_emit_tstring_rendered`).
- `model/strings.py::tstring_runtime_helpers` puts those render helpers on the
  formal image link line (`formal/build.py::_runtime_word_calls`), so
  `fire.py build --formal` and `formal.first_build` both link.
- The proof generator's `_is_tstring` excludes `mojo_rendered` literals, and
  `_expr_go`/`_expr_go_t`/`_expr_ast` refuse a rendered t-string by name rather
  than claiming a `mojo_template_new` construction the image does not perform
  (this UInt64 model has no rendered-text composition domain yet). The
  Template plan/readback/chain machinery above therefore applies to `.py`
  Template values only; the Template proof rows in
  `test_formal_call_proof_gen.py` write `.py` sources, and a sibling row pins
  the `.mojo` refusal.
- Registered `tstring_*` rows in `test_formal_run.py` pin Python Template
  semantics via `.py` sources (`case_source_suffix`); the new
  `tstring_mojo_*` rows pin rendered `.mojo` text on both architectures.
