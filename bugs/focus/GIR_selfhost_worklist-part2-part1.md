SPLIT: GIR_selfhost_worklist-part2-part1-part1, GIR_selfhost_worklist-part2-part1-part3

# GIR self-host worklist part 2 part 1: the unknown-arity `*args` pair in `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the worklist names the one-pair path of `lower_call_args` as the
next suspect. That path has three SPREAD arms — tuple-slots, list/tuple-literal, and unknown-arity
— plus a pointer-deref arm (`f(*p)` for a Mojo pointer, `emit_calls.py:13157-13161`) that
`funcs/28` does not use, and the `**` family (part 4). This part takes the arm the worklist names:
a single `*x` whose arity is not statically known (a list/tuple variable), the arm that appends
the pass-through pair `out.append((_st, _sv))` at
`mojo/backend_gimple/emit_calls.py:13197`.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part2.md` (list-LITERAL spreads, `emit_calls.py:13184-13193`),
the tuple-slot spreads (part 3, closed by probe-identical on a
from-tree binary; its pin test `test_gir_selfhost_worklist_part2_part3.py`
stays) and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `add3(*args)` with `args` a list variable of unknown arity compile and run under the
self-hosted compiler with CPython's stdout and exit code, by fixing (or clearing) the pair that
`lower_call_args` builds at `emit_calls.py:13197` and that the spread consumer
`_expand_sole_spread_into_fixed_slots` reads back.

## Measured (2026-12-10, this worktree)

- The reference path is already correct and is the oracle:
  `python3 fire.py run tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` exits 0 and its
  output is `diff`-clean against `python3` on the same file. The single-shape probe
  (`args = [1, 2, 3]; print(add3(*args))`) is also `SAME` under `fire.py run`.
- The emitted C for the arm, from one module compile
  (`gimple_codegen.compile_to_gimple(src, do_imports=False)` on
  `mojo/backend_gimple/emit_calls.py`; 0.5 GB peak, 20 s, 487,384 lines — cheap enough to repeat):
  the pair is a `mojo_list_new()` tuple with kinds `"pi"`, appended to `out` with
  `mojo_list_append_kinded(out, <pair>, 'l', 'l')`; the consumer then reads element `i` with
  `mojo_list_get_untyped(arg_pairs, i)` and subscripts that WORD
  (`mojo_word_subscript(word, 0)` / `(word, 1)`, source lines 13359-13360).
- `mojo_word_subscript` (`runtime/fire_runtime.c:13857`) raises exactly
  `object is not subscriptable` for a word that is not a box of a subscriptable kind, a lazy
  range, a registered list/bytes, a registered dict read with a str key, or a str. So the
  worklist's message names a word that reached a `mojo_word_subscript` read and was none of those;
  in the spread path the only such reads are the pair reads at source lines 13359-13360 (part 4
  owns the `_kwp[0]` read at 13353).
- There is no self-hosted binary in this worktree and none in `SELFHOST_OUT`; building one is
  ~15 min / ~10 GB (`tools/selfhost_probe.py`), which is an integrator job for a light worker.
- The earlier `_kwp is not None` failure of the same class is already fixed (commit fca35dff2,
  `_has_kwp`); this part is the remaining pass-through pair only.

## Acceptance

- The arm's program and `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` are OK under the
  self-hosted binary (probe verdict OK, exit 0, CPython's output), once parts 2, 3 and 4 cover
  their arms too.
- The doc records which value was being subscripted and why it was not a live pair — measured on
  the binary (a print of the pair word's runtime kind at the read, or an lldb breakpoint on
  `mojo_word_subscript`), not guessed.
- Reference behaviour is unchanged: `fire.py run` on the arm's program and on `funcs/28` still
  prints CPython's output.

## Done when

New test `test_gir_selfhost_worklist_part2_part1.py` (added by this part). It writes the arm's
program (`def add3(a, b, c)`, `args = [1, 2, 3]`, `print(add3(*args))`) into a scratch directory,
asserts `python3 fire.py run` on it equals `python3` on it, and then runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> <program>` and asserts the verdict is OK. It FAILS
(does not skip) when `SELFHOST_OUT` is unset, so an unbuilt binary cannot read as a pass.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py

