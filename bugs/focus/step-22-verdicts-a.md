# step-22 verdicts (chunk a)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 1 | bootstrap_test_classes.mojo | T | create_point returns a frame address, and the returned-frame convention needs a caller to reserve a block and pass its address — and create_point is this | create_point returns a frame address but is the ENTRY, causing convention mismatch |  |
| 2 | formal/build.py | T | build: parse error: /Users/mrs/net/chatgpt/claude/mojo-reference2/formal/build.py:19162:19: Unexpected COLON(':') | not Mojo source |  |
| 3 | formal/hostmods/subprocess.mojo | T | build: run returns a frame address, so it needs one hidden word for the caller's block — and it already takes 14 arguments, which is this path's whole argument | build: run returns a frame address but takes 14 args, exceeding ABI budget |  |
| 4 | formal/x86_64_decode.py | T | build: decode_one returns a frame address on one path and falls off the end of its body on another, so a caller that reserved a block for the result would read a block nobody wrote: the bytes are whatever the scratch held. Every path that leaves the function must return a frame address, so that the caller's one reservation is the right one — give the last branch a `return the frame in 'decode_one_insn()'` as well, or copy a field out instead of returning the object | not Mojo source |  |
| 5 | runtime/stdlib_wrapper.mojo | T | build: main: `now` is called, and it is imported from `time`, so the call has to bind a symbol `time` exports. **`time` declares no function or struct named `now` at all** | time is not declared in time module |  |
| 6 | t1.mojo | T | build: sys.exit(): `sys` is a linked module but it exports no `exit`, so the call has no symbol to bind. What it does export: api_version, byteorder, flush_output, get_coroutine_origin_tracking_depth, get_int_max_str_digits, getdefaultencoding, getfilesystemencodeerrors, getfilesystemencoding, …. A name `doc/ABI.md`'s export rule excludes (a leading `_`, a generic template, an overload, or a C library symbol such as `exit` or `write`) is not advertised | time's `exit` not exported; need proper export rule for sys module |  |
| 7 | test_arm64_encoders.py | T | build: parse error: test_arm64_encoders.py:933:0: Expected RPAREN got EOF('') | not Mojo source |  |
| 8 | test_char_star_local_regress.py | T | build: print() cannot tell whether SubscriptExpr is a string or a number on the formal arm64 path, and guessing would print an address as if it were text (or a number as if it were text) | print() cannot reliably determine string vs number on arm64 path |  |
| 9 | test_dict_literal_container_key_pin.py | T | build: d['a'] is a subscript whose index is a tuple. A value here is one 64-bit word and a list is a flat blob of words, so a tuple index has no representation on this path | tuple index has no representation for dict key lookup |  |
| 10 | test_exception_object_attributes_regression.py | T | build: f.read() is a method call on a value, and this backend lowers only add, append, clear, close, write (on a file descriptor) and the string methods count, endswith, find, lower, lstrip, rstrip, startswith, strip, upper — the receiver is a name on this path, and 'read' is not one of those methods of those receivers, so adding it to either table would be a guess about what it means on 'int' | f.read() not supported for file-like objects |  |
| 11 | test_formal_globals.py | T | build: parse error: test_formal_globals.py:2332:0: Expected RPAREN got EOF('') | not Mojo source |  |

TOTALS: T=11 M=0 S=0 C=0

## 2026-11-22: row 5 is a false positive -- `now` is an intended ABSENT fixture