The self-hosted half costs seconds per run; the one ~15-minute build behind `SELFHOST_OUT` is the
integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure before changing anything: reproduce the arm on the binary, then print the pair word and
  its kind at the consumer's read. The fix belongs where the pair is built or read, in
  `lower_call_args`/its consumer — not a `funcs/28` special case.
- `arg_pairs` is a `MojoList *` of pairs; a pair is `(ctype, value)`. If the word at element `i` is
  not the pair, find who wrote that slot: this arm (13197), the slots/literal arms (parts 2/3), the
  pointer-deref arm (13159-13161, unused by `funcs/28`) or the `**` branch (part 4).
- Do not add a second pair representation beside the existing one; if a typed carry is needed,
  reuse `_tuple_elem_value`'s accessor choice rather than inventing a parallel reader.

## Status (2026-12-13, respawn a20cc round): consumer defects fixed and measured on the reference compiler; binary verdict still open

Measured this round (no binary at round start; build queued, see below):

- **Reference compiler battery** (~60 unknown-arity shapes through `fire.py build` + run vs
  CPython; interpreter agreed with CPython on every shape). The basic arm
  (`add3(*args)`, positional-around-spread, two spreads, param/return/slice/loop-built
  spreads, str/float/list/object elements at top level) was already correct compiled.
  The defects were in this arm's CONSUMER, `_expand_sole_spread_into_fixed_slots`, and the
  `*args`-callee binder it delegates to (`_bind_spread_vararg_call`):
  a None/bool element spread into a tagged-word parameter arrived as the bare word 0/1
  (`mojo_list_get_int` slot reads strip the box `mojo_args_extend_word` packed);
  a short spread bound a typed zero and a long spread dropped its surplus where CPython
  raises `TypeError`; the same typed-zero fallback in the binder for `g(*[])` against
  `def g(a, *xs)`.
- **Producer/consumer pair agreement re-measured in the emitted C** of
  `mojo/backend_gimple/emit_calls.py` (`compile_to_gimple`, `do_imports=False`): the
  pass-through pair is `mojo_list_new()` + `append_str`/`append_word` kinds `"pi"`,
  appended `mojo_list_append_kinded(out, <pair>, 'l', 'l')`; the consumer reads
  `mojo_list_get_untyped_keep_none(arg_pairs, i)` and subscripts that word, so a healthy
  pair (bare list pointer from a kind-`'l'` slot) subscript reads fine. The side tests in
  this function also lower soundly: `_slots` is tested against the boxed-None word
  (`mojo_box_word(mojo_box_none()) == 0`, and a dict miss boxes to that same 0);
  `_bound_d`/`_bound_x` get the combined null-or-None-box test; `_kwp` is gated by the
  `_has_kwp` flag (fca35dff2) and `_kwnames` by `mojo_truthy_word`. So the mojoc43
  `object is not subscriptable` on this arm is NOT reproduced by the static shape today —
  the `_has_kwp` fix already in tree is the likely clearance. The runtime word kind on
  the binary is still unmeasured (build below).
- **Evidence-rule clarification (measured, not a spread defect):** an UNtagged parameter
  (no annotation, no default, no literal call site, no body conflict — `show3` used only
  via `str()`) loses None/bool kinds on a direct `show3(xs[0], xs[1], xs[2])` call
  exactly as on `show3(*xs)` (both print `0|0|1`). Spread/direct parity is the invariant;
  the fix below makes tagged parameters agree across the two call shapes, which is what
  the written-out call already did.

Landed (`mojo/backend_gimple/emit_calls.py`, `emit_infra.py`, `runtime/fire_runtime.{c,h}`,
`mojo/middle/rt_sigs.py` regenerated):

- `_expand_sole_spread_into_fixed_slots`: a tagged-word parameter's slot now reads
  `mojo_list_get_boxed_tagged` (and its `**`-dict read goes through the existing
  `_read_dict_slot_into(boxed=...)`), the slot is `_word_mark_tagged`, and a bool/None
  DEFAULT fills tagged (`_spread_default_value` / `mojo_box_none`). Tagged-ness is read
  from `_param_box_names` ∪ `_param_box_defaults` by parameter name (presence tests into
  typed locals; a copy, never the table's own set). Plain int/pointer slots keep the
  `mojo_list_get_int` read, so arithmetic callees never receive a box pointer.
- Runtime arity: a required slot the packed list does not reach raises CPython's
  missing-required `TypeError` (per-slot static message via the new
  `_spread_missing_message`, names from `_callee_slot_layout`); surplus elements against
  a DEFINED fixed-arity callee (layout known, no `*args` slot) raise through the new
  runtime helper `mojo_raise_too_many_positional` (CPython's exact pluralisation).
  Unlaid-out callees keep the old surplus-drop.
- `_bind_spread_vararg_call`: the same tagged read for tagged parameters (name-table
  lookup, plus the bool-default case it already had), the dict read now passes the full
  `_boxed_slot`, and the no-element/no-default branch raises missing-required when no
  `**` dict is present.
- `_box_param_call_args` (emit_infra): an omitted-argument slot that already holds a
  tagged word (a spread expansion put it there) is recorded in
  `_tagged_call_arg_vals` so `_emit_call` does not `mojo_unbox_plain` it back to 0.

Verified this round: the Done-when test (below) — reference half 3/3, compiler half
18/18 shapes match CPython. `test_gir_selfhost_worklist_part2_part4.py` — reference and
compiler halves pass (28/28 shapes; its self-hosted half fails unset, by its spec).
`python3 tools/suite.py stdlib` exits 0 (`stdlib-syntax` ok, 2.4 GB peak;
`stdlib-dylib` DISABLED by its bug-doc switch, not run). The sibling static tests
(`..._part1_part2.py`, `..._part1_part3.py`) initially caught a real self-host hazard in
the first cut of this fix (a destructure-copied `_slot_names` refused when
`emit_calls.py` is itself compiled); restructured to the subscript pattern
`_bind_star_callee_spread` uses, after which both pass — their consumer-read patterns
also had to follow master's 2026-12-12 keep-None subscript read (281bd6938:
`mojo_list_get_untyped_keep_none` + `mojo_word_untyped_from_keep`), stale since before
this round and unrelated to this fix; both tests now accept both spellings.

Still open (the doc is NOT deleted):

1. **The self-hosted binary verdict** — the doc's core acceptance and the runtime
   subscripted-word reading. A build from this branch was queued under
   `tools/memslot.py --gb 30` into `build/selfhost-a20cc/` (log in
   `build/selfhost-a20cc/build.log`; still queued behind other lanes' 30 GB builds when
   this round committed — the waiter was left running, and admission reads the tree as
   landed). Next step: `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part1.py`, plus `probe` on
   `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` once parts 2/3/4 confirm
   their arms on the same binary.
2. **Method calls**: `obj.m(*args)` with `args` a list variable never expands in
   `_lower_struct_method_call`'s ordinary path (`_repack_method_call_spread_args` only
   fires for hardcoded `_func_kwargs_slot` methods) — measured: the list itself binds as
   parameter 0 / as the sole `*args` element. Fix site: emit_methods ordinary path,
   reusing this consumer with the method's non-self parameter types.
3. **Builtin `print(*args)` / `len(*args)`**: measured printing/binding the list itself
   (`print(*[1, 2, 3])` literal works via the elem arm; the unknown-arity variable does
   not reach `_expand_sole_spread_into_fixed_slots` with usable `expected_params`).
4. **Bytes-variable spread** (`pair2(*b"ab" var)`): `fire.py build` fails in gcc
   ("aggregate value used where an integer was expected") — a bytes-iteration lowering
   shape outside this arm's list/tuple scope.
5. **Binder `**` corners (part4 family, untouched here):** a required `*args`-callee
   parameter supplied only by the `**` dict reads the typed zero, and a leftover key in
   that dict is dropped instead of `mojo_raise_unexpected_keyword` (both measured:
   `g(*[7], **{"b": 1})` against `def g(a, *xs)` printed `7|0`).