`runtime/stdlib_wrapper.mojo`'s `from time import now` is not a defect. It is the
measured fixture for the formal model's `reflect.EXCL_ABSENT` answer -- "the
module declares no name under this spelling at all", the fifth answer that is
NOT an exclusion (`formal/model/module.py:2037`, which names this exact line:
"every one of the four enumerated rules was false about
`formal/hostmods/time.mojo`, which declares no `now` at all"). The file is a
69-byte deliberate negative case, and the model handles it explicitly. No fix.

## 2026-11-22: rows 2, 7 and 11 contradict the sweep's own premise

Their reason reads "not Mojo source", but `tools/formal_sweep.py`'s docstring is
explicit that the sweep covers "`*.py` / `*.mojo`" because "Mojo is a Python
superset, so .py files are valid inputs". So a `.py` file failing the arm64 build
is a RESULT, not a reason to dismiss the row -- the same verdict appears in chunk
b (rows 12, 13, 25) and chunk c (row 25). Either the premise or the verdict
wording is wrong; until that is settled these rows should not be read as
"dismissed". What is true is that the arm64 path does not implement Python-only
constructs (annotations at those columns), which is a coverage statement, not a
false positive.

## 2026-12-13: partial fix landed (branch `work/a20n09-step-22-verdicts-a`, commit `68cdcb008`)

Re-measured every row on the current tree with
`fire.py build --formal --no-prove --backend=arm64 <file>`. Per-row state:

| # | file | current verdict |
|---|------|-----------------|
| 1 | bootstrap_test_classes.mojo | BUILDS. `create_point` now returns `Int` (file changed upstream 2026-11-30); the T verdict is stale. |
| 2 | formal/build.py | Parse error gone. Now `not-answerable/unresolved-import` (8 named imports). Note the sweep's `find_source_files` skips `formal/*.py` today, so this row is not in sweep scope any more. |
| 3 | formal/hostmods/subprocess.mojo | BUILDS with admitted contracts (exit 0). Resolved upstream (`CompletedProcess` constructor signature, 2026-12-10). |
| 4 | formal/x86_64_decode.py | STILL REFUSES — see below. |
| 5 | runtime/stdlib_wrapper.mojo | Unchanged, by design (false positive, above). |
| 6 | t1.mojo | Unchanged, by design: `sys.exit` absence is the settled ABI export rule (`formal/hostmods/sys.mojo:54`), and `test_formal_toplevel.py` asserts this refusal is CORRECT. Not a fix target short of overturning that rule. |
| 7 | test_arm64_encoders.py | PARSE FIXED by this lane. Now refuses at a host import (`importlib.util`) — `not-answerable`, past the parser. |
| 8 | test_char_star_local_regress.py | Still refuses: formal `print()` cannot type a subscript result (`formal/model/builtins.py`). Genuine formal-backend feature work; remains. |
| 9 | test_dict_literal_container_key_pin.py | Still refuses: tuple index has no representation on the formal path (`formal/model/layout.py:2742`). Remains. |
| 10 | test_exception_object_attributes_regression.py | File DELETED by its own fix commit (2026-12-09, `182310a61`). Row moot. |
| 11 | test_formal_globals.py | PARSE FIXED by this lane. Now refuses at an unresolved import (`exec_budget`) — `not-answerable`, past the parser. |

### What landed: the parser fix behind rows 7 and 11 (commit `68cdcb008`)

Both files died with `Expected RPAREN got EOF` at the last line, but the
token stream is balanced — the parser desynced mid-file. Root cause: the
convention-prefix guards in `_parse_unpack_target`,
`_parse_generator_target` (two sites) and `_parse_for` skipped a leading
`_CONV_KWS` word (`imm`, `out`, `var`, …) as a prefix unless followed by
`in`, `:` or `,`. In last place in a parenthesised target the next token is
`)`, so `for (t1, t2, rn, imm) in ...` (row 7, line 154) and
`for backend, (rc2, out) in got.items():` (row 11, line 2099) swallowed the
name as a prefix, consumed the `)` as a name, and ran to EOF. Fix: add
`RPAREN` to the exclusions at all four sites, plus `RBRACKET` in the
generator-target guards (that parser also handles `[...]` patterns). Pin:
`test_gimple.py` case `conv_kw_word_last_in_paren_for_target`.

### Row 4: exact locus for the next round

`formal/x86_64_decode.py` still refuses with "`_modrm_fields` returns a
frame address on one path and falls off the end of its body on another",
even though every path returns the tuple. The refusing predicate is
`formal/model/frames.py::returns_on_every_path` (line 124): its walk
returns `False` at the first `IfStmt` whose branches do not all return,
ignoring any later `return` — which contradicts its own docstring ("the
last statement of the list must be a return"). A source-side
single-exit restructure of `_modrm_fields` was tried (3000-case CPython
equivalence held, `test_x86_64_decode.py` passed) and changed the verdict
not at all, so it was reverted; the fix is analyzer-side. Next round: make
the IfStmt arm fall through to subsequent statements when not every branch
returns, then prove it with the formal suites plus a sweep regression
check (functions currently refused as frame-returns will be admitted, so
caller block reservation changes — that is the point, and the blast radius
to measure). Proving tests: `test_x86_64_decode.py`, formal build of the
file, `test_formal_frame_len.py`, and the formal buckets.

### Verification (this lane)

- Both row 7/11 files now parse (30/31 top-level statements, 0 recovered
  errors); formal builds move past parse to `not-answerable` (above).
- Snippets (`for (t1, imm)`, `for backend, (rc2, out)`, single-paren
  `for (imm)` over tuple and bare items, comprehension forms) run under
  `fire.py run` byte-identical to CPython, including 1-tuple semantics.
- `python3 tools/suite.py stdlib`: RESOURCE-capped at the default 4 GB
  ceiling on first run; rerun with `MEMLIMIT_GB=8` → `stdlib-syntax`
  PASS (peak 2.3 GB), `stdlib-dylib` DISABLED by design (its bug doc is
  the switch). No unexpected-failure increase.
- `test_gimple.py` run directly (the suite `gimple` job is disabled by an
  xhard doc): 491 passed / 8 failed, the new pin among the passes.
  Baseline at unmodified HEAD in a temp worktree: 490 / 8 with an
  IDENTICAL failure set — zero regressions from the parser change.

### What remains

Rows 4, 8, 9 are genuine formal-backend gaps (row 4's analyzer locus
above; rows 8/9 are the `print()` typing and tuple-index refusals). Rows
5 and 6 are settled by design. Rows 1, 2, 3, 10 are resolved or moot
upstream. Rows 7 and 11 are parse-fixed; their remaining refusals are
target facts (host/unresolved imports), not Mojo-source defects.

## 2026-12-13: row 4 fixed (branch `work/a20n193-step-22-verdicts-a`, commit `ca963f2b4`)

`returns_on_every_path` in `formal/model/frames.py` no longer answers
`False` at the first `IfStmt` whose branches do not all return. The
sibling walk continues past an `if` that does not guarantee a return
(no `else`, or a then/`elif`/`else` arm that falls through): the paths
it lets through reach the following statements, and it is the end of
the list, not the first non-returning `if`, that falls off the end. An
`else` that falls off the end with no later return still answers
`False`. Pins in `test_returned_frame_layout.py` (28 passed): the row-4
shape (`if mod == 3: return ...; <more work>; return ...`), a nested
fall-through inside a branch, all-branches-return, early-return-then-
trailing-`raise` (`decode_one`'s shape), and else-falls-off-the-end.

Blast radius, measured: the predicate's two callers are the
returned-frame decision (`formal/build.py`) and the returned-container
blob sizing (`formal/model/values.py`); both now admit exactly the
functions whose every path reaches a `return`/`raise`, which is the
correct strict answer in both places. Baseline-vs-fix sweep check on
`formal/x86_64_decode.py` (`fire.py build --formal --no-prove
--backend=arm64`): at the unmodified HEAD it refuses "`_modrm_fields`
returns a frame address on one path and falls off the end of its body
on another"; with this change that refusal is gone and the build
advances to the next, unrelated refusal behind it (`insn.next_offset`
named in value position is a bound method, not a word). The file still
does not build end-to-end; that bound-method gap is not row 4.

Verification (this lane, all under `tools/memslot.py --gb 8`):
`test_returned_frame_layout.py` 28/28; `test_formal_run.py`
PASS=1408 FAIL=0; `test_formal_returned_frame.py` 48 passed (including
"a callee that does not return on every path is still refused" via
`test_formal_frame_return_overloads.py`, 8/8 groups);
`test_formal_frame_len.py` 10/10; `test_x86_64_decode.py` ok;
`test_formal_sweep.py` 143 tests OK; `test_formal_returnless_census.py`
18 tests OK. No gate/bootstrap/native/full-check run (lane rules).

### What remains

Rows 8 and 9 unchanged: row 8 is the formal `print()` subscript typing
(`formal/model/builtins.py`), row 9 the tuple-index representation
(`formal/model/layout.py`). Row 4's locus is closed; the file's next
refusal (`insn.next_offset` as a value) is a separate bound-method gap
for whoever re-sweeps this chunk.

## 2026-12-14: row 8 fixed; row 9 decomposed (branch `work/a20n287-step-22-verdicts-a`, commits `abdd9a51b`, `432202468`)

Re-measured at `b214e7ff1` with `fire.py build --formal --no-prove
--backend=arm64` under memslot gb8: row 8 still refused
"`print()` cannot tell whether SubscriptExpr is a string or a number";
row 9 still refused with the tuple-index sentence. Probes in the same
runs: a literal-tuple-key dict read (`{("a",): "R"}` then `d[("a",)]`)
and a 2-tuple key refuse identically; only the name-bound tuple key
(`t = (1, 2); d[t] = 1`, the `t_hash_r` row of
`test_formal_container_methods.py`) answers today.

### Row 8: what landed

`ValueKinds._dict_subscript_kind` (`formal/model/calls.py`) asked only
the dict LITERAL (`dict_literal_key_value_kind`): a key the literal did
not write — an empty table, or a key only a store wrote — fell through
to the bare-list fallback and classified as nothing, so `print(d[k])`
refused about a word whose only writer was one store. The new
`_dict_store_value_kind` answers from the stores: unanimity over every
literal pair (`_pair_value_kind`) and every `d[k] = v` site in the
function, gated by the `_dict_inits` single-literal tombstone, the
conflict set, at-least-one-store, strict own-shape evidence for stored
values (calls and unbound names claim nothing), and escape retractions
collected lazily by `_dict_store_evidence` — any handoff use (call
argument, return, alias, method receiver), augmented subscript stores
or `|=` rebinding, `update`/`setdefault`, and loop/with/comprehension
rebinds retract; `len(d)`, `x in d` and walks over `d` are accounted
reads and do not. Disagreeing writers and no-store tables keep the
existing refusals. Pins in `test_formal_value_model.py`: a stored
string (`print(d["k"], len(d))` → `big 1`), a stored int under a large
int key, literal+store unanimity in one print, and disagreeing stores
still refused.

Verification (all under memslot gb8, on the final code): row 8's file
builds (exit 0; was exit 1 at baseline); the built binary stops with
the `KeyError` diagnostic and exit 1, which is also CPython's answer
for that file, so no wrong value is printed.
`test_formal_value_model.py` PASS=158 FAIL=0 (full suite, both
architectures per case); `test_formal_run.py` dict-store neighbours
PASS=128 FAIL=0; `test_formal_container_methods.py` PASS=6 FAIL=0.
Baseline compare in a temp worktree at `b214e7ff1` (removed after):
the five pre-existing dict cases pass there identically and row 8
refuses there, so the new pins are the change and nothing moved
underneath them. No gate/bootstrap/native/full-check run (lane rules).

### Row 9: still open — exact gates for the next round

The print-kind half is now supplied: at the model level all three
subscripts of `test_dict_literal_container_key_pin.py` classify `str`
(its two stores are unanimous string literals and `d` is never used
except as a subscript base or a `len`). Three gates remain, in the
order a build meets them:

1. **Build-pass classification.** `formal/build.py`'s placement pass
   calls `multi_index_refusal_for(sub, False, …)` unconditionally
   (the `SubscriptExpr` site near line 16732 and the `MemberExpr`-rooted
   site near line 16757), so every literal-tuple subscript is refused
   before either emitter runs — including a known dict's, whose lowered
   case `multi_index_kind` already describes. Fix: pass the dict-ness
   the emitters use (`_is_dict_subscript`'s evidence over the function's
   `ValueKinds`/dict inits) instead of `False`, at both sites.
2. **Emitter insert/compare for literal and computed tuple keys.**
   `static_key_elements` (`formal/model/layout.py:133`) recognises only
   canonical literal elements (int/bool/string literals). On arm64
   `_emit_dict_lookup_addr` (and its x86-64 twin): a canonical literal
   key on a STORE miss takes the `dict_store_no_room_message` arm (no
   key word is materialised to insert), and a computed element
   (`k("a")`) takes the raw-compare arm, where the insert writes one
   tuple blob's address and a later equal tuple is a different blob —
   a miss. Row 9 hits both arms (first store inserts into `{}`, second
   key is computed). Fix: materialise the tuple key blob on insert
   (its pointer is the key word) and compare element-wise at run time —
   count, then each element word computed from the key expression —
   for non-canonical elements, on both backends. The name-bound case
   works today only because both spellings reuse one blob pointer.
3. **Pin flip.** `t_key_literal_r` in
   `test_formal_container_methods.py` pins the literal spelling as
   refused; it becomes a both-architectures run case (`R 1` for row
   9's file) when 1+2 land, and the `del` arms' tuple-index refusals
   (`_emit_del` in both backends) need the same dict-known answer.

### What remains

Row 9 only, at the three gates above. Rows 1–8, 10, 11 are resolved,
moot, by-design, or (row 8) fixed here.

## 2026-12-14: row 9 slice 1 landed — placement evidence + x86 compare parity (branch `work/a20n380-step-22-verdicts-a`, commit `fe99880fa`)

Re-measured at `9d1b1626d` with `fire.py build --formal --no-prove`
(arm64 and x86_64, under memslot gb8): row 9's file still refused with
the tuple-index sentence on both architectures, exit 1.

### What landed (gate 1, plus the x86 half of gate 2 it exposed)

`formal/build.py`'s placement pass now passes dict evidence instead of
unconditional `False` at both `multi_index_refusal_for` sites: a lazily
built whole-function `ValueKinds`, read as `is_dict_value` UNION the
`dict_inits()` tombstone names. The union is load-bearing and measured:
for row 9's plain `d = {}` assignment, bare `is_dict_value(d)` answers
None (the AssignStmt arm never reaches `_dict_names`) while
`dict_inits()` holds `d`; a `var`-declared dict and a `Dict[…]`-annotated
parameter answer True through `is_dict_value`. The tombstone drops a
name the moment any binding disagrees, so unanimity holds either way.
No `slot_key`/`declared_is_dict`/`callee_is_dict` hooks are supplied, so
member and call-result bases keep their placement refusal (the emitters'
declared-field evidence needs frame-candidate resolution this pass does
not own).

One conjunct beyond the round-3 wording, and it is the emitters'
contract rather than an invention: evidence is claimed only when
`static_key_elements` recognises the index (canonical literal
elements), the one shape both backends compare element-wise. A computed
element compares raw blob pointers today and misses, so admitting one
at placement would build a program that stops at run time — it stays
refused until slice 2 makes the compare run-time element-wise.

That gate exposed a live x86_64 divergence, measured before fixing:
canonical tuple-key reads and store-hits answered on arm64 (`R`/`S`)
and missed on x86_64 (KeyError stop; store-no-room stop), because the
x86 scan raw-compared blob pointers while arm64's `_emit_key_eq`
compares element-wise. x86_64's `_emit_dict_lookup_addr` now mirrors
it — count first, then each canonical element word, the key never
materialised — so a store miss still has no key word to insert on
either architecture. Measured after, both architectures identically:
canonical read, store-hit (including `+=`) and dict-literal-base read
answer CPython's value; a canonical store miss builds and stops with
`dict_store_no_room_message`; a computed-element key and a list base
still refuse at placement; `del` on a canonical tuple key still
refuses in `_emit_del` on both. Row 9's file now refuses at its
computed key (`d[k("a")]`, spelled `d[k(…)]`) instead of its first
canonical store — the refusal moved to the remaining gate.

Pins in `test_formal_container_methods.py` (tuple group): 
`t_key_literal_read`, `t_key_literal_store_hit` and
`t_key_literal_2tuple_read` are both-architectures answer cases;
`t_key_literal_r` moved from refusal to `NO_ANSWER` (it builds and
stops with the store-no-room diagnostic where CPython inserts — it
flips to an answer case when slice 2 lands the insert);
`t_key_computed_r` pins the computed-element placement refusal.

Verification (all under memslot gb8, final code):
`test_formal_container_methods.py` all groups PASS (tuple: 11 answers,
5 refusals, 1 stop per architecture; dict/list/set/alias/operator
green); `test_formal_run.py` multi-index + dict-store neighbours
PASS=139 FAIL=0; `test_formal_value_model.py` dict neighbours
PASS=22 FAIL=0. Baseline compare in a temp worktree at `9d1b1626d`
(removed after): tuple group was 8 answers + 5 refusals per
architecture, is now 11 + 5 + 1 stop — the delta is exactly the three
new answer pins, `t_key_literal_r` refusal→stop, and
`t_key_computed_r` refusal; nothing else moved. Ratchet
(`tools/dangling_doc_refs.py --ratchet`) exit 0, zero new. No
gate/bootstrap/native/full-check run (lane rules).

### What remains — row 9, gates 2 and 3

Gate 2 (emitter insert/compare): materialise the tuple key blob on
store insert and compare element-wise at run time for non-canonical
elements, on both backends — this is also what makes row 9's file
answer `R 1` and flips `t_key_literal_r` to an answer. The `del` arms
still refuse a tuple index in `_emit_del` (both backends, own
message); they need the same dict-known answer. Two measured
limitations slice 2 inherits: a mixed dict (`{1: "x"}`) read with a
tuple needle faults on both architectures (the static compare
dereferences the candidate word; arm64 had this shape already for
dict-literal bases), and member/call-result dict bases still refuse
at placement for want of the hooks named above.

## 2026-12-14: row 9 slice 2 landed — materialised keys + run-time compare, `del` included (branch `work/a20n406-step-22-verdicts-a`, commit `a8eb1ef61`)

Re-measured at `2048940fc` with `fire.py build --formal --no-prove`
(arm64 and x86_64, under memslot gb8): row 9's file still refused with
the tuple-index sentence at its computed key, both architectures.

One correction to the round-4 wording: CPython answers row 9's file
`R 2`, not `R 1` — the keys `("a",)` and `("a!",)` are distinct (run
under CPython to measure). And the file still does not answer after
this slice, for a reason BEHIND the tuple key: it now refuses at
`s + "!"` inside `k` ("`+` on two strings is refused on this path"),
both architectures — a parameter string concat has no buffer on this
path. A separate probe measured a second wall behind it: an untyped
NESTED helper (`def k(s): return s + 1` inside `main`) is not bound
by the formal link. Neither is row 9's tuple key any more.

### What landed (gates 2 and 3, except the file itself)

`model.container_key_is_admissible` (`formal/model/layout.py`) is the
one admission rule placement and both emitters ask: a container-
literal key whose every element subtree contains no container-forming
node (`Tuple/List/Set/DictExpr`, comprehension, slice) and no float
literal — every element is one word compared as a word, the scalar
dict-key model. Placement's conjunct swaps canonical-literal for
admissible, so computed elements (name, arithmetic, call) are
admitted on a known dict; nested-container and float elements stay
refused (`t_key_nested_r`, `t_key_float_r`).

Both emitters now MATERIALISE the key and always push it: arm64's
new `_emit_key_blob_eq` compares the candidate in X{cand} against the
needle at `[SP+0]` (count, then each element word; X10-X13 plus the
result word only), x86_64 keeps the needle in RDI with RAX/R8
scratch. A STORE miss therefore inserts the needle pointer like any
scalar key, inside the existing `dict_store_capacity` reservation
(site counting was already per-name and shape-blind), and
`dict_store_no_room_message` — whose container case no longer exists
— is removed. Canonical keys take the same run-time path now; the
membership scan's canonical `_emit_key_eq` is untouched (a computed
membership needle keeps its raw-pointer shape).

`del` admits the same dict-known admissible key on both backends
(`_emit_del` fall-through) and `_emit_del_dict_key` compares
element-wise at run time — `t_key_literal_del` (right pair removed,
other still reads) and `t_key_computed_del` pin it.

Pins flipped/added in `test_formal_container_methods.py` (tuple
group): `t_key_literal_r` → `t_key_literal_insert` (answer),
`t_key_computed_r` replaced by `t_key_computed_name`,
`t_key_computed_binop`, `t_key_computed_str_name` (all cross-spelling
answers), plus `t_key_literal_insert_twice`, the two `del` rows, the
nested/float refusals, and `t_key_name_reverse_stop` — a NO_ANSWER
pin for the one cross-spelling that still stops: a NAME-bound needle
`d[t]` raw-compares blob pointers (the `t_hash_r` model), so it misses
a literal-inserted pair where CPython answers. Measured probes
(both architectures, CPython-equal unless stated): a top-level typed
helper's call element cross-spelling (`7 1` twice), canonical `+=`
hit (`8 1`), scalar literal-fold cross-spelling (`R 1`).

Verification (all under memslot gb8, final code):
`test_formal_container_methods.py` PASS=6 groups FAIL=0 (tuple: 18
answers, 6 refusals, 1 stop per architecture);
`test_formal_value_model.py` PASS=158 FAIL=0;
`test_formal_run.py` PASS=1412 FAIL=0. Baseline compare in a temp
worktree at `2048940fc` (removed after): tuple group was 11 answers +
5 refusals + 1 stop per architecture — the delta is exactly +7
answers, +1 refusal (nested/float in, computed_r out), and the stop
swapping from `t_key_literal_r` to `t_key_name_reverse_stop`; nothing
else moved. No gate/bootstrap/native/full-check run (lane rules).

### What remains

Row 9's FILE is blocked upstream of the dict: the parameter string
concat in `k` (and, behind it, nested-def binding) — neither is a
tuple-key gate. On the dict surface itself: member/call-result dict
bases still refuse at placement for want of the frame-candidate
hooks; a name-bound tuple needle still raw-compares (pinned stop
above); a mixed scalar/tuple-key dict read still faults on both
architectures (139, re-measured this round, same dereference shape
as slice 1); a computed membership needle still raw-compares.

## 2026-12-14: census at `f241b5602` (branch `work/a20n450-step-22-verdicts-a`)

Ancestry verified against this branch's base: every prior slice of
this doc is already ancestor — `68cdcb008` (rows 7/11 parser),
`ca963f2b4` (row 4 `returns_on_every_path`), `abdd9a51b` +
`432202468` (row 8), `fe99880fa` (row 9 slice 1), `a8eb1ef61`
(row 9 slice 2). Nothing below redoes them. Rows 1, 2, 3, 5, 6, 7,
10, 11 stand as slice 2 left them (resolved / moot / by-design /
parse-fixed with a target-fact refusal behind it).

Re-measured today (`fire.py build --formal --no-prove`, both
architectures, memslot gb8):

- Row 9's file still refuses at `s + "!"` in `k` (`+` on two
  strings), both architectures. New measurements around it:
  literal+literal concat folds and answers (`abcd`); a name/literal
  or parameter operand refuses; `+=` refuses. An UNtyped nested
  helper (`def k(s): return s + 1` inside `main`) now BINDS and
  answers `2` on both architectures, so slice 2's second wall
  behind the concat does not reproduce as spelled — the concat is
  the only wall in front of `R 2` on the file itself. The runtime
  string buffer slice 2's refusal cites as missing now exists
  (`strdup` under `upper`/`lower`/`strip`/`rstrip`), which makes
  the concat a lowering locus rather than a representation wall.
- Mixed scalar/tuple-key dict (`{1: "x"}` read with `(1, 2)`, and
  the legit `{1: "x"}` + tuple-store read-back) still faults with
  signals (139) on BOTH architectures instead of answering or
  refusing — the element-wise compare dereferences the scalar
  candidate word.
- A NAME-bound tuple needle (`d[t]`, `t = (1, 2)`, pair inserted
  under the literal spelling) builds and stops with the KeyError
  diagnostic where CPython answers `7` — the pinned
  `t_key_name_reverse_stop` shape, both architectures.
- A member-rooted dict base (`h.d[("a",)]`) still refuses at
  placement with the tuple-index sentence; a CALL-result base
  (`make()[("a",)]`, `make` returning `{"a": 1}`) BUILDS and stops
  with a KeyError miss where CPython answers `1` — a wrong stop,
  not a refusal, on both architectures.
- Container membership needles refuse BY NAME on both
  architectures for the spellings probed (`(1, 2) in [1, 2]`,
  `(k("a"),) in d`): a named refusal, not the raw compare slice 2
  recorded — the remaining membership questions are the name-bound
  and canonical scan spellings, to be probed per spelling.

Remaining loci, in the order this lane attacks them: (1) the
mixed-dict fault — a crash on a program CPython answers must
become an answer or a named refusal; (2) parameter string concat
via the existing runtime buffer, which is also row 9's file
(`R 2`); (3) the name-bound needle's element-wise compare;
(4) member/call-result base placement evidence. A computed string
USED AS a dict-key element compares by word today (interned
literals only), so (2) may expose a content-compare locus inside
the key scan — measured when it lands, not assumed.

## 2026-12-15: locus 1 landed — mixed-key dicts refuse instead of faulting (branch `work/a20n450-step-22-verdicts-a`)

The element-wise key scan dereferences every candidate key word as a
blob, so it is sound only while every key in the table is a container.
Mixed scalar/tuple dicts faulted (signal 11, both architectures) on
`{1: "x"}` read with `(1, 2)` and on the legitimate mixed dict that
stores and reads back a tuple key. Admission now requires unanimity
over the writers, through one evidence both placement and both
emitters ask: `ValueKinds.dict_keys_are_all_containers`
(`formal/model/calls.py`) — the name's every binding is the one
literal in `dict_inits()`, no escape retracts it (the row-8 store
evidence set, plus names occurring inside a nested def/lambda), and
every literal pair key and every `d[k] = v` store key writes a blob
(`_key_node_writes_a_blob`: a container literal, or a list-kind word;
a string's `char *` is a scalar here, since the scan would read its
bytes as a count). Zero writers is vacuously admitted — `d = {}` read
with a tuple needle scans zero candidates and stops with the KeyError
diagnostic, as CPython raises. `formal/build.py`'s placement now asks
`model.dict_scan_keys_are_containers` instead of dict-NESS;
`_emit_dict_lookup_addr` in both backends asks it as defence in depth
for the bases placement's loop skips, and `_emit_del`'s admission
carries the same conjunct with `model.container_key_candidate_refusal`
as its sentence. Measured after (both architectures): mixed literal,
mixed insert-read-back and scalar-store tables refuse at placement;
the call-result base `make()[("a",)]` refuses in the emitter (it
built and stopped with a wrong KeyError miss before) — the call-base
half of census locus (4) collapses into this gate; tuple-only tables
answer exactly as slice 2 left them.

Pins in `test_formal_container_methods.py` (tuple group):
`t_key_mixed_literal_r`, `t_key_mixed_insert_r` (CPython answers 9;
refused here — answering a mixed table needs a runtime candidate
classification a word cannot carry), `t_key_scalar_store_r`,
`t_key_mixed_del_r` (refusals), `t_key_empty_read_stop` (NO_ANSWER).
Verification (memslot gb8): tuple group 18 answers / 10 refusals /
2 stops per architecture (slice-2 baseline 18 / 6 / 1 — the delta is
exactly the five new pins); full container file PASS=6 FAIL=0;
`test_formal_value_model.py` PASS=158 FAIL=0; `test_formal_run.py`
PASS=1412 FAIL=0 (identical to slice 2). No gate/bootstrap/native/
full-check run (lane rules).

### What remains

Locus (2) parameter string concat via the runtime buffer (row 9's
file, `R 2`); locus (3) the name-bound needle's element-wise compare
(`t_key_name_reverse_stop` still stops — its dict is tuple-only by
this census, so the scan side is now safe to extend); locus (4)
member-rooted bases, narrowed to the placement evidence question (the
call-result spelling now refuses by name in the emitter instead of
stopping wrong).

## 2026-12-15: locus 3 landed — name-bound tuple needles compare element-wise (branch `work/a20n450-step-22-verdicts-a`)

`d[t]` with `t` a name holding a tuple blob compared raw blob
pointers, so the reverse cross-spelling (literal insert, name read)
missed and stopped where CPython answers. Both halves of the
dereference are now gated separately and asked together:
`model.container_name_needle_is_blob` (the name's established kind is
a list-kind blob) and locus 1's `dict_scan_keys_are_containers`
(every candidate is a blob). When both hold, the scan compares by
run-time count then element words — arm64's new
`_emit_key_blob_eq_dyn` (X10-X15 + ok; cursors + remaining), the
x86-64 lookup's inline dyn loop (RAX/RCX cursors, R8 remaining,
R9/RDX temps; RDI preserved because the insert arm writes it), and
the matching `del` arms on both backends. When either declines, the
raw-pointer compare stands exactly as before (the `t_hash_r`
same-name model, now subsumed where the gates hold). First measure
of the new loop faulted arm64: `encode_cbz_xn` takes `(offset, reg)`,
and the dyn loop's first spelling branched on x0 — caught by
`t_hash_r` (signal 11), fixed to `(0, 11)`, disassembly-verified
(`cbz x11`).

Pins: `t_key_name_reverse_stop` flipped to the answer case
`t_key_name_reverse` (CPython's 7, both architectures);
`t_key_name_del` added (name spelling deletes the literal-inserted
pair, the other pair still reads); `t_key_name_scalar_stop` added
(name needle on a scalar-keyed dict keeps the raw compare and stops
with the KeyError diagnostic — the gate, pinned). Verification
(memslot gb8): tuple group 20 answers / 10 refusals / 2 stops per
architecture (locus-1 baseline 18 / 10 / 2 — exactly the two flipped
answers); full container file PASS=6 FAIL=0;
`test_formal_value_model.py` PASS=158 FAIL=0; `test_formal_run.py`
PASS=1412 FAIL=0. Standalone probes (`d[(1,2)]=7; d[t]`, `d[t]=1;
d[t]`) answer 7 / 1 on both architectures. No gate/bootstrap/
native/full-check run (lane rules).

### What remains

Locus (2) parameter string concat via the runtime buffer (row 9's
file, `R 2`; a computed string used as a dict-key ELEMENT still
compares by word, measured when it lands); locus (4) member-rooted
dict bases at placement (the call-result spelling already refuses
by name in the emitter); membership with a container needle, which
refuses by name today (`container_membership_refusal`) — lifting it
for dict haystacks with the dyn compare is the same shape as this
locus and stays separable.

## 2026-12-15: locus 2 landed — binary string concat + content compare; row 9's file answers `R 2` (branch `work/a20n450-step-22-verdicts-a`)

`model.string_concat_refusal` now answers None for exactly the binary
`+` on two non-pointer strings, and both `_emit_binop`s lower it onto
the runtime buffer that already existed under `upper`/`strip`:
`strdup(left)` + `strcat(right)` (`_emit_str_concat` in each backend;
the buffer lives for the program, and byte-wise concatenation is
correct on non-ASCII text in a way a cased method is not). `-`/`-=`
(no CPython meaning), `+=` (the augmented emitters have no string arm
yet — its pins stand), and `+` with a `POINTER_KIND` operand keep the
refusal, reworded to say the binary form is lowered. Behind the concat
sat the nested-def wall slice 2 measured: a nested helper called from
a STORE target's bracket (`d[(k("a"),)] = "R"`) kept its unlifted
callee name because `_rewrite_closures_in_exprs_on_stmt` never walked
assignment targets — the image refused at link ("would bind 1
symbol(s): k") while the same call in value position rewrote to
`main_k__def1` and answered. The walker now walks `target` (a bare
name target is a no-op in it).

That left the predicted content miss: row 9's read recomputes
`k("a")` into a FRESH concat buffer and the key scan compared element
WORDS, so an equal string element missed. String positions now
compare by content when both halves are established: the needle
element's kind is a non-pointer string, and
`ValueKinds.dict_key_element_kind_is_string` (locus 1's writer census
turned to element kinds — every literal pair and store key stating a
string at that position, or no element there) holds. Arm64's
`_emit_key_blob_eq` gained `str_positions` (inline byte walk, no call
— a BL would clobber the scan's X0-X9 state; a count-mismatch guard
when any string position is present, so a byte walk is never pointed
past a candidate's end), and both x86 scans inline the same walk
(RCX/RDX cursors in lookup, RAX/RSI cursors in del). A position whose
writers disagree (an int-keyed tuple beside a string-keyed one)
declines to the word compare and stops with the KeyError diagnostic —
pinned, not dereferenced. Measured after: row 9's file answers
`R 2` on BOTH architectures, CPython-identical (the file's own
`# Expected: R 1` comment predates slice 2's recount — `("a",)` and
`("a!",)` are distinct keys).

Pins: `test_formal_run.py` +4 (`str_concat_name_literal`,
`str_concat_param_nested`, `str_concat_len_and_eq`,
`str_concat_nested_expr`; the `+=`/`-=` refusal pins unchanged);
tuple group +3 (`t_key_concat_insert_read`, `t_key_concat_needle_hit`
answers; `t_key_concat_mixed_pos_stop` stop). Taxonomy's built sample
moved from `+` to the still-refused `+=` spelling (its helper asserts
the message is live), and the fuzz audit's quoted-operator row likewise
to the measured `+=` pair. Verification (memslot gb8): tuple group
22 answers / 10 refusals / 3 stops per architecture;
`test_formal_run.py` PASS=1416 FAIL=0 (+4); `test_refusal_taxonomy.py`
PASS 366/366; `test_formal_str_methods.py` 2150/2150;
`test_formal_str_trim_runtime.py` PASS; `test_formal_value_model.py`
PASS=158 FAIL=0; fuzz audit/classify PASS (11/15 verdicts, no
compiler); fuzz `--count 30` run-parts PASS 30/30 both architectures.
The fuzz `refuses fstrings` row reports 0 refusals at seeds 0-29 on
this tree AND identically on the pre-locus baseline (`8bd16be82`,
t-string Template-repr MISMATCH-X86 ×5 at seeds 0-4) — a pre-existing
delta of zero, not this locus; full-count baseline re-runs were
memcap-resource-killed at gb8 under current machine load. No
gate/bootstrap/native/full-check run (lane rules).

### What remains

Locus (4) member-rooted dict bases: placement evidence is
bare-name-only by construction in three scans (`_dict_inits`,
`_dict_names`, `_dict_store_evidence` — the last also feeds the row-8
value-kind reader), so a slot-keyed writer census for `h.d` is a
separate program touching every dict-kind consumer; member/call
tuple-key bases keep their named refusals (placement and, since
locus 1, the emitter) with no wrong answer and no fault. Membership
with a container needle refuses by name (`container_membership_
refusal`); lifting it for scan-safe DICT haystacks reuses locus 3's
dyn compare and is the last separable dict-surface locus. `+=` on
strings keeps its refusal (separate emitter).

## 2026-12-15: membership locus landed — container needles over scan-safe dict haystacks answer (branch `work/a20n450-step-22-verdicts-a`)

`container_membership_refusal` keeps owning every haystack except
one: a DICT whose every key is established a container blob
(`model.container_dict_membership_admitted` — locus 1's census over
the haystack, a container-literal or name-bound needle), where both
membership scans now compare element-wise at run time with locus 3's
dyn shape (arm64 `_emit_key_blob_eq_dyn` against the pushed needle;
x86-64 inline cursor loop, R11 remaining). A LIST haystack keeps the
refusal even when it holds tuples — its elements carry no key census,
and a scalar element would be dereferenced as a blob by the same
loop. The dyn form compares element words (no `str_positions`), so a
computed string element still misses on the membership site exactly
as it does on the dyn lookup — noted, not hidden.

Pins: tuple group +4 answers (`t_in_dict_literal`, `t_in_dict_miss`,
`t_in_dict_name`, `t_in_dict_computed`) and +2 refusals
(`t_in_dict_scalar_r`, `t_in_list_r`); the operator group's
`o_in_dict_container_needle` flipped from refusal to answer (it pinned
this exact shape). Verification (memslot gb8): tuple group 26
answers / 12 refusals / 3 stops per architecture; operator group
green; full container file PASS=6 FAIL=0; `test_formal_run.py`
PASS=1416 FAIL=0; `test_formal_value_model.py` PASS=158 FAIL=0.
Probes (both architectures): literal/name/computed needles hit and
miss correctly incl. `not in`; scalar-keyed dict and list haystacks
refuse by name.

### What remains

Member-rooted tuple-key dict bases (the bare-name census block
above — named refusal, no wrong answer) and `+=` on strings (the
augmented emitters' missing string arm — named refusal, pins in
`test_formal_run.py`/`test_formal_x86_64_parity.py`). Neither is one
of this chunk's eleven rows: row 9's file answers `R 2`, rows 4 and 8
are fixed, rows 7/11 are parse-fixed past their target facts, rows
5/6 are settled by design, and rows 1/2/3/10 are resolved or moot
upstream. The chunk is dispositioned; this doc closes with the final
verification in the closing commit.