Done when (unchanged): `test_gir_selfhost_worklist_part2_part1.py` (landed this round).
It writes the arm's program plus the family shapes, asserts `fire.py run` equals
CPython (reference half) and `fire.py build` + run equals CPython (compiler half), then
runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on PROGRAMS and asserts rc=0 and
`identical`. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py

## Status (2026-12-13, round 2): method spreads, print/len spreads, bytes spread, and the *args-binder `**` judgments landed; binary verdict still queued

Measured first on the reference compiler (per-shape `fire.py build` + run vs CPython),
then fixed at each locus. All shapes below were BAD before this round.

**Method calls** (`emit_methods.py`). Ordinary instance methods never expanded an
unknown-arity spread (the container bound as parameter 0; `*args` methods packed the
list as their sole element; str parameters crashed printing a list pointer). Landed:
- `_expand_method_unknown_spread` (new): fixed methods go through round 1's
  `_expand_sole_spread_into_fixed_slots` with candidate-aligned hint names (tagged
  reads, missing/surplus TypeErrors); `*args` methods go through
  `_bind_spread_vararg_call` with non-self `ptypes_override` (new optional binder
  parameter) and the `**kwargs` slot index derived from the aligned names.
- `_expand_sole_spread_into_fixed_slots` gained `hint_names`/`hint_star` (method
  callees have no free-function layout row; the hint drives the kwp dict-read names,
  the surplus guard, and missing-name messages).
- The chosen-candidate path (`_build_call_args_for_candidate`) is bypassed for
  spread calls without written kwargs or ref-scalar params (it bound the container
  as parameter 0 and zero-padded); written-kwargs spreads keep the builder.
- `_lmc_unbound_class_receiver` (`Cls.m(...)` classmethod/staticmethod/unbound):
  expands via the same helper instead of per-arg `lower_expr`, and its zero-pad now
  raises missing-required for slots with no recorded default.
- Static surplus judgment in `_lower_struct_method_call`: a literal/elem-expanded
  over-arity call emitted the runtime too-many TypeError instead of a gcc
  "too many arguments" hard error (truncated afterwards only to keep the
  unreachable emission gcc-valid).
- The receiver heuristic no longer reads a real classmethod's `cls` placeholder slot
  as a static: instance classmethod calls shifted every argument by one slot
  (`calc.make3(1, 2, 3)` reached the body as cls=1, a=2, b=3, c=pad-0).
- `_lsmc_pad_defaults`: bool/None defaults fill tagged into word parameters, and a
  named slot with no recorded default raises missing-required instead of the
  typed zero.
- `_box_param_call_args` (emit_infra): the spread early returns now preserve
  already-tagged slot words (`_preserve_tagged_arg_vals`), which method calls lost
  (their callee key misses `_callee_param_is_tagged`'s csym map).

**Builtin `print`/`len`** (`emit_infra.py` `_gen_print`, `emit_calls.py`
`_lower_builtin_len`): `print(*[1, 2])`, `print(*t)` (tuple variable) and
`len(*[[1, 2]])` / `len(*args)` (one element, any container kind) now match CPython,
including `len`'s exactly-one-argument TypeError for empty/multi-element spreads
(runtime count check for unknown containers). `_gen_print` lowers through
`lower_call_arg_pairs` with per-part nodes kept index-aligned; a spread node's
`_quick_type` (the container's type) no longer routes tuple-slot elements into the
list-repr arm (was a segfault).

**Bytes spread**: `pair2(*s)` with `s: bytes` dereferenced the bytes struct
(`_t = *s`, gcc "aggregate value used where an integer was expected") because
`MojoBytes *` was missing from `lower_call_arg_pairs`' container exclusions in the
pointer-deref arm. Added; bytes now unpack as ints through the unknown-arity arm.

**The `*args`-callee binder's `**` judgments** (`_bind_spread_vararg_call`, the binder
this doc's consumer delegates to — landed here; the fixed-callee by-name binder
`_try_lower_call_with_dict_spreads` remains part 4's): a required parameter is now
supplied by the `**` dict (the dict read is no longer gated on the parameter having
a default), a name supplied both positionally and by dict raises multiple-values,
a dict miss on a required parameter raises missing-required, and leftover keys
against a callee with no `**kwargs` slot raise unexpected-keyword on a popped copy
(the caller's dict is never mutated).

Verified this round: the Done-when test — reference half 6/6, compiler half 52/52
shapes match CPython (self-hosted half fails unset, by design).
`test_gir_selfhost_worklist_part2_part4.py` — reference + compiler 28/28 pass.
`test_selfhost_sig_types_declared.py` passes. `python3 tools/suite.py stdlib` exits 0
on retry (`stdlib-syntax` ok; first attempt RESOURCE-capped at its 4 GB ceiling
under machine load, peak 2.3 GB on the retry). `test_dict_spread_method_call.py`
12/12 engine outputs agree. `test_gir_selfhost_worklist_part8_part3.py` times out in
this tree's runner route under current machine load — measured as a launch-contention
flake, not a regression: its compiled exe stalls ~22-35 s in dyld launch (0.002 s
user time) on BOTH this tree and a 903067cce baseline worktree, and produces the
expected output when run untimed; the 903067cce baseline passes the test by timing
luck. All three touched compiler modules re-verified to compile standalone
(`compile_to_gimple(do_imports=False)`, no refusals) after the mixed-kind fix above.

Still open (the doc is NOT deleted):

1. **Self-hosted binary verdict**: round 1's queued build hit a mixed-kind refusal
   in the new `_lmc_unbound_class_receiver` code (`arg_pairs` bound to both a
   container and the None word) — fixed (int presence flag) and all three touched
   modules re-verified to compile standalone; the build was relaunched with an
   ABSOLUTE output path into `build/selfhost-a20cc/` and was queued at commit time.
   Next step unchanged: `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part1.py` plus the part2/part3/part4 Done-when
   companions, per-shape identical/different recorded here.
2. **`print(*args)` with an unknown-arity container** still prints the list
   (`[1, 2, 3]` for CPython's `1 2 3`): `_gen_print`'s parts list is compile-time,
   and the runtime-loop emission (with the separator's first-argument logic) is a
   separate change to that function's emission loop. `len(*"ab")` likewise keeps
   the old path (answers 2 where CPython raises) — the str-container spread count
   is not statically 1 and the unknown-container arm declines non-list types.
3. **Chosen-path spreads with written kwargs** keep the candidate builder (binds
   the container as parameter 0) — the bypass declines when `node.kwargs` is
   present because the builder's by-name overlay has no expansion twin yet.
4. Generator-method call loci (`_lmc_generator_method`, generator-start packing)
   were not measured this round; a spread into a generator method takes those
   paths, not the ones fixed here.

## PARKED 2026-12-13 (owner directive; cold-resume state)

Claim `a20cc-gir-selfhost-worklist-` (parent-managed; do not release/renew here),
worktree `work/a20cc-gir-selfhost-worklist-`, branch
`work/a20cc-gir-selfhost-worklist-`. At park time the working tree was CLEAN — no
checkpoint commit was needed; the only park commit is the doc move itself.

Commits on this branch (oldest first):

- `a2e69e3f0` — master at branch creation (stack-landall4).
- `903067cce` (round 1) — unknown-arity spread consumer fixed: tagged boxed slot
  reads + tagged bool/None defaults in `_expand_sole_spread_into_fixed_slots`,
  runtime missing/surplus `TypeError` (new `_spread_missing_message`,
  `mojo_raise_too_many_positional` in `runtime/fire_runtime.{c,h}` +
  `mojo/middle/rt_sigs.py` regen), binder boxed read for bool-default params,
  Done-when test created (compiler half 18/18), sibling static tests refreshed for
  master's keep-None subscript read.
- `07515d740` (round 2) — method-call spreads (`_expand_method_unknown_spread` in
  emit_methods: ordinary + chosen-candidate bypass + unbound class receiver;
  `_expand_sole_spread_into_fixed_slots` hint params; binder `ptypes_override`;
  static surplus judgment; classmethod receiver-heuristic fix; `_lsmc_pad_defaults`
  tagged defaults + missing raise; `_preserve_tagged_arg_vals` in emit_infra),
  `print` literal/tuple-slot spreads + `len(*xs)` expansion, bytes excluded from
  the pointer-deref arm, `_bind_spread_vararg_call` `**` supply/duplicate/leftover
  judgments. Done-when compiler half grew to 52/52.
- `e273b1bd1` — merge of master `e6bd464b6` (self-host recovery + sig fix line).
  One conflict (`_expand_sole_spread_into_fixed_slots` signature), resolved keeping
  both sides (hint params + master's `arg_kinds: list` annotation).

Measured evidence at park: Done-when reference 6/6 and compiler 52/52 (re-verified
post-merge); part2_part4 companions compiler 28/28; part2_part1_part2/part3 static
tests pass; `test_selfhost_sig_types_declared.py` pass; `test_dict_spread_method_call.py`
12/12; `python3 tools/suite.py stdlib` exit 0 (one RESOURCE retry, peak 2.3 GB).
`test_gir_selfhost_worklist_part8_part3.py` timeouts in this tree are a measured
dyld-launch-contention flake (baseline exe stalls identically ~35 s at 0.002 s user
time; output correct untimed), not a regression.

UNVERIFIED / blockers (read before resuming):

- **No self-hosted binary verdict.** `build/selfhost-a20cc/` holds only logs
  (`build4.log` is the latest). Two build attempts FAILED at the gcc stage with
  identical errors: build3 (pre-merge tree) and build4 (post-merge `e273b1bd1`,
  absolute output path): `fire_compiler.py:10769` etc. "expected expression before
  '(' token" on Parser method calls (`self._advance(); return
  self._parse_funcdef([])`), "invalid argument to gimple call" at :11169, and
  post-merge also `gimple_codegen.py:5659` in the delegating
  `_expand_sole_spread_into_fixed_slots` wrapper ("expected expression before '-'
  token"). A minimal Parser-class repro through `compile_to_gimple` emits CORRECT
  C, so the locus is unbisected: candidates are round-2 method-call emission
  changes in emit_methods, or pre-existing stage1 breakage on both bases.
  Decisive first resume step: `fire.py build fire.py` (stage1 only) on a clean
  master worktree vs this branch, then bisect emit_methods. Also standalone:
  `mojo/backend_gimple/cpp_core.py` REFUSES to compile ('api' bound to both
  `MojoDict *` and a tagged generator word) — a file this branch never touched;
  pre-existing-on-master not yet verified. Builds hit these as non-fatal
  fallbacks at module level but gcc then fails on the generated C above.
- Machine contention is severe (memslot queue, dyld launch stalls 20-35 s):
  budget accordingly; builds need `--gb 30` + generous `--minutes` and an
  ABSOLUTE output path (relative paths are lost inside selfhost_probe's tempdir).

Remaining items in Status order (resume in this order):

1. Bisect the stage1 gcc failures above; rebuild; run the Done-when self-hosted
   half (`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py`)
   plus part2/part3/part4 Done-when companions; record per-shape
   identical/different. The doc's original acceptance (which word was subscripted
   on the binary) is still unmeasured at runtime — static evidence says the pair
   shape is sound and `_has_kwp` (fca35dff2) is the likely clearance.
2. Method-call spreads: landed in round 2 (`07515d740`); re-verify on the binary.
   Still open inside it: chosen-path spreads WITH written kwargs keep the
   candidate builder (container binds as parameter 0); generator-method loci
   unmeasured.
3. Builtin spreads: `print(*args)` with an unknown-arity container still prints
   the list (needs a runtime-loop emission in `_gen_print`); `len(*"ab")` keeps
   the old path (answers 2, CPython raises). Literal/tuple-slot `print` and all
   measured `len(*xs)` shapes are fixed.
4. Bytes-var spread: landed (deref-arm exclusion); re-verify on the binary.
5. Binder `**` items: the `_bind_spread_vararg_call` supply/duplicate/leftover
   judgments landed HERE (this doc's consumer delegates to that binder). Items
   staying with part4 (`GIR_selfhost_worklist-part2-part4`): everything in
   `_try_lower_call_with_dict_spreads` (fixed-callee by-name binder) and explicit
   `name=` vs `**`-key duplicate checking — not this doc's scope.

Doc disposition on resume: delete this doc only if the Done-when passes on BOTH
reference and self-hosted binaries AND no in-scope remainder remains (item 3's
unknown-var `print` is in-scope; `funcs/28` full acceptance additionally needs
parts 2/3/4 confirmed on the same binary). Otherwise append the next dated Status.

## Status (2026-12-13, a20n89 resume round): written-kwargs method spreads landed; compiler/self-hosted verdicts blocked by master's stdlib-dylib

Branch `work/a20n89-gir-selfhost-worklist-part2-pa`. Commits: `c32b6e8ef` (unpark
move `bugs/xhard/` -> `bugs/hard/`, doc-only), `b3f861494` (the fix below; this
Status is the next commit).

Re-verification of the landed rounds on current master first: round 1
(`903067cce` lineage) and round 2 (`07515d740`) are both on master — the tagged
spread reads, runtime arity raises, `_expand_method_unknown_spread`,
`mojo_raise_too_many_positional` and `_preserve_tagged_arg_vals` are all present.
The Done-when test's reference half passes 6/6 here. Its compiler half is
**baseline-red on master, exonerated by trivial repro**: every built exe
(59/59 shapes, including a trivial `print("hi")`) exits 1 with empty stdout,
crashing in the `libmojostdlib` initializer (`AttributeError:
__dataclass_fields__` in the `_colorize` toplevel ctor, before main) — the same
known-red master stdlib-dylib recorded by the part2-part4-part1 lane
(`184e96369`; `stdlib-dylib` is DISABLED by its bug-doc switch). Rebuilding the
dylib from this tree (both python3.15 and python3.14) reproduces the identical
crash. So no compiled-exe verdict (reference-compiler or self-hosted) is
obtainable on this master until that dylib lands; the compiler evidence below
is generated-C inspection, and no probe verdict is claimed.

Landed (`b3f861494`, `mojo/backend_gimple/emit_methods.py` only) — PARKED item
2's remaining chosen-path-with-written-kwargs shape, measured BAD before in
the emitted C (`calc.add3(*args, c=3)` bound the list pointer cast to int64_t
as `a` and literal 0 for `b`/`c`, the keyword value never lowered — in BOTH
the chosen-candidate branch and the ordinary path, whose consumer declines
on `node.kwargs`):

- New `_expand_method_spread_with_kwargs`: packs the written keywords into
  one dict pair (`gen._pack_kwargs_dict` over `gen.lower_expr` values) and
  presents it to `_expand_method_unknown_spread` as a synthesized `**`
  spread — the CallExpr node is shimmed (`args` + one `UnaryOp('**', …)`,
  `kwargs=[]`) for the call and restored after — so by-name supply,
  multiple-values, missing-required (fixed consumer) and kwonly-after-`*args`
  supply (vararg binder) are the consumer's own judgments, exactly as for a
  literal `**{...}`. A fixed callee with no `**kwargs` slot additionally
  gets the binder's leftover arm (pop known names on a copy, then
  `mojo_raise_unexpected_keyword`), which the fixed consumer lacks.
  Decline detection is identity against the shim pair list (the consumer
  hands it back unchanged; the vararg binder returns None); on decline a
  fixed callee falls back to the builder's by-name overlay reusing the
  keyword pairs already lowered for the dict, and a vararg decline keeps
  the lowered pairs untouched (pre-existing shape).
- Wired into both loci: the chosen-candidate branch (replacing the
  `not _cnode.kwargs` gate that kept written-kwargs spreads on the builder)
  and the ordinary path (unknown-star arm, plus the elem/literal-spread arm
  whose written keywords were likewise dropped). Ref-scalar convs and an
  existing `**` spread still decline the shim, keeping today's paths.

Measured on this tree (generated C via `compile_to_gimple(do_imports=False)`
per shape, plus `fire.py run` reference): `add3(*args, c=3)` now emits slot
reads with `mojo_dict_get_int` for `c`, a contains-check duplicate raise and
missing-required raises; `add3(*args, z=1)` emits the guarded
unexpected-keyword raise; `gfix(*args, b=9)` (kwonly after `*args`) reads `b`
from the dict and pops it in the leftover arm; the tagged shape
(`b=None, c=False`) reads through the dict_get family like the passing
`**{"b": None}` twin. Plain no-kwargs spreads emit byte-identical shape to
before (no dict traffic). `emit_methods.py` re-verified standalone
(`compile_to_gimple(do_imports=False)`, 630k lines, no refusal markers, helper
present).

Verified: Done-when reference half PASS 6/6; family reference 58/59 shapes
match CPython via `fire.py run` — the one failure (`method_super_spread`, a
`super().m(*args)` interpreter shape) is baseline-identical on an unmodified
master worktree (`TypeError: '_MojoSuper' object is not callable` in
`myinterpreter.py` on both trees), not this change. Done-when compiler half:
59/59 fail with the baseline-identical dylib-initializer crash above (empty
stdout, rc=1, trivial program included) — the 7 new written-kwargs shapes are
among them and cannot be exe-verified until the dylib lands; their compiler
evidence is the emitted-C inspection recorded here.
`MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exits 0 (1 passed:
`stdlib-syntax`, peak 4.5 GB; `stdlib-dylib` DISABLED by its doc switch, so
no skip-count comparison).

Still open (the doc is NOT deleted):

1. **Self-hosted binary verdict** (PARKED item 1, unchanged): no binary built
   this round (memslot at its 120 GB cap; the stdlib run queued behind 12
   jobs). Integrator steps, exact order: (a) once master's stdlib-dylib is
   green, build from the integrated tree with an ABSOLUTE out_dir,
   `python3 tools/memslot.py --gb 30 --minutes 240 --label
   a20n89-gir-selfhost-worklist-part2-pa -- python3 tools/selfhost_probe.py
   build <ABS dir>`; (b) smoke the binary on `print(1)`, plain
   `calc.add3(*args)` and `calc.add3(*args, c=3)`; (c) run the Done-when
   (`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py`,
   now 59 compiler shapes + 6 self-hosted PROGRAMS) and the part2/part3/part4
   companions on the same binary, recording per-shape identical/different.
2. **Compiler-half exe verdict** for the 7 new written-kwargs shapes (and the
   previously-passing 52) once the dylib initializer crash is fixed upstream:
   rerun the Done-when test; the emitted-C evidence above predicts passes.
3. PARKED item 3 unchanged: `print(*args)` with an unknown-arity container
   still prints the list (needs the runtime-loop emission in `_gen_print`);
   `len(*"ab")` keeps the old path. Generator-method call loci remain
   unmeasured (PARKED item 2 remainder).

## Status (2026-12-14, a20n440: the unknown-arity pair measurement part closed)

The static-plus-runtime measurement part for the pass-through pair
(`add3(*args)`; producer append under kind `'l'`, consumer typed-accessor
reads) is deleted in closing commit `1704e2ec3` (lane
a20n440-gir-selfhost-worklist-part2-pa). Evidence on that tree (base
`0f4fd130e`; fleet green `3169f082c` and the runtime-reading closing
commit `b98cd90e6` verified ancestors): static named test fresh 3/3 OK;
sole from-tree fleet-form build (`tools/memslot.py --gb 30 --minutes 240
-- python3 tools/selfhost_probe.py build <abs-out>`, no nested memcap, no
sibling/CAS binary) exit 0, peak 20.4 GB; full runtime-reading done-when
exit 0 (reference PASS, self-hosted probe `add3` and funcs/28 `identical`
rc=0, lldb filtered pair read len=2, no raise); direct probe `add3` and
`28_star_double_star_unpack` both `identical (0 diff lines)`. No
production code was touched, so no stdlib/test_gimple baseline run is
owed. The SPLIT line above is repaired (that part's stem removed), the
hard-index row is removed, and the runtime-reading test's docstring
citation is rewritten to name the shapes, all in the closing commit;
`--ratchet` exit 0 zero-NEW. This doc and its remaining parts stay open
for their own Done-when.